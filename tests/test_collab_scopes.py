"""Authority scopes of a shared record: who holds each, who may write each field, admission, and the sync filter.

Every scope has one holder, derived from the journal: the first seat holds them all until it passes one on. A local
write to a field only the delivery holder writes is refused elsewhere, and a peer's value counts only if its seat held a
scope that may write it when it wrote it. The machines are the partitions tests' fixture: one bare remote and three
clones, each a seat.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests import test_collab_partitions as partitions

state_tool, collab, KEY = partitions.state_tool, partitions.collab, partitions.KEY
LANE_ROW = {"id": "lane-1", "title": "Lane 1", "focus": "Idle", "state": "idle", "waitingOn": None,
            "since": "2026-11-24T00:00:00Z"}
PLAN = "---\ntitle: A plan\n---\n\n# A plan\n\n## Scope\n\nWhat it does.\n\n## Decisions\n\nWhat binds it.\n"


class ScopeFixture(partitions.SharedFixture):
    """a opens the record and admits b, so a holds every scope."""

    def setUp(self) -> None:
        super().setUp()
        self.first = self.open()
        self.second = self.join(self.b)

    def journal(self, machine: partitions.Machine) -> list[dict]:
        return machine.journal()

    def refused(self, code: str, write, machine: partitions.Machine) -> state_tool.StateError:
        before = machine.surfaces(self.remote)
        with self.assertRaises(state_tool.StateError) as refused:
            write()
        self.assertEqual(refused.exception.code, code)
        self.assertEqual(machine.surfaces(self.remote), before)
        return refused.exception


class PrivateAnswerScopeTests(ScopeFixture):
    def assert_cached_renderer_held(self):
        from tests import test_collab_colead_runtime as runtime
        from tests import test_run_delivery_questions as questions
        flow = questions.run_delivery
        tracker = flow.tracker_publisher
        previous = self.a.repo / "previous"
        state_tool.init(previous, "Before sharing", seed={"meta": {"trackerParent": KEY}})
        state_tool.append_journal(previous, kind="record.started", data={"base": self.base})
        state_tool.append_journal(previous, kind="decision.recorded", data={"text": "Wait.", "why": "A fixture."})
        cached = state_tool.show(previous)
        # Feed identical old bytes to the real renderer entry point. Each receiver starts without any markers.
        stdin = json.dumps(cached).encode("utf-8")
        for target, expected in ((previous, 2), (self.a.directory, 0)):
            receiver = runtime.FakeTracker()
            with mock.patch.object(tracker, "settings", return_value=runtime.PublisherFixture.CONF), \
                    mock.patch.object(tracker, "Adapter", return_value=receiver) as adapter, \
                    mock.patch.object(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(stdin))):
                self.assertEqual(tracker.main(["--state-dir", str(target), "--repo", str(self.a.repo)]), 0)
                self.assertEqual(len(receiver.posted), expected)
                if not expected:
                    adapter.assert_not_called()
                    self.assertEqual(tracker.read_ledger(target), [])
        here = SimpleNamespace(state=self.a.directory, release=partitions.PRODUCT_ROOT, delivery=KEY)
        with mock.patch.object(flow, "hosted_call") as hosted, mock.patch.object(tracker, "Adapter") as adapter:
            self.assertEqual(flow.start_hosted(here), {"state": "held_elsewhere"})
            self.assertEqual(tracker.retry(cached, here.state, self.root, KEY, {}, self.root)[0], 0)
            hosted.assert_not_called()
            adapter.assert_not_called()

    def assert_publishers(self, directory, ready, *, cached=None):
        from tests import test_run_delivery_messaging as receiver
        messaging = receiver.messaging
        config = SimpleNamespace(state=directory, release=partitions.PRODUCT_ROOT)
        doc = cached or {"state": state_tool.read_state(directory), "journal": state_tool.read_journal(directory)}
        self.assertIs(messaging.runs_here(directory), ready)
        self.assertIs(messaging.tracker_publisher.ready_to_publish(directory), ready)
        self.assertIs(messaging.tracker_publisher.posts_here(doc, directory), ready)
        self.assertIs(receiver.run_delivery.delivery_publishes(config), ready)

    def paused_channel(self, *, cached=None):
        from tests import test_run_delivery_messaging as receiver
        import decisions
        messaging = receiver.messaging
        conf = messaging.settings({"messaging": receiver.block()})["conf"]
        channel = receiver.fake.FakeChannel(self.a.repo / "receiver.json")
        trusted = dict(self.authority, root=str(self.a.repo.resolve()), route=conf)
        self.enterContext(mock.patch.object(decisions, "source", return_value=trusted))
        directory = self.a.directory
        adapter = receiver.InProcessAdapter(channel)
        service = messaging.Loop(directory, KEY, conf, adapter, seat=self.first,
                                 runs_here=lambda: messaging.runs_here(directory))
        direct = messaging.Loop(directory, KEY, conf, adapter, seat=self.first)
        for loop in (service, direct):
            with self.subTest(service=loop is service):
                result = loop.pass_once()
                self.assertEqual(channel.calls("post"), [])
                self.assertEqual(result, "nothing journalled yet" if cached else messaging.NOT_HERE)
        self.assertIs(collab.delivery_taken(directory), False)
        self.assert_publishers(directory, False, cached=cached)
        self.assert_cached_renderer_held()

        def resumed():
            self.assertIs(collab.delivery_taken(directory), True)
            self.assert_publishers(directory, True)
            service.pass_once()
            posts = channel.calls("post")
            self.assertEqual(len(posts), 3, "home, question and answer")
            self.assertNotIn("private-answer", json.dumps(posts))
            self.assertNotEqual(direct.pass_once(), messaging.NOT_HERE)
            self.assertEqual(channel.calls("post"), posts)
        return resumed

    def test_only_the_original_sync_can_resume_a_marker_without_state(self):
        from tests import test_run_delivery_questions as questions
        directory = self.a.directory
        owner = questions.private_lead(self, directory, delivery=KEY)
        number = owner.ask(questions.private_question())
        receipt = owner.answer(number, owner.read(number)["revision"], "session", "wait")
        self.a.push()
        expected = self.a.journal()
        shutil.rmtree(directory)
        marker = state_tool._restore_file(directory, KEY)
        write = state_tool._write_atomically

        def interrupted(path, text):
            write(path, text)
            if path == marker:
                raise OSError("only the marker")

        with mock.patch.object(state_tool, "_write_atomically", side_effect=interrupted), \
                self.assertRaisesRegex(OSError, "only the marker"):
            self.a.take()
        self.assertFalse((directory / state_tool.STATE_FILE).exists())
        original = marker.read_bytes()
        other = "OTHER-2"
        cached = {"state": state_tool.initial_state("Previous record"), "journal": []}
        flow = questions.run_delivery
        here = SimpleNamespace(state=directory, release=partitions.PRODUCT_ROOT, delivery=KEY)
        for key in (KEY, other, None):
            seed = {"meta": {"trackerParent": key}} if key else None
            with self.subTest(seed=key):
                self.refused("writer_not_owned", lambda: state_tool.init(directory, "Replace", seed=seed), self.a)
        self.assertFalse((directory / state_tool.STATE_FILE).exists())
        self.refused("state_missing", lambda: state_tool.append_journal(
            directory, kind="question.asked", data=questions.private_question()), self.a)
        # A different fetched key or a missing or changed local seat cannot adopt the directory.
        partitions.git(self.a.repo, "update-ref", collab.peer_ref(other, self.first), collab.partition_ref(KEY, self.first))
        self.refused("writer_not_owned", lambda: collab.ingest(directory, key=other), self.a)
        for seat in (None, self.second):
            with self.subTest(seat=seat), mock.patch.object(state_tool, "local_seat", return_value=seat):
                self.refused("writer_not_owned", lambda: collab.ingest(directory, key=KEY), self.a)
        replacement = {"releaseId": "test-new", "archiveSha256": "d" * 64}
        with mock.patch.object(state_tool, "writer_generation", return_value=replacement):
            self.refused("writer_generation_unpinned", lambda: collab.ingest(directory, key=KEY), self.a)
        self.assertEqual(marker.read_bytes(), original)
        self.assertFalse((directory / state_tool.STATE_FILE).exists())
        sibling = directory.with_name("state.other")
        state_tool.init(sibling, "Independent", seed={"meta": {"trackerParent": KEY}})
        self.assert_publishers(sibling, True)
        with mock.patch.object(flow, "_validator", side_effect=AssertionError("unshared fast path")):
            self.assertTrue(flow.delivery_publishes(here, sibling))
        resume = self.paused_channel(cached=cached)
        self.assertEqual(self.a.take()["held"], {})
        self.assertFalse(marker.exists())
        self.assertEqual(collab.sync_once(directory, remote=partitions.REMOTE)["held"], {})
        self.assertEqual(self.a.journal(), expected)
        self.assertEqual(owner.read(number)["receipt"], receipt)
        resume()

    def test_first_write_is_shared_and_can_resume_before_the_journal_exists(self):
        from tests import test_run_delivery_questions as questions
        # Neither the public seed nor a legacy unshared record acquires a seat.
        legacy = self.root / "legacy"
        with self.assertRaisesRegex(state_tool.StateError, "init seed meta"):
            state_tool.init(legacy, "Forged", seed={"meta": {"collab": self.a.state()["meta"]["collab"]}})
        with self.assertRaisesRegex(state_tool.StateError, "only synchronization"):
            state_tool._init(legacy, "Forged", shared_key=KEY)
        state_tool.init(legacy, "Legacy")
        state_tool.append_journal(legacy, kind="record.started", data={"base": self.base})
        state_tool.append_journal(legacy, kind="question.asked", data={
            "text": "Continue?", "reason": "ambiguous-intent", "recommendation": "Wait.", "holding": True})
        self.assertIsNone(collab.delivery_taken(legacy))
        self.assert_publishers(legacy, True)
        self.assert_publishers(self.a.directory, True)
        owner = questions.private_lead(self, self.a.directory, delivery=KEY)
        number = owner.ask(questions.private_question())
        receipt = owner.answer(number, owner.read(number)["revision"], "session", "wait")
        self.a.push()
        shutil.rmtree(self.a.directory)
        write = state_tool._write_atomically

        def interrupted(path, text):
            write(path, text)
            if path.name == state_tool.STATE_FILE:
                raise OSError("first atomic write")

        with mock.patch.object(state_tool, "_write_atomically", side_effect=interrupted), \
                self.assertRaisesRegex(OSError, "first atomic write"):
            self.a.take()
        self.assertEqual(state_tool.read_journal(self.a.directory), [])
        self.assertEqual(state_tool.collab_of(self.a.state()), {"key": KEY, "seats": {}, "peers": {}})
        self.assertTrue(state_tool.private_recovery_pending(self.a.directory, self.a.state()))
        self.assertIs(collab.delivery_taken(self.a.directory), False)
        self.assert_publishers(self.a.directory, False)
        self.refused("collab.seat_not_admitted", self.a.decide, self.a)
        self.refused("writer_not_owned", self.a.push, self.a)
        self.assertEqual(self.a.take()["held"], {})
        self.assertEqual(owner.read(number)["receipt"], receipt)
        self.assertEqual(collab.sync_once(self.a.directory, remote=partitions.REMOTE)["held"], {})
        self.assert_publishers(self.a.directory, True)

    def test_recovery_keeps_the_published_fields_until_origins_and_state_are_installed(self):
        from tests import test_run_delivery_questions as questions
        owner = questions.private_lead(self, self.a.directory, delivery=KEY)
        self.a.patch({"meta": {"headline": "Restore every field"}, "laneOwnership": {"lane-1": ["src/code.py"]}})
        number = owner.ask(questions.private_question())
        receipt = owner.answer(number, owner.read(number)["revision"], "session", "wait")
        self.a.push()
        ref = collab.partition_ref(KEY, self.first)
        expected = collab.read_partition(self.remote, ref)
        self.assertIn("laneOwnership", {item["path"] for item in expected[0]["slice"]})
        write = state_tool._write_atomically
        apply_slice = collab._apply_slice

        for boundary in ("slice", "missing fields", state_tool.FIELD_ORIGINS_FILE, state_tool.STATE_FILE, "installed"):
            with self.subTest(boundary=boundary):
                shutil.rmtree(self.a.directory)

                def interrupted_write(path, text):
                    if path.name == boundary and (boundary != state_tool.STATE_FILE or "laneOwnership" in text):
                        raise OSError("stopped before write")
                    write(path, text)
                    if boundary == "installed" and path.name == state_tool.STATE_FILE and "laneOwnership" in text:
                        raise OSError("stopped after write")

                def interrupted_slice(*args):
                    if boundary == "slice":
                        raise OSError("stopped after last append")
                    if boundary == "missing fields":
                        return False
                    return apply_slice(*args)

                error = state_tool.StateError if boundary == "missing fields" else OSError
                with mock.patch.object(state_tool, "_write_atomically", side_effect=interrupted_write), \
                        mock.patch.object(collab, "_apply_slice", side_effect=interrupted_slice), \
                        self.assertRaises(error):
                    self.a.take()
                self.assertEqual(self.a.journal()[-1]["kind"], "question.answered")
                self.assertEqual("laneOwnership" in self.a.state(), boundary == "installed")
                resume = self.paused_channel() if boundary == "slice" else None
                if boundary == state_tool.STATE_FILE:
                    self.assertIn("laneOwnership", state_tool.read_field_origins(self.a.directory))
                self.refused("writer_not_owned", lambda: collab.build_partition(self.a.directory), self.a)
                with self.assertRaises(state_tool.StateError) as held:
                    collab.sync_once(self.a.directory, remote=partitions.REMOTE)
                self.assertEqual(held.exception.code, "writer_not_owned")
                self.assertEqual(collab.read_partition(self.remote, ref), expected)
                self.assertEqual(self.a.state()["meta"]["headline"], "Restore every field")
                self.assertEqual(self.a.state()["laneOwnership"], {"lane-1": ["src/code.py"]})
                self.assertEqual(owner.read(number)["receipt"], receipt)
                self.assertEqual(collab.sync_once(self.a.directory, remote=partitions.REMOTE)["held"], {})
                self.assertEqual(collab.read_partition(self.remote, ref), expected)
                if resume:
                    resume()

    def test_reordered_origins_keep_the_operator_receipt_and_all_its_local_references(self):
        from tests import test_run_delivery_questions as questions
        import decisions
        self.b.decide("Before the question")
        self.b.push()
        self.a.take()
        owner = self.with_receiver(questions)
        decision = self.a.decide("Settle the claims")
        self.a.patch({"regionsSettled": decision["id"]})
        number = owner.ask(questions.private_question())
        opened = owner.read(number)
        revision = opened["revision"]
        self.b.decide("While the question is open")
        self.b.push()
        message = self.receive(number)
        original = owner.answer(number, revision, "message", message=message)
        self.a.push()
        expected_origins = state_tool.read_field_origins(self.a.directory)
        self.assertTrue(expected_origins["regionsSettled"]["seen"])
        carried = decisions.messaging.carried_ledger(self.a.directory, self.a.journal())
        [attempt] = [line for line in carried if line["outcome"] == "routing"]
        shutil.rmtree(self.a.directory)
        self.assertEqual(self.a.take()["held"], {})
        self.assertEqual(state_tool.read_field_origins(self.a.directory), expected_origins)
        journal = self.a.journal()
        asked, received, answered = journal[-3:]
        self.assertNotEqual(asked["id"], number)
        self.assertNotEqual(self.a.state()["regionsSettled"], decision["id"])
        with self.subTest(public_progress=True):
            self.assertNotIn(f"Question {number}", asked["data"]["text"])
        expected = dict(original, question=asked["id"], message=received["id"], entry=answered["id"])
        view = owner.read(asked["id"])
        self.assertEqual(view["receipt"], expected)
        self.assertEqual(view["revision"], revision)
        self.assertEqual(view["reference"], opened["reference"])
        decisions.messaging.write_ledger(self.a.directory, decisions.messaging.taken_ledger(carried, journal))
        self.assertIn(attempt, decisions.messaging.read_ledger(self.a.directory))
        self.assertEqual(owner.read(asked["id"])["notice"]["status"], "sent")
        self.assertEqual(owner.answer(asked["id"], revision, "message", message=received["id"]), expected)
        self.assertEqual(self.a.journal(), journal)
        self.assertEqual(sum(item["kind"] == "question.answered" for item in journal), 1)
        for marker in (original["operation"], "private-answer", original["actor"], original["answer"]):
            self.assertNotIn(marker, json.dumps([journal, collab.build_partition(self.a.directory)]))

    def with_receiver(self, questions):
        return questions.private_lead(self, self.a.directory, delivery=KEY,
                                      route={"roster": [{"sender": "private-sender", "label": "Private operator"}]})

    def test_simultaneous_shared_notices_match_the_right_private_question_and_reply(self):
        from tests import test_run_delivery_messaging as receiver
        import decisions
        directory = self.a.directory
        channel = receiver.fake.FakeChannel(self.a.repo / "private-channel.json")
        route = decisions.messaging.settings({"messaging": receiver.block()})["conf"]
        owner = receiver.questions.private_lead(self, directory, delivery=KEY, route=route)
        self.authority["root"] = str(self.a.repo.resolve())
        self.enterContext(mock.patch.object(decisions, "source", side_effect=lambda key: self.authority.copy()))
        loop = decisions.messaging.Loop(directory, KEY, route, receiver.InProcessAdapter(channel))
        loop.pass_once()
        start = len(channel.calls("post"))
        numbers = [owner.ask(dict(receiver.questions.private_question(), text=words))
                   for words in ("First confidential prompt", "Second confidential prompt")]
        loop.pass_once()
        posts = channel.calls("post")[start:]
        self.assertEqual(len(posts), 2)
        self.assertNotEqual(posts[0]["body"], posts[1]["body"])
        notices = [owner.read(n)["reference"] for n in numbers]
        self.assertNotEqual(*notices)
        for index, (number, post) in enumerate(zip(numbers, posts)):
            self.assertIn(KEY, post["body"])
            self.assertIn(notices[index], post["body"])
            self.assertNotIn(notices[1-index], post["body"])
            self.assertNotIn(f"Question {number}", post["body"])
            row = next(line for line in loop.lines if line.get("journal") == number and line.get("outcome") == "post")
            channel.reply(row["messageRef"], "u-ama", ("wait", "replan")[index])
        loop.pass_once()
        replies = {e["data"]["question"]: e["id"] for e in self.a.journal() if e["kind"] == "message.received"}
        for index, number in enumerate(numbers):
            revision = owner.read(number)["revision"]
            with self.assertRaises(decisions.Refused):
                owner.answer(number, revision, "message", message=replies[numbers[1-index]])
            answer = owner.answer(number, revision, "message", message=replies[number])
            self.assertEqual(answer["choice"], ("wait", "replan")[index])
        loop.pass_once()
        for item in ("confidential prompt", "private-reason", "private-answer", "u-ama", "Ama"):
            self.assertNotIn(item, json.dumps([channel.calls("post"), channel.calls("amend"), self.a.journal()]))

    def receive(self, number):
        import decisions
        route = self.authority["route"]
        messaging = decisions.messaging
        asked = self.a.journal()[number - 1]
        reply = decisions.keep_message(self.a.directory, asked, dict(
            senderRef="private-sender", sender="Private operator", messageRef="private-digest", replyTo="post",
            question=number, truncated=False, text="  WaIT "), route)
        message = state_tool.append_journal(self.a.directory, kind="message.received", data=reply)["id"]
        init = messaging.tracker_publisher.init_id(self.a.journal())
        marker = decisions.question_marker(KEY, init, asked)
        messaging.write_ledger(self.a.directory, [
            dict(init=init, outcome="routing", marker=marker, route=decisions.model.digest(route),
                 destination=decisions.destination(route)),
            dict(init=init, journal=number, action="post", outcome="post", messageRef="post",
                 marker=marker, route=decisions.model.digest(route)),
            dict(init=init, journal=message, outcome="received", inbound=reply["messageRef"])])
        return message

    def test_only_the_subject_lanes_transfer_invalidates_a_pending_answer_and_original_reply(self):
        from tests import test_run_delivery_questions as questions
        import decisions
        owner = self.with_receiver(questions)
        self.a.patch({"lanes": [LANE_ROW, dict(LANE_ROW, id="lane-2", title="Lane 2")],
                      "planned": [partitions.planned_element("TASK-1"),
                                  partitions.planned_element("TASK-2", lane="lane-2")]})
        pending, posted = [owner.ask(questions.private_question(), "TASK-1") for _ in range(2)]
        message = self.receive(posted)
        revision = owner.read(pending)["revision"]
        posted_revision = owner.read(posted)["revision"]
        with mock.patch.object(decisions.state, "_append_journal_locked", side_effect=OSError), self.assertRaises(OSError):
            owner.answer(pending, revision, "session", "wait")
        self.assertEqual(owner.read(pending)["status"], "accepted")
        self.give("lane:lane-2", self.b)
        self.assertEqual(owner.read(pending)["revision"], revision)
        self.assertEqual(owner.read(posted)["revision"], posted_revision)
        other = owner.ask(questions.private_question(), "TASK-2")
        other_revision = owner.read(other)["revision"]
        self.give("lane:lane-1", self.b)
        for holder in (self.second, self.first):
            if holder == self.first:
                collab.give_scope(self.b.directory, "lane:lane-1", self.first)
                self.b.push()
                self.a.take()
            with self.subTest(holder=holder):
                self.assertEqual(state_tool.holder(self.a.journal(), "lane:lane-1"), holder)
                fresh = owner.read(posted)["revision"]
                with self.subTest(revisions=True):
                    self.assertNotEqual(fresh, posted_revision)
                    self.assertNotEqual(owner.read(pending)["revision"], revision)
                before = self.a.journal()
                with self.assertRaises(decisions.Refused):
                    owner.answer(pending, revision, "session", "wait")
                with self.assertRaises(decisions.Refused):
                    owner.answer(pending, owner.read(pending)["revision"], "session", "wait")
                with self.assertRaises(decisions.Refused):
                    owner.answer(posted, fresh, "message", message=message)
                self.assertEqual(self.a.journal(), before)
        self.assertEqual(owner.answer(other, other_revision, "session", "wait")["status"], "recorded")
        self.assertEqual(owner.answer(posted, fresh, "session", "wait")["status"], "recorded")
        stale = owner.read(pending)
        receipt = owner.answer(pending, stale["revision"], "session", "replan",
                               supersede=stale["receipt"]["operation"])
        self.assertNotEqual(receipt["operation"], stale["receipt"]["operation"])
        self.assertEqual(owner.read(pending)["receipt"], receipt)
        with self.assertRaises(decisions.Refused):
            owner.answer(pending, revision, "session", "wait")
        self.assertEqual(sum(e["kind"] == "question.answered" and e["data"]["question"] == pending
                             for e in self.a.journal()), 1)

    def test_an_interrupted_own_rebuild_blocks_both_writers_until_the_exact_tail_is_restored(self):
        from tests import test_run_delivery_questions as questions
        import decisions
        owner = questions.private_lead(self, self.a.directory, delivery=KEY)
        ref = collab.partition_ref(KEY, self.first)
        public_tip = partitions.git(self.a.repo, "rev-parse", ref)
        tip = self.a.directory / collab.TIP_FILE
        stale = tip.read_bytes()
        number = owner.ask(questions.private_question())
        receipt = owner.answer(number, owner.read(number)["revision"], "session", "wait")
        expected = self.a.journal()
        self.a.push()
        private_tip = partitions.git(self.a.repo, "rev-parse", ref)
        shutil.rmtree(self.a.directory)
        self.a.directory.mkdir()
        tip.write_bytes(stale)
        append = state_tool._append_journal_locked

        def pause(directory, current, entries, entry, **options):
            if entry["kind"] == "question.asked":
                raise OSError("interrupted restore")
            return append(directory, current, entries, entry, **options)

        with mock.patch.object(state_tool, "_append_journal_locked", side_effect=pause), self.assertRaises(OSError):
            self.a.take()
        self.assertFalse(state_tool.private_questions(self.a.journal()))
        resume = self.paused_channel()
        flow = questions.run_delivery
        here = SimpleNamespace(release=questions.PRODUCT_ROOT, state=self.a.directory)
        with mock.patch.object(flow, "cfg", return_value=here):
            for call, args, marker in ((flow.lead_ask, questions.asked(option=["private-sentinel"]), "private-sentinel"),
                                       (flow.lead_answer, questions.answered(879989), "879989")):
                with self.subTest(command=call.__name__):
                    with self.assertRaises(flow.Stop) as refused:
                        call(args)
                    self.assertNotIn(marker, str(refused.exception))
        with self.subTest(write="patch"):
            self.refused("writer_not_owned", lambda: self.a.patch({"meta": {"headline": "Replace"}}), self.a)
        self.refused("writer_not_owned", lambda: state_tool.journal_patched(
            self.a.directory, version=self.a.state()["version"], selector="finish[id=missing]", changes={"met": True},
            kind="decision.recorded", data={"text": "Changed", "why": "Fixture"}), self.a)
        self.refused("writer_not_owned", self.a.decide, self.a)
        replacement = {"releaseId": "test-new", "archiveSha256": "b" * 64}
        with mock.patch.object(state_tool, "writer_generation", return_value=replacement):
            self.refused("writer_not_owned", lambda: state_tool.upgrade_writer(
                self.a.directory, expected="unpinned", reason="New generation"), self.a)
        # A stale local chain and its surviving tip once described public history. The fetched chain is private.
        partitions.git(self.a.repo, "update-ref", ref, public_tip, private_tip)
        self.refused("writer_not_owned", lambda: state_tool.append_journal(
            self.a.directory, kind="question.asked", data=questions.private_question()), self.a)
        self.refused("writer_not_owned", self.a.push, self.a)
        partitions.git(self.a.repo, "update-ref", ref, private_tip, public_tip)
        self.refused("writer_not_owned", lambda: state_tool.append_journal(
            self.a.directory, kind="question.asked", data=questions.private_question()), self.a)
        with mock.patch.object(decisions, "persist") as store, self.assertRaises(decisions.state.StateError):
            owner.ask(questions.private_question())
        store.assert_not_called()
        # A local origin is insufficient outside synchronization. Inside synchronization the exact
        # published question is the only one admitted, even when a substitute still has valid shape.
        entry = expected[number - 1]
        def blocked(candidate):
            self.refused("writer_not_owned", lambda: append(
                self.a.directory, self.a.state(), self.a.journal(), candidate), self.a)

        blocked(entry)
        with collab._as_sync():
            blocked(dict(entry, data=dict(entry["data"], holding=False)))
            blocked(dict(entry, kind="decision.recorded", data={"text": "Replace", "why": "Fixture"}))
        self.refused("writer_not_owned", self.a.push, self.a)
        # The regular loop tries a push first. Its refusal still permits a fetch and ingest on this pass.
        with self.assertRaises(state_tool.StateError) as held:
            collab.sync_once(self.a.directory, remote=partitions.REMOTE)
        self.assertEqual(held.exception.code, "writer_not_owned")
        self.assertEqual(self.a.journal(), expected)
        self.assertEqual(owner.read(number)["receipt"], receipt)
        self.assertEqual(collab.sync_once(self.a.directory, remote=partitions.REMOTE)["held"], {})
        resume()

    def test_the_originating_seat_recovers_its_own_private_history_without_opening_a_public_route(self):
        from tests import test_run_delivery_questions as questions
        import decisions
        owner = questions.private_lead(self, self.a.directory, delivery=KEY)
        number = owner.ask(questions.private_question())
        receipt = owner.answer(number, owner.read(number)["revision"], "session", "wait")
        protected = owner.ask(questions.private_question())
        with mock.patch.dict(self.authority, route={"sessionOnly": ["ambiguous-intent"]}):
            secret = owner.answer(protected, owner.read(protected, direct=True)["revision"], "session", "wait")
        expected = self.a.journal()
        self.a.push()
        shutil.rmtree(self.a.directory)
        restored = self.a.take()
        self.assertEqual(restored["held"], {})
        self.assertEqual(self.a.journal(), expected)
        self.assertEqual(owner.read(number)["receipt"], receipt)
        self.assertNotIn("receipt", owner.read(protected))
        self.assertEqual(owner.read(protected, direct=True)["receipt"], secret)
        with mock.patch.object(decisions, "terminal_identity", return_value="other"), self.assertRaises(decisions.Refused):
            owner.read(protected, direct=True)
        self.refused("writer_not_owned", lambda: state_tool.append_journal(
            self.a.directory, kind="question.asked", data=questions.private_question()), self.a)
        self.b.take()
        self.assertEqual(sum(item["kind"] == "question.answered" for item in self.b.journal()), 2)
        self.assertNotIn(secret["operation"], json.dumps(self.b.journal()))

    def test_only_the_original_delivery_holder_can_resolve_and_peers_ingest_only_progress(self):
        from tests import test_run_delivery_questions as questions
        import decisions
        owner = questions.private_lead(self, self.a.directory, delivery=KEY)
        number = owner.ask(questions.private_question())
        revision = owner.read(number)["revision"]
        self.a.push()
        self.b.take()
        peer = decisions.Lead(self.b.directory, lambda: dict(self.authority, directory=str(self.b.directory)))
        self.assertTrue(self.b.journal()[-1]["data"]["private"])
        before = self.b.surfaces(self.remote)
        with self.assertRaises(decisions.Refused):
            peer.answer(number, revision, "session", "wait")
        self.assertEqual(self.b.surfaces(self.remote), before)
        owner.answer(number, revision, "session", "replan")
        # Even an exact copy of the holder's actual event cannot be supplied by a local journal caller.
        self.refused("writer_not_owned", lambda: state_tool._append_journal_locked(
            self.b.directory, self.b.state(), self.b.journal(), self.a.journal()[-1]), self.b)
        self.a.push()
        self.b.take()
        self.assertEqual(self.b.journal()[-1]["kind"], "question.answered")
        self.assertNotIn("private-answer", json.dumps(self.b.journal()))
        self.assertEqual(sum(row["kind"] == "question.answered" for row in self.a.journal()), 1)


class WriteAndTransferTests(ScopeFixture):
    """Only a scope's holder writes its fields, passes it on, or, holding delivery, admits a seat."""

    def test_a_non_holders_write_to_a_delivery_field_is_refused_naming_the_holder_and_the_holders_is_applied(self) -> None:
        said = self.refused("scope.not_held", lambda: self.b.patch({"meta": {"headline": "b's"}}), self.b)
        self.assertIn(f"seat {self.first}", str(said))
        self.assertEqual(self.a.patch({"meta": {"headline": "a's"}})["meta"]["headline"], "a's")
        # A journalled patch is checked the same way.
        self.a.patch({"finish": [{"id": "acs", "text": "It works.", "met": False}]})
        self.exchange(self.a, self.b)
        self.refused("scope.not_held", lambda: state_tool.journal_patched(
            self.b.directory, version=self.b.state()["version"], selector="finish[id=acs]", changes={"met": True},
            kind="decision.recorded", data={"text": "Met.", "why": "A fixture."}), self.b)

    def test_only_the_holder_passes_a_scope_on(self) -> None:
        self.refused("scope.not_held", lambda: collab.give_scope(self.b.directory, "delivery", self.second), self.b)
        given = collab.give_scope(self.a.directory, "lane:lane-1", self.second)
        self.assertEqual(given["data"], {"scope": "lane:lane-1", "from": self.first, "to": self.second})
        self.refused("scope.not_held", lambda: collab.give_scope(self.a.directory, "lane:lane-1", self.second), self.a)
        journal = self.a.journal()
        self.assertEqual((state_tool.holder(journal, "lane:lane-1"), state_tool.holder(journal, "lane:lane-2")),
                         (self.second, self.first))
        self.assertTrue(state_tool.holds(journal, self.second, "lane:*"))
        # A transfer only its holder made counts: a forged one, from a seat that does not hold the scope, does not.
        forged = {**journal[-1], "origin": {"seat": self.second, "seq": 99, "seen": {}},
                  "data": {"scope": "delivery", "from": self.second, "to": self.second}}
        self.assertEqual(state_tool.holder([*journal, forged], "delivery"), self.first)

    def test_a_seat_admitted_by_a_non_holder_is_refused_and_re_admission_by_the_holder_changes_its_approver(self) -> None:
        third = self.join(self.c, admit=False)
        self.b.take()
        self.refused("scope.not_held", lambda: collab.admit_seat(self.b.directory, third), self.b)
        code, said = self.cli(self.b, "seat", "admit", "--seat", third)
        self.assertEqual((code, said["code"]), (1, "scope.not_held"))
        # An admission journalled straight from a seat that does not hold delivery counts on no machine.
        state_tool.append_journal(self.b.directory, kind="seat.admitted",
                                  data={"seat": third, "label": "C", "approver": True})
        self.exchange(self.a, self.b)
        for machine in (self.a, self.b):
            self.assertEqual(machine.state()["meta"]["collab"]["seats"][third]["admitted"], False)
            self.assertFalse(collab.permitted(machine.journal(), third))
        code, said = self.cli(self.a, "seat", "admit", "--seat", third, "--no-approver")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.a.state()["meta"]["collab"]["seats"][third]["approver"], False)
        again = collab.admit_seat(self.a.directory, third, approver=True)
        self.assertEqual(again["data"]["approver"], True)
        self.assertEqual(self.a.state()["meta"]["collab"]["seats"][third]["approver"], True)
        self.assertEqual(collab.admit_seat(self.a.directory, third, approver=True)["id"], again["id"])

    def cli(self, machine: partitions.Machine, *arguments: str) -> tuple[int, dict]:
        ran = subprocess.run([sys.executable, "-B", str(partitions.TOOL), "--dir", str(machine.directory), *arguments],
                             capture_output=True, text=True, env=dict(os.environ))
        return ran.returncode, json.loads(ran.stdout)

    def test_the_scope_commands_request_decline_and_give(self) -> None:
        self.b.take()
        code, asked = self.cli(self.b, "scope", "request", "--scope", "queue", "--reason", "I'm on tonight.")
        self.assertEqual(code, 0, asked)
        self.b.push()
        self.a.take()
        request = self.a.local_id(self.second, asked["entry"]["origin"]["seq"])
        self.assertEqual([entry["id"] for entry in collab.open_requests(self.a.journal())], [request])
        code, said = self.cli(self.a, "scope", "decline", "--request", str(request))
        self.assertEqual((code, said["entry"]["answers"]), (0, [request]), said)
        self.assertEqual(collab.open_requests(self.a.journal()), [])
        code, said = self.cli(self.a, "scope", "give", "--scope", "queue", "--to", self.second)
        self.assertEqual(code, 0, said)
        self.assertEqual(state_tool.holder(self.a.journal(), "queue"), self.second)
        # A request answered by a transfer stays answered once the scope comes back.
        code, asked = self.cli(self.a, "scope", "request", "--scope", "lane:lane-2", "--reason", "Mine.")
        self.assertEqual((code, asked["code"]), (1, "scope.held"))
        self.a.push()
        self.b.take()
        collab.request_scope(self.b.directory, "lane:lane-2", "I'll take lane 2.")
        self.b.push()
        self.a.take()
        collab.give_scope(self.a.directory, "lane:lane-2", self.second)
        self.a.push()
        self.b.take()
        collab.give_scope(self.b.directory, "lane:lane-2", self.first)
        self.b.push()
        self.a.take()
        self.assertEqual([entry["data"]["scope"] for entry in collab.open_requests(self.a.journal())], [])
        self.assertEqual(self.cli(self.a, "scope", "give", "--scope", "nowhere", "--to", self.second)[1]["code"],
                         "scope.invalid")
        self.refused("collab.seat_unknown", lambda: collab.give_scope(self.a.directory, "lane:lane-3", "s-000000000000"),
                     self.a)


