"""The lead's question to the operator, and its answer, as facts: `lead-ask`, `lead-answer --session` and `lead-reply`,
the "Needs you" items they leave, a peer's message waking a shared record's wait, and the rule that no agent posts to or
reads a messaging channel itself.

The commands run in this process on a real record made by the state tool, each accepted one journalling through the
tool as the command does; "Needs you" is read with needs_you itself, nothing outside the record answering.
"""

from __future__ import annotations

import contextlib
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests import test_collab_partitions as partitions
from tests import test_waits as waits

ROOT = Path(__file__).resolve().parents[1]
PRODUCT_ROOT = waits.PRODUCT_ROOT
run_delivery, state_tool = waits.run_delivery, waits.state_tool
OPTIONS = ["ship=Ship it today", "hold=Hold it a week"]
REASONS = ("release-approval", "scope-change", "irreversible-action", "access-grant", "no-lane-can-start",
           "ambiguous-intent")


def asked(text: str = "Ship the candidate?", recommend: str = "Ship it.", reason: str = "release-approval",
          option: list[str] | None = None, not_holding: bool = False, subject: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(text=text, recommend=recommend, reason=reason, option=option, not_holding=not_holding,
                           subject=subject)


def answered(question: object, text: str = "Ship it.", choice: str | None = None, by: str = "ama") -> SimpleNamespace:
    return SimpleNamespace(id=str(question), text=text, choice=choice, by=by, session=True)


class QuestionRecord(unittest.TestCase):
    """A fresh record for each case, and the three commands run against it in this process."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name) / "state"
        state_tool.init(self.state, "Questions")
        # A delivery's record starts with its own start, so the first entry is never a question.
        state_tool.append_journal(self.state, kind="record.started", data={"base": {"ref": "main", "head": "a" * 40}})
        here = SimpleNamespace(release=PRODUCT_ROOT, state=self.state)
        for patcher in (mock.patch.object(run_delivery, "cfg", lambda: here),
                        mock.patch.object(run_delivery, "CFG", None),
                        mock.patch.dict(sys.modules, {"delivery_state": state_tool})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def journal(self) -> list[dict]:
        return state_tool.read_journal(self.state)

    def run_command(self, handler, args: SimpleNamespace) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            handler(args)
        return out.getvalue()

    def refused(self, handler, args: SimpleNamespace, words: str) -> None:
        before = self.journal()
        with self.assertRaises(run_delivery.Stop) as refusal:
            self.run_command(handler, args)
        self.assertIn(words, str(refusal.exception))
        self.assertEqual(self.journal(), before, "a refusal journals nothing")

    def ask(self, **given) -> int:
        out = self.run_command(run_delivery.lead_ask, asked(**given))
        number = self.journal()[-1]["id"]
        self.assertIn(f"recorded question {number}", out)
        return number

    def needs(self, document: dict | None = None) -> list[dict]:
        """needs_you on the record, as test_waits runs it: no tracker, no fullHealth, a listener running."""
        document = document or run_delivery.load_state()
        return [item for item in waits.NeedsYouRowTests.needs_you(None, document)
                if item["kind"] in ("question", "unansweredMessage")]

    def message(self, **data: object) -> int:
        """A roster message the messaging loop would journal."""
        facts = {"sender": "ama", "senderRef": "u-1", "messageRef": f"m-{len(self.journal())}", "replyTo": "p-1",
                 "text": "How far along is it?", "truncated": False, **data}
        return state_tool.append_journal(self.state, kind="message.received", data=facts)["id"]


class AskingTests(QuestionRecord):
    def test_a_question_with_two_or_six_options_is_journalled_with_its_recommendation_and_reason(self) -> None:
        six = [f"o{n}=Option {n}" for n in range(1, 7)]
        for option in (OPTIONS, six):
            with self.subTest(options=len(option)):
                number = self.ask(option=option, subject="APP-12")
                entry = self.journal()[-1]
                self.assertEqual((entry["kind"], entry["subject"]), ("question.asked", "APP-12"))
                self.assertEqual(entry["data"], {
                    "text": "Ship the candidate?", "recommendation": "Ship it.", "reason": "release-approval",
                    "options": [dict(zip(("id", "label"), one.split("=", 1))) for one in option], "holding": True})
                self.assertEqual(entry["id"], number)
        # Without options, and asked not to hold the close.
        self.ask(not_holding=True, reason="ambiguous-intent")
        self.assertEqual(self.journal()[-1]["data"], {"text": "Ship the candidate?", "recommendation": "Ship it.",
                                                      "reason": "ambiguous-intent", "holding": False})

    def test_each_question_out_of_form_is_refused_and_journals_nothing(self) -> None:
        seven = [f"o{n}=Option {n}" for n in range(1, 8)]
        for name, args, words in (
                ("one option", asked(option=OPTIONS[:1]), "a question offers 2 to 6 options, not 1"),
                ("seven options", asked(option=seven), "a question offers 2 to 6 options, not 7"),
                ("ids equal without case", asked(option=["Ship=Ship it", "sHIP=Hold it"]),
                 "--option ids Ship and sHIP are equal compared without case"),
                ("an empty recommendation", asked(recommend="  "), "--recommend is required"),
                ("an unknown reason", asked(reason="curiosity"), "--reason 'curiosity' is not a reason"),
                ("an option without its label", asked(option=["ship=", "hold=Hold"]), "is not ID=LABEL"),
                ("an id out of form", asked(option=["-ship=Ship", "hold=Hold"]), "is not an option id")):
            with self.subTest(name):
                self.refused(run_delivery.lead_ask, args, words)

    def test_every_reason_lead_authority_names_is_taken(self) -> None:
        for reason in REASONS:
            with self.subTest(reason=reason):
                self.ask(reason=reason)
        self.assertEqual([entry["data"]["reason"] for entry in self.journal()[1:]], list(REASONS))


class AnsweringTests(QuestionRecord):
    def test_an_answer_in_the_session_is_journalled_with_via_session_and_the_offered_choice(self) -> None:
        number = self.ask(option=OPTIONS)
        out = self.run_command(run_delivery.lead_answer, answered(number, choice=" SHIP "))
        entry = self.journal()[-1]
        self.assertEqual((entry["kind"], entry["data"]), ("question.answered", {
            "question": number, "answer": "Ship it.", "by": "ama", "via": "session", "choice": "ship"}))
        self.assertIn(f"recorded the answer to question {number} (journal entry {entry['id']})", out)

    def test_an_answered_question_an_unoffered_choice_and_an_entry_that_is_no_question_are_refused(self) -> None:
        number = self.ask(option=OPTIONS)
        plain = self.ask()
        self.refused(run_delivery.lead_answer, answered(number, choice="wait"),
                     f"question {number} offers no option 'wait': its options are ship, hold")
        self.refused(run_delivery.lead_answer, answered(plain, choice="ship"),
                     f"question {plain} offers no option 'ship': it offered none")
        self.refused(run_delivery.lead_answer, answered(1), "journal entry 1 isn't a question.asked (record.started)")
        self.refused(run_delivery.lead_answer, answered(99), "the journal holds no entry 99")
        self.refused(run_delivery.lead_answer, answered(number, text=" "), "--text is required")
        self.refused(run_delivery.lead_answer, answered(number, by=""), "--by is required")
        self.run_command(run_delivery.lead_answer, answered(number))
        first = self.journal()[-1]["id"]
        self.refused(run_delivery.lead_answer, answered(number),
                     f"question {number} is already answered, by entry {first}")

    def test_a_reply_names_a_message_or_a_question_and_nothing_else(self) -> None:
        number = self.ask()
        message = self.message()
        for target in (message, number):
            with self.subTest(to=target):
                self.run_command(run_delivery.lead_reply, SimpleNamespace(to=str(target), text="Noted."))
                self.assertEqual(self.journal()[-1]["data"], {"text": "Noted.", "inReplyTo": target})
        self.refused(run_delivery.lead_reply, SimpleNamespace(to="1", text="Noted."),
                     "journal entry 1 isn't a message.received or a question.asked (record.started)")
        self.refused(run_delivery.lead_reply, SimpleNamespace(to=str(message), text=" "), "--text is required")


class NeedsYouTests(QuestionRecord):
    def test_an_open_question_holds_the_close_for_the_operator_and_its_answer_clears_it(self) -> None:
        number = self.ask(option=OPTIONS, subject="APP-12")
        quiet = self.ask(text="Which scope?", reason="scope-change", not_holding=True)
        items = self.needs()
        self.assertEqual([(item["kind"], item["who"], item["holding"]) for item in items],
                         [("question", "operator", True), ("question", "operator", False)])
        self.assertEqual(items[0]["said"]["headline"], f"Question {number} for the operator on APP-12")
        self.assertEqual(items[0]["said"]["why"], "Ship the candidate? The lead recommends: Ship it.")
        self.assertEqual((items[0]["said"]["who"], items[0]["said"]["clears"]), ("You", "Clears when its answer is recorded."))
        self.assertEqual(items[1]["said"]["headline"], f"Question {quiet} for the operator")
        self.run_command(run_delivery.lead_answer, answered(number, choice="ship"))
        self.assertEqual([item["source"] for item in self.needs()], [f"journal entry {quiet} (question.asked)"])

    def test_an_unanswered_message_is_the_leads_until_a_reply_an_answer_or_a_decision_names_it(self) -> None:
        number = self.ask()
        replied, decided, automatic = self.message(), self.message(question=number), self.message(text="ship it")
        withheld = state_tool.append_journal(self.state, kind="message.received", data={
            "sender": "ama", "senderRef": "u-1", "messageRef": "m-9", "replyTo": "p-1", "withheld": "secret",
            "truncated": False})["id"]
        items = self.needs()
        self.assertEqual([(item["kind"], item["who"], item["holding"]) for item in items],
                         [("question", "operator", True)] + [("unansweredMessage", "lead", False)] * 4)
        self.assertEqual(items[2]["said"]["headline"], f"A message from ama about question {number}")
        self.assertEqual(items[1]["said"]["headline"], "A message from ama")
        self.assertEqual(items[1]["said"]["why"], "How far along is it?")
        self.assertEqual(items[4]["said"]["why"], "")
        self.assertIn("its text is withheld", items[4]["text"])
        # An automatic reply names the message and answers nothing; the lead's own reply, and a decision because of it,
        # each clear theirs.
        state_tool.append_journal(self.state, kind="message.sent",
                                  data={"text": "The lead isn't listening.", "inReplyTo": automatic, "auto": "not-listening"})
        self.run_command(run_delivery.lead_reply, SimpleNamespace(to=str(replied), text="It is in review."))
        state_tool.append_journal(self.state, kind="decision.recorded", data={"text": "Ship", "why": "ama said so"},
                                  because=[decided])
        self.assertEqual([item["source"] for item in self.needs()], [f"journal entry {number} (question.asked)", f"journal entry {automatic} (message.received)",
                                f"journal entry {withheld} (message.received)"])

    def test_on_a_shared_record_both_items_are_the_deliverys(self) -> None:
        self.ask()
        self.message()
        document = waits.shared(run_delivery.load_state(), gives=())
        with mock.patch.object(state_tool, "local_seat", lambda directory, key: waits.SEAT_A):
            items = self.needs(document)
        self.assertEqual([(item["kind"], item["scope"], item["seat"]) for item in items],
                         [("question", "delivery", waits.SEAT_A), ("unansweredMessage", "delivery", waits.SEAT_A)])
        self.assertEqual(items[0]["said"]["who"], "You")


class PeerMessageWakeTests(partitions.SharedFixture):
    """A peer's message, ingested into a shared record, wakes this seat's wait."""

    run_quietly = True

    def test_a_peers_message_wakes_the_wait_once_ingested(self) -> None:
        self.open()
        self.join(self.b)
        through = self.a.journal()[-1]["id"]
        state_tool.append_journal(self.b.directory, kind="message.received", data={
            "sender": "ben", "senderRef": "u-2", "messageRef": "m-1", "replyTo": "p-1", "text": "Go ahead.",
            "truncated": False})
        self.b.push()
        self.a.take()
        code, woke = partitions.wait(self.a.directory, through)
        self.assertEqual((code, [event["kind"] for event in woke["events"]]), (0, ["message.received"]))


# Words that would let an agent post to or read a messaging channel itself: none stands in the shipped text.
LETS_AN_AGENT_MESSAGE = (
    "post to the channel", "post it to the channel", "post to discord", "post to slack", "post in the channel",
    "message the operator", "send the operator a message", "dm the operator", "ping the operator",
    "notify the operator on", "use the messaging connector", "use your messaging connector", "with your messaging tools",
    "read the channel", "check the channel", "watch the channel", "reply in the channel", "send a message to discord",
)
# A sentence that names an agent, an act of messaging and a channel, unless it says no, never or not.
AGENT = r"\b(?:the lead|leads?|lanes?|agents?|you)\b"
ACT = r"\b(?:posts?|sends?|reads?|pings?|notif(?:y|ies)|messages?|replies)\b"
CHANNEL = r"\b(?:messaging channel|discord|slack|channel)\b"
DENIED = re.compile(r"\b(?:no|never|not|nothing|only)\b", re.IGNORECASE)


def shipped_text() -> dict[str, str]:
    """The core and run-delivery profiles' skill text, whitespace-normalized, by path."""
    members = set()
    for profile in ("core", "run-delivery", "delivery-views"):
        members.update(json.loads((ROOT / f"profiles/{profile}.json").read_text(encoding="utf-8"))["members"])
    found = {}
    for member in sorted(members):
        for path in sorted((PRODUCT_ROOT / "skills" / member).rglob("*.md")):
            found[str(path.relative_to(PRODUCT_ROOT))] = " ".join(path.read_text(encoding="utf-8").split())
    return found


class AgentRuleTests(unittest.TestCase):
    def test_orchestrate_work_says_no_agent_posts_to_or_reads_a_messaging_channel_itself(self) -> None:
        skill = " ".join((PRODUCT_ROOT / "skills/orchestrate-work/SKILL.md").read_text(encoding="utf-8").split())
        self.assertIn("No agent posts to or reads a messaging channel itself, through a host's connector or otherwise",
                      skill)
        self.assertIn("recorded in the journal as a `question.asked` with its reason and recommendation before the lead "
                      "waits on it; its answer is recorded as a `question.answered` when it is given, wherever it was "
                      "given", skill)
        self.assertIn("The lead never acts on a message without recording what it decided and why", skill)

    def test_no_shipped_text_lets_an_agent_post_to_or_read_a_messaging_channel(self) -> None:
        texts = shipped_text()
        self.assertIn("skills/run-delivery/SKILL.md", texts)
        self.assertIn("skills/orchestrate-work/SKILL.md", texts)
        caught = []
        for path, text in texts.items():
            lowered = text.lower()
            for phrase in LETS_AN_AGENT_MESSAGE:
                with self.subTest(path=path, phrase=phrase):
                    self.assertNotIn(phrase, lowered)
            for sentence in re.split(r"(?<=[.;:])\s+", text):
                if (re.search(AGENT, sentence, re.IGNORECASE) and re.search(ACT, sentence, re.IGNORECASE)
                        and re.search(CHANNEL, sentence, re.IGNORECASE)):
                    caught.append(sentence)
                    with self.subTest(path=path, sentence=sentence[:80]):
                        self.assertRegex(sentence, DENIED, "a sentence lets an agent message a channel")
        # The search reads what it means to: the rule's own sentence is one it weighs, and its "No" lets it stand.
        self.assertTrue(any(sentence.startswith("No agent posts to or reads a messaging channel itself")
                            for sentence in caught), caught)


if __name__ == "__main__":
    unittest.main()