class AutoGrantTests(ScopeFixture):
    """With collab.autoGrant on, the delivery holder passes a requested section nobody holds; never another."""

    def setUp(self) -> None:
        super().setUp()
        self.third = self.join(self.c)
        collab.give_scope(self.a.directory, "plan:## Decisions", self.third)
        self.a.push()
        self.b.take()
        for scope in ("plan:## Scope", "plan:## Decisions", "queue"):
            collab.request_scope(self.b.directory, scope, "I'm writing it.")
        self.b.push()
        self.a.take()

    def test_a_request_for_an_unclaimed_section_is_granted_and_one_for_a_held_section_or_the_queue_is_not(self) -> None:
        settings = self.root / "run-delivery.json"
        settings.write_text(json.dumps({"collab": {"autoGrant": True}}), encoding="utf-8")
        self.assertTrue(collab.auto_grant_setting(settings))
        given = collab.auto_grants(self.a.directory, enabled=collab.auto_grant_setting(settings))
        self.assertEqual([entry["data"]["scope"] for entry in given], ["plan:## Scope"])
        journal = self.a.journal()
        self.assertEqual(state_tool.holder(journal, "plan:## Scope"), self.second)
        self.assertEqual(state_tool.holder(journal, "plan:## Decisions"), self.third)
        self.assertEqual(state_tool.holder(journal, "queue"), self.first)
        self.assertEqual(sorted(entry["data"]["scope"] for entry in collab.open_requests(journal)),
                         ["plan:## Decisions", "queue"])
        self.assertEqual(state_tool.held_sections(journal, self.second, PLAN), ["## Scope"])
        self.assertEqual(state_tool.held_sections(journal, self.first, PLAN), ["(preamble)", "# A plan"])
        # A section nobody holds goes with delivery, wherever delivery goes.
        self.give("delivery", self.b)
        journal = self.b.journal()
        self.assertEqual(state_tool.holder(journal, "plan:# A plan"), self.second)
        self.assertEqual(state_tool.held_sections(journal, self.second, PLAN), ["(preamble)", "# A plan", "## Scope"])

    def test_a_request_stays_open_after_a_transfer_to_another_seat_or_one_made_before_it(self) -> None:
        # The scope went to another seat after the request: the request is still open.
        self.c.take()
        collab.request_scope(self.c.directory, "lane:lane-3", "I'll take lane 3.")
        self.c.push()
        self.a.take()
        collab.give_scope(self.a.directory, "lane:lane-3", self.second)
        # The scope went to the requester, and came back, before it asked: that transfer answers nothing.
        collab.give_scope(self.a.directory, "lane:lane-4", self.third)
        self.a.push()
        self.c.take()
        collab.give_scope(self.c.directory, "lane:lane-4", self.first)
        collab.request_scope(self.c.directory, "lane:lane-4", "Lane 4 again.")
        self.c.push()
        self.a.take()
        asked = {entry["data"]["scope"] for entry in collab.open_requests(self.a.journal())
                 if entry["origin"]["seat"] == self.third}
        self.assertEqual(asked, {"lane:lane-3", "lane:lane-4"})

    def test_with_auto_grant_off_the_request_stays_open(self) -> None:
        settings = self.root / "run-delivery.json"
        settings.write_text(json.dumps({"collab": {"autoGrant": False}}), encoding="utf-8")
        self.assertEqual(collab.auto_grants(self.a.directory, enabled=collab.auto_grant_setting(settings)), [])
        self.assertFalse(collab.auto_grant_setting(self.root / "absent.json"))
        # Only the delivery holder grants: b, which holds no delivery, grants nothing even with its own requests open.
        self.assertEqual(collab.auto_grants(self.b.directory, enabled=True), [])
        self.assertEqual(len(collab.open_requests(self.a.journal())), 3)
        self.assertEqual(state_tool.holder(self.a.journal(), "plan:## Scope"), self.first)


class SyncFilterTests(ScopeFixture):
    """A peer's value counts only if its seat held a scope that may write it when it wrote it."""

    def test_a_delivery_field_from_a_seat_that_does_not_hold_delivery_is_ignored_and_the_holders_is_applied(self) -> None:
        headline = json.loads((self.a.directory / state_tool.FIELD_ORIGINS_FILE).read_text())["meta/headline"]
        replaces = {"seat": headline["seat"], "seq": headline["seq"],
                    "digest": state_tool.value_digest(self.a.state()["meta"]["headline"])}
        self.plant(self.second, [{"path": "meta/headline", "value": "b's", "replaces": replaces,
                                  "origin": {"seat": self.second, "seq": 1}}])
        taken = self.a.take()
        self.assertEqual((taken["held"], self.a.state()["meta"]["headline"]), ({}, "Shared"))
        self.a.patch({"meta": {"headline": "a's"}})
        self.a.push()
        self.b.take()
        self.assertEqual(self.b.state()["meta"]["headline"], "a's")

    def test_a_value_written_while_its_seat_held_the_lane_counts_and_one_written_after_it_passed_it_on_does_not(self) -> None:
        self.a.patch({"lanes": [LANE_ROW]})
        self.give("lane:lane-1", self.b)
        # b journals nothing after taking the lane: its own last entry is still its request to join, from before the
        # transfer, so only the seen its write carries says it held lane-1.
        own = [entry for entry in self.b.journal() if entry["origin"]["seat"] == self.second]
        self.assertEqual(own[-1]["kind"], "seat.requested")
        self.focus(self.b, "b's, holding lane-1")
        collab.give_scope(self.b.directory, "lane:lane-1", self.first)
        self.b.push()
        # a ingests the transfer, which comes after the value's origin, and then the value: it counts.
        self.a.take()
        self.assertEqual(state_tool.holder(self.a.journal(), "lane:lane-1"), self.first)
        self.assertEqual(self.lane_focus(self.a), "b's, holding lane-1")
        # b, no longer holding lane-1, is refused on its own machine; a write its partition carries anyway, after the
        # transfer, is ignored by its peers.
        self.refused("scope.not_held", lambda: self.focus(self.b, "b's, after passing lane-1 on"), self.b)
        after = next(entry for entry in reversed(self.b.journal()) if entry["kind"] == "scope.transferred")["origin"]
        self.plant(self.second, [{"path": "lanes[id=lane-1]/focus", "value": "b's, after passing lane-1 on",
                                  "origin": {"seat": self.second, "seq": after["seq"], "seen": after["seen"]}}])
        self.a.take()
        self.assertEqual(self.lane_focus(self.a), "b's, holding lane-1")

    def focus(self, machine: partitions.Machine, text: str) -> None:
        state_tool.patch(machine.directory, writer="lead", version=machine.state()["version"],
                         selector="lanes[id=lane-1]", changes={"focus": text})

    def lane_focus(self, machine: partitions.Machine) -> str:
        return next(row for row in machine.state()["lanes"] if row["id"] == "lane-1")["focus"]

    def test_a_queue_element_a_lane_makes_starts_with_the_queues_fields_at_their_starting_values(self) -> None:
        self.give("lane:lane-1", self.b)
        self.b.patch({"queue": [partitions.queue_element("APP-9")]})
        partition, _ = collab.build_partition(self.b.directory)
        planted = [{**item, "value": "merged"} if item["path"] == "queue[subject=APP-9]/stage" else item
                   for item in partition["slice"]]
        self.plant(self.second, planted)
        self.a.take()
        self.assertEqual([item["stage"] for item in self.a.state()["queue"] if item["subject"] == "APP-9"], [])

    def test_concurrent_follow_ups_from_delivery_and_a_lane_both_survive(self) -> None:
        self.give("lane:lane-1", self.b)
        self.a.patch({"followups": [{"id": "F-1", "title": "From the lead.", "reference": None}]})
        self.b.patch({"followups": [{"id": "F-2", "title": "From lane-1's acceptance.", "reference": None}]})
        self.exchange(self.a, self.b)
        self.assertConverged(self.a, self.b)
        self.assertEqual(sorted(item["id"] for item in self.a.state()["followups"]), ["F-1", "F-2"])


class LabelTests(ScopeFixture):
    """A label is display only: swapping two seats' labels, or giving both one, changes no holder and no refusal."""

    def test_holders_refusals_and_lane_ownership_are_the_same_whatever_the_labels(self) -> None:
        self.give("lane:lane-1", self.b)
        self.a.patch({"laneOwnership": {"lane-1": ["skills/a/*"]}})
        self.exchange(self.a, self.b)

        def seen() -> tuple:
            journal = self.b.journal()
            try:
                self.b.patch({"meta": {"headline": "b's"}})
                refusal = None
            except state_tool.StateError as error:
                refusal = error.code
            return (state_tool.holder(journal, "delivery"), state_tool.holder(journal, "lane:lane-1"),
                    state_tool.holds(journal, self.second, "lane:lane-1"), refusal, self.b.state()["laneOwnership"])
        before = seen()
        self.assertEqual(before, (self.first, self.second, True, "scope.not_held", {"lane-1": ["skills/a/*"]}))
        for first_label, second_label in (("B", "A"), ("Same", "Same")):
            with self.subTest(labels=(first_label, second_label)):
                collab.label_seat(self.a.directory, first_label)
                collab.label_seat(self.b.directory, second_label)
                self.exchange(self.a, self.b)
                seats = self.b.state()["meta"]["collab"]["seats"]
                self.assertEqual((seats[self.first]["label"], seats[self.second]["label"]), (first_label, second_label))
                self.assertEqual(seen(), before)


class FieldMapTests(unittest.TestCase):
    """Every delivery-state/1 property has a row, and an unshared record ignores scopes."""

    def test_every_property_has_a_row_and_one_added_without_a_row_is_named(self) -> None:
        schema = state_tool.load_schema("delivery-state/1")
        self.assertEqual(state_tool.field_map_gaps(schema), [])
        for place, expected in (("top", "top: planted"), ("meta", "meta: planted"), ("lanes", "lanes: planted"),
                                ("queue", "queue: planted"), ("planned", "planned: planted")):
            with self.subTest(place=place):
                planted = json.loads(json.dumps(schema))
                if place == "top":
                    target = planted["properties"]
                elif place == "meta":
                    target = planted["properties"]["meta"]["properties"]
                else:
                    node = planted["properties"][place]["items"]
                    target = (planted["$defs"][node["$ref"].rsplit("/", 1)[1]] if "$ref" in node else node)["properties"]
                target["planted"] = {"type": "string"}
                self.assertEqual(state_tool.field_map_gaps(planted), [expected])

    def test_the_map_names_the_d6_rows(self) -> None:
        state = {"meta": {}, "lanes": [LANE_ROW], "queue": [{"subject": "K", "lane": "lane-2"}],
                 "planned": [{"subject": "J", "lane": None}]}
        for path, scopes in (("meta/headline", ("delivery",)), ("meta/baseHead", ("queue",)), ("meta/updatedAt", "local"),
                             ("version", "local"), ("schemaVersion", "tool"), ("liveFlakes", ("queue",)),
                             ("lanes[id=lane-1]/focus", ("lane:lane-1", "queue")), ("lanes[id=lane-1]/title", ("delivery",)),
                             ("queue[subject=K]/stage", ("queue",)), ("queue[subject=K]/head", ("lane:lane-2",)),
                             ("queue[subject=K]", ("lane:lane-2", "delivery")), ("planned[subject=J]/title", ("delivery",)),
                             ("followups[id=F]", ("delivery", "lane:*")), ("regionsSettled", ("delivery",))):
            with self.subTest(path=path):
                self.assertEqual(state_tool.path_scopes(state, path), scopes)

    def test_an_unshared_record_ignores_scopes(self) -> None:
        folder = partitions.tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        directory = Path(folder.name) / "record"
        state_tool.init(directory, "Unshared")
        written = state_tool.patch(directory, writer="lead", version=1, changes={"meta": {"headline": "Renamed"},
                                                                                "lanes": [LANE_ROW]})
        self.assertEqual(written["meta"]["headline"], "Renamed")
        self.assertEqual(state_tool.scope_violations(directory, state_tool.initial_state("x"), written), [])
        self.assertIsNone(state_tool.holder(state_tool.read_journal(directory), "delivery"))


class WaitKindTests(ScopeFixture):
    """A peer's feedback, request for a scope and request to join each wake the lead's wait."""

    def test_each_new_wait_kind_wakes_wait_once_ingested(self) -> None:
        self.assertLessEqual({"feedback.raised", "scope.requested", "seat.requested"}, state_tool.WAIT_KINDS)
        through = self.a.journal()[-1]["id"]
        collab.request_scope(self.b.directory, "queue", "I'm on tonight.")
        state_tool.append_journal(self.b.directory, kind="feedback.raised",
                                  data={"anchor": "## Scope", "text": "Leaves out Windows.", "blocking": True})
        self.b.push()
        self.c.take()
        collab.request_seat(self.c.directory)
        self.c.push()
        self.a.take()
        code, woke = partitions.wait(self.a.directory, through)
        self.assertEqual((code, sorted(event["kind"] for event in woke["events"])),
                         (0, ["feedback.raised", "scope.requested", "seat.requested"]))


if __name__ == "__main__":
    unittest.main()
