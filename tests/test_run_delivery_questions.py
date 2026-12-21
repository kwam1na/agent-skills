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
import os
import re
import select
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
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


def private_question():
    return {"text": "Should review wait? private-intent", "reason": "ambiguous-intent",
            "recommendation": "Wait for the original reviewer. private-reason", "holding": True,
            "options": [{"id": "wait", "label": "Wait for the original reviewer. private-answer"},
                        {"id": "replan", "label": "Ask the lead to replan."}]}


def private_lead(test, state, *, delivery="APP", route=None):
    import decisions
    test.authority = dict(directory=str(state.resolve()), repository="test-repository", delivery=delivery,
                          lead="private-lead", head="c" * 40, policy="registered", route=route)
    test.enterContext(mock.patch.object(decisions, "terminal_identity", return_value="originating-session"))
    return decisions.Lead(state, lambda: test.authority.copy())


def progress_with_receipt(test, state):
    state_tool.init(state, "Public progress for the operator")
    state_tool.append_journal(state, kind="record.started", data={"base": {"ref": "main", "head": "a" * 40}})
    lead = private_lead(test, state)
    number = lead.ask(private_question())
    receipt = lead.answer(number, lead.read(number)["revision"], "session", "wait")
    private = json.dumps(lead.read(number))
    sentinels = ("private-intent", "private-answer", "private-reason", "private-lead",
                 receipt["actor"], receipt["operation"], receipt["revision"])
    for marker in sentinels:
        test.assertIn(marker, private)
    return sentinels


@unittest.skipUnless(os.name == "posix", "The private command requires a foreground terminal.")
class RegisteredQuestions(unittest.TestCase):
    """Exercise the installed command, lead registration, original receiver and terminal together."""

    run_quietly = True

    def terminal(self, *args, answers=b"", code=0):
        # Give the installed command a controlling terminal and keep the parent in its own session.
        reader, writer = os.openpty()
        try:
            argv = [sys.executable, "-I", "-B", "-c",
                    "import fcntl,os,sys,termios; fcntl.ioctl(0,termios.TIOCSCTTY,0); os.execv(sys.argv[1],sys.argv[1:])",
                    sys.executable, "-I", "-B", str(self.fx.tool), "--delivery", "FX-1", *args]
            with subprocess.Popen(argv, cwd=self.fx.main, env=self.fx.env, start_new_session=True,
                                  stdin=writer, stdout=writer, stderr=writer) as process:
                if answers:
                    os.write(reader, answers)
                deadline, output = time.monotonic() + 60, bytearray()
                while process.poll() is None or select.select([reader], [], [], 0)[0]:
                    if time.monotonic() > deadline:
                        process.kill()
                        self.fail("The private command did not return.")
                    if select.select([reader], [], [], .1)[0]:
                        chunk = os.read(reader, 32768)
                        if not chunk:
                            break
                        output.extend(chunk)
                self.assertEqual(process.wait(timeout=5), code, output.decode())
                return output.decode()
        finally:
            os.close(reader)
            os.close(writer)

    def test_installed_writer_and_receiver_use_the_registered_lead_and_the_same_private_receipt(self):
        from tests import test_run_delivery as tools
        from tests.fixtures.messaging_adapter_fake import FakeChannel
        release = tools.installed_release()
        self.fx = fx = tools.Fixture(release.generation, release.receipt)
        self.addCleanup(fx.close)
        root, channel = fx.main, FakeChannel(fx.tmp / "private-channel.json")
        path = tools.setup_delivery(fx)
        setup = json.loads(path.read_text())
        del setup["stateDirectory"]  # Use the registered delivery's ordinary directory.
        path.write_text(json.dumps(setup, indent=2) + "\n")
        own = root / ".agents/run-delivery.json"
        conf = json.loads(own.read_text())
        conf["messaging"] = dict(adapter=channel.argv(), conversation=channel.conversation,
                                 roster=[dict(sender="sender-private", label="Receiver operator")])
        own.write_text(json.dumps(conf, indent=2) + "\n")
        tools.commit(root, "Register a test notification route")
        tools.sh("git", "push", "-q", "origin", "feature/FX-1", cwd=root)
        code, out = fx.flow("lead-init", cwd=root)
        self.assertEqual(code, 0, out)
        registry = root / ".git/agent-skills/deliveries/FX-1.json"
        registration = json.loads(registry.read_text())
        state = Path(registration["state"])
        numbers = []
        for text in ("First private request", "Second private request"):
            code, out = fx.flow("lead-ask", "--private", "--text", text, "--reason", "ambiguous-intent",
                                "--recommend", "Private suggestion", "--option", "wait=Private pause",
                                "--option", "move=Private change", cwd=root)
            self.assertEqual(code, 0, out)
            numbers.append(re.search(r"recorded question (\d+)", out)[1])
        first, second = numbers
        self.assertNotEqual(first, second)
        before = state_tool.read_journal(state)
        self.assertEqual([str(e["id"]) for e in before if e["kind"] == "question.asked"], numbers)
        registry.write_text(json.dumps(dict(registration, lead=str(fx.tmp)), indent=2) + "\n")
        denied = self.terminal("lead-answer", first, "--session", answers=b"wait\nyes\n", code=2)
        self.assertNotIn("Private pause", denied)
        self.assertEqual(state_tool.read_journal(state), before)
        registry.write_text(json.dumps(registration, indent=2) + "\n")

        def publish(*, held=False):
            result = subprocess.run([sys.executable, "-I", "-B", str(fx.tool.with_name("messaging.py")), "serve",
                                     "--repo", str(root), "--state", str(state), "--delivery", "FX-1", "--once"],
                                    cwd=root, env=fx.env, text=True, capture_output=True, timeout=60, check=True)
            self.assertEqual("stopped" in result.stdout, held, result.stdout)

        channel.configure(post_limit=64)
        publish()
        ledger = [json.loads(row) for row in (state / "messaging.jsonl").read_text().splitlines()]
        refs = [next(row["messageRef"] for row in ledger if row.get("journal") == int(number)
                     and row.get("outcome") == "post") for number in numbers]
        self.assertNotEqual(*refs)
        channel.reply(refs[1], "sender-private", "  MoVE ")
        publish()
        message = next(e for e in state_tool.read_journal(state) if e["kind"] == "message.received")
        self.assertEqual(message["data"]["question"], int(second))
        code, out = fx.flow("lead-answer", first, "--message", str(message["id"]), cwd=root)
        self.assertNotEqual(code, 0, out)
        self.assertFalse(any(e["kind"] == "question.answered" for e in state_tool.read_journal(state)))
        confirmed = self.terminal("lead-answer", first, "--session", answers=b"wait\nyes\n")
        self.assertIn("Private pause", confirmed)
        with run_delivery.messaging.ledger_lock(state, wait=False) as held:
            self.assertTrue(held)
            busy = self.terminal("lead-answer", second, "--message", str(message["id"]), code=2)
        self.assertIn("receiver is busy", busy)
        for secret in ("Answer recorded", "Receipt ", "sender-private", "MoVE", "Private change"):
            self.assertNotIn(secret, busy)
        pending = json.JSONDecoder().raw_decode(self.terminal("lead-answer", second, "--show"))[0]
        self.assertEqual(pending["status"], "accepted")
        self.assertEqual(sum(e["kind"] == "question.answered" for e in state_tool.read_journal(state)), 1)
        for _ in range(2):
            code, out = fx.flow("lead-answer", second, "--message", str(message["id"]), cwd=root)
            self.assertEqual(code, 0, out)
        direct, roster = [json.JSONDecoder().raw_decode(self.terminal("lead-answer", n, "--show"))[0]
                          for n in numbers]
        self.assertIn(direct["receipt"]["operation"], confirmed)
        self.assertEqual(roster["receipt"]["operation"], pending["receipt"]["operation"])
        self.assertEqual((direct["receipt"]["via"], direct["receipt"]["choice"]), ("session", "wait"))
        self.assertEqual((roster["receipt"]["via"], roster["receipt"]["actor"], roster["receipt"]["answer"]),
                         ("message", "sender-private", "  MoVE "))
        self.assertEqual([e["data"]["question"] for e in state_tool.read_journal(state)
                          if e["kind"] == "question.answered"], [int(first), int(second)])
        # Commit a trusted switch between two independent provider stores with the same opaque references.
        alternate = FakeChannel(fx.tmp / "unrelated.json")
        for ref in (1, 2, 3):
            alternate.post("someone", f"Unrelated thread {ref}")
        # Even unchanged adapter arguments can now reach a different backing account. No caller may
        # trust a reused ID without the original markers. The recorded answer stays visible as before.
        backing = channel.state.read_bytes()
        channel.state.write_bytes(alternate.state.read_bytes())
        channel.reply(refs[1], "sender-private", "wait")
        before = channel.snapshot()["messages"], state_tool.read_journal(state)
        publish(held=True)
        self.assertEqual((channel.snapshot()["messages"], state_tool.read_journal(state)), before)
        self.assertEqual([entry["operation"] for entry in channel.calls()], ["markers"])
        held = json.JSONDecoder().raw_decode(self.terminal("lead-answer", first, "--show"))[0]
        self.assertEqual(held["receipt"], direct["receipt"])
        self.assertEqual(held["notice"]["status"], "held")
        self.assertIn("posted earlier", held["notice"]["guidance"].lower())
        replay = self.terminal("lead-answer", second, "--message", str(message["id"]))
        self.assertIn(roster["receipt"]["operation"], replay)
        self.assertEqual((channel.snapshot()["messages"], state_tool.read_journal(state)), before)
        self.assertEqual([entry["operation"] for entry in channel.calls()], ["markers"])
        channel.state.write_bytes(backing)
        original, snapshot = own.read_bytes(), alternate.snapshot()
        conf["messaging"]["adapter"] = alternate.argv()
        own.write_text(json.dumps(conf, indent=2) + "\n")
        tools.commit(root, "Change the notification destination")
        publish(held=True)
        self.assertEqual(alternate.snapshot(), snapshot)
        own.write_bytes(original)
        tools.commit(root, "Restore the original destination")
        publish()
        publish()
        self.assertEqual(len(channel.calls("post")), 5)
        self.assertEqual(len(channel.calls("amend")), 2)
        for i, view in enumerate((direct, roster)):
            for call in (channel.calls("post")[1 + i], channel.calls("amend")[i]):
                self.assertIn(view["reference"], call["body"])
                self.assertIn("FX-1", call["body"])
                self.assertLessEqual(len(call["body"]), 64)
        shared = json.dumps([state_tool.show(state), ledger, channel.calls("post"), channel.calls("amend")])
        for value in ("Private pause", "private request", "Private suggestion", "sender-private", "  MoVE ",
                      direct["receipt"]["operation"], roster["receipt"]["operation"]):
            self.assertNotIn(value, shared)


class PrivateQuestions(QuestionRecord):
    """The private lead owns the answer. The public record owns the progress and close hold."""

    def setUp(self):
        super().setUp()
        import decisions
        self.decisions = decisions
        self.lead = private_lead(self, self.state)
        self.enterContext(mock.patch.object(decisions, "registered_lead", return_value=self.lead))
        self.number = self.lead.ask(private_question())
        self.revision = self.lead.read(self.number)["revision"]

    def test_explicit_opt_in_closes_legacy_and_raw_journal_routes_under_the_writer_lock(self):
        self.assertTrue(self.journal()[-1]["data"]["private"])
        self.assertEqual(len(self.needs()), 1)
        public = json.dumps(self.needs())
        self.assertIn("Review the choices privately", public)
        for marker in ("--text", "--by", "run_delivery.py", "private-reason", "private-answer", "private-intent"):
            self.assertNotIn(marker, public)
        self.refused(run_delivery.lead_ask, asked(), "private")
        self.refused(run_delivery.lead_answer, answered(self.number, choice="wait", by="a relay"), "terminal")
        state_tool.patch(self.state, writer="lead", version=1, changes={
            "finish": [{"id": "goal", "text": "The progress remains visible.", "met": False}]})
        for kind, data in [
            ("question.asked", private_question()), ("question.asked", dict(private_question(), private=True)),
            ("question.answered", dict(question=self.number, by="Operator", via="session", answer="wait")),
            ("question.answered", dict(question=self.number, by="Operator", via="dashboard", answer="wait")),
        ]:
            before = state_tool.show(self.state)
            with self.assertRaisesRegex(state_tool.StateError, "private"):
                state_tool.append_journal(self.state, kind=kind, data=data)
            with self.assertRaisesRegex(state_tool.StateError, "private"):
                state_tool.journal_patched(self.state, kind=kind, data=data, version=2,
                                           selector="finish[id=goal]", changes={"met": True})
            self.assertEqual(state_tool.show(self.state), before)
        # The real element is writable with an ordinary journal entry.
        result = state_tool.journal_patched(self.state, kind="decision.recorded", data={"text": "Done", "why": "Pass"},
                                           version=2, selector="finish[id=goal]", changes={"met": True})
        self.assertTrue(result["state"]["finish"][0]["met"])

    def test_direct_terminal_after_dashboard_exit_and_same_response_on_both_surfaces(self):
        with self.decisions.QuestionDashboard(self.lead, self.number) as dashboard:
            dashboard.revoke()
        args = SimpleNamespace(id=self.number, session=True, text=None, by=None, choice=None, message=None)
        with mock.patch("builtins.input", side_effect=["wait", "yes"]):
            reply = self.run_command(run_delivery.lead_answer, args)
        view = self.lead.read(self.number)
        receipt = view["receipt"]
        self.assertEqual((view["status"], receipt["via"], receipt["choice"], receipt["revision"]),
                         ("recorded", "session", "wait", self.revision))
        self.assertEqual(receipt["appliedBy"], "private-lead")
        self.assertNotEqual(receipt["by"], receipt["appliedBy"])
        self.assertEqual(self.needs(), [])
        self.assertIn(receipt["operation"], reply)
        self.assertIn("wait · Wait for the original reviewer", reply)
        self.assertNotIn("sourceRevision", reply)
        shown = self.run_command(run_delivery.lead_answer, SimpleNamespace(id=self.number, show=True))
        self.assertEqual(json.loads(shown)["receipt"], receipt)
        for value in ("private-answer", "private-lead", receipt["operation"], self.revision, receipt["by"]):
            self.assertIn(value, shown)
            self.assertNotIn(value, json.dumps(self.journal()))
        self.assertIn("question.answered", json.dumps(self.journal()))

    def test_unavailable_private_storage_never_restores_legacy_permissions(self):
        path = self.decisions.private_file(self.state, self.journal()[-1])
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
        before = self.journal()
        path.chmod(0o644)
        with self.assertRaises(self.decisions.Refused):
            self.lead.read(self.number)
        path.chmod(0o600)
        self.assertEqual(self.lead.read(self.number)["status"], "open")
        old = path.with_suffix(".bak")
        path.rename(old)
        for symlink in (False, True):
            if symlink:
                path.symlink_to(old)
            with self.assertRaises(self.decisions.Refused):
                self.lead.answer(self.number, self.revision, "session", "wait")
            self.refused(run_delivery.lead_ask, asked(), "private")
            self.assertEqual(self.journal(), before)

    def test_cancelling_the_terminal_confirmation_leaves_no_intent_or_effect(self):
        args = SimpleNamespace(id=self.number, session=True, text=None, by=None, choice=None, message=None)
        before = self.journal()
        for answers in ([""], ["wait", "no"], ["replan", ""]):
            with mock.patch("builtins.input", side_effect=answers):
                self.run_command(run_delivery.lead_answer, args)
            self.assertEqual(self.journal(), before)
            self.assertEqual(self.lead.read(self.number)["status"], "open")

    def test_ambiguous_private_options_never_reach_storage_and_failures_do_not_repeat_input(self):
        marker = "confidential-input-marker"
        before = self.journal()
        with mock.patch.object(self.decisions, "persist", wraps=self.decisions.persist) as save:
            for ids in (("wait", "wait"), ("Wait", "wait")):
                details = dict(private_question(), options=[dict(id=ids[0], label="Wait"),
                                                            dict(id=ids[1], label="Do the opposite")])
                with self.subTest(ids=ids), self.assertRaises(self.decisions.Refused):
                    self.lead.ask(details)
            for option, reason in (([f"={marker}"], "ambiguous-intent"), ([marker], "ambiguous-intent"),
                                   ([f"bad!{marker}=Wait"], "ambiguous-intent"),
                                   ([f"{marker}=Wait", f"{marker}=Do the opposite"], "ambiguous-intent"),
                                   ([f"{marker}=Wait", f"{marker.upper()}=Go"], "ambiguous-intent"),
                                   (OPTIONS, marker)):
                for private in (True, False):
                    arguments = asked(text=marker, option=option, reason=reason)
                    arguments.private = private
                    with self.subTest(private=private, option=option), self.assertRaises(run_delivery.Stop) as caught:
                        self.run_command(run_delivery.lead_ask, arguments)
                    self.assertNotIn(marker, str(caught.exception).casefold())
            for value in (marker, "928374", "1"):
                with self.subTest(value=value), self.assertRaises(run_delivery.Stop) as caught:
                    self.run_command(run_delivery.lead_answer, answered(value, text=marker))
                self.assertNotIn(value, str(caught.exception))
            save.assert_not_called()
        self.assertEqual(self.journal(), before)
        self.assertEqual(self.lead.ask(private_question()), len(before) + 1)

    def test_bad_private_parser_values_never_reach_diagnostics(self):
        marker = "confidential-malformed-value"
        for args in (["lead-answer", "2", "--message", marker], ["lead-answer", "--session", "--" + marker],
                     ["lead-answer", "2", "--session", marker], ["lead-ask", "--private", "--" + marker],
                     ["lead-ask", "--private", "--text", marker, "--recommend", marker, "--reason", marker,
                      "--option", "wait=Wait", marker]):
            output = io.StringIO()
            with self.subTest(args=args), contextlib.redirect_stderr(output), contextlib.redirect_stdout(output), \
                    self.assertRaises(SystemExit) as caught:
                run_delivery.main(args)
            self.assertEqual(caught.exception.code, 2)
            self.assertNotIn(marker, output.getvalue())
            self.assertIn("lead-", output.getvalue())
        output = io.StringIO()
        with contextlib.redirect_stderr(output), self.assertRaises(SystemExit):
            self.decisions.main(["--delivery", "APP", "--question", marker])
        self.assertNotIn(marker, output.getvalue())

    def test_a_restricted_question_in_a_different_terminal_never_offers_to_confirm(self):
        self.authority["route"] = {"sessionOnly": ["ambiguous-intent"]}
        number = self.lead.ask(private_question())
        args = SimpleNamespace(id=number, session=True, text=None, by=None, choice=None, message=None)
        output = io.StringIO()
        with mock.patch.object(self.decisions, "terminal_identity", return_value="different"), \
                contextlib.redirect_stdout(output), mock.patch("builtins.input", return_value="") as prompt, \
                self.assertRaisesRegex(run_delivery.Stop, "original terminal"):
            run_delivery.lead_answer(args)
        prompt.assert_not_called()
        self.assertNotIn("private-answer", output.getvalue())
        self.assertEqual(self.lead.read(number)["status"], "open")
        show = SimpleNamespace(id=number, show=True)
        for status in ("open", "recorded"):
            if status == "recorded":
                with mock.patch("builtins.input", side_effect=["wait", "yes"]):
                    self.run_command(run_delivery.lead_answer, args)
            shown = json.loads(self.run_command(run_delivery.lead_answer, show))
            self.assertEqual(shown["status"], status)
            self.assertIn("private-answer", json.dumps(shown))
            with mock.patch.object(self.decisions, "terminal_identity", return_value="different"):
                self.refused(run_delivery.lead_answer, show, "original terminal")

    def test_superseding_a_stale_acceptance_needs_a_fresh_explicit_session_confirmation(self):
        path = self.decisions.private_file(self.state, self.journal()[-1])
        with mock.patch.object(self.decisions.state, "_append_journal_locked", side_effect=OSError), \
                self.assertRaises(OSError):
            self.lead.answer(self.number, self.revision, "dashboard", "wait", authorize=contextlib.nullcontext)
        accepted = self.lead.read(self.number)["receipt"]
        with self.assertRaises(self.decisions.Refused):
            self.lead.answer(self.number, self.revision, "session", "replan", supersede=accepted["operation"])
        self.authority["head"] = "e" * 40
        restarted = self.decisions.Lead(self.state, lambda: self.authority.copy())
        fresh = restarted.read(self.number)["revision"]
        before = self.journal(), path.read_bytes()
        for rev, via, extra in [(self.revision, "session", {}), (fresh, "session", {}),
                                (fresh, "session", {"supersede": "wrong"}),
                                (fresh, "dashboard", {"supersede": accepted["operation"]})]:
            with self.assertRaises(self.decisions.Refused):
                restarted.answer(self.number, rev, via, "wait", authorize=contextlib.nullcontext, **extra)
        args = SimpleNamespace(id=self.number, session=True, message=None)
        with mock.patch("builtins.input", side_effect=["replan", "no"]):
            words = self.run_command(run_delivery.lead_answer, args)
        self.assertIn("Replace", words)
        self.assertIn("replan · Ask the lead to replan.", words)
        with mock.patch("builtins.input", side_effect=["replan", "yes"]), \
                mock.patch.object(self.decisions, "persist", side_effect=OSError), self.assertRaises(run_delivery.Stop):
            self.run_command(run_delivery.lead_answer, args)
        self.assertEqual((self.journal(), path.read_bytes()), before)
        self.assertEqual(len(self.needs()), 1)
        with mock.patch("builtins.input", side_effect=["replan", "yes"]), \
                mock.patch.object(self.decisions.state, "_append_journal_locked", side_effect=OSError), \
                self.assertRaises(run_delivery.Stop):
            self.run_command(run_delivery.lead_answer, args)
        pending = restarted.read(self.number)["receipt"]
        self.assertEqual((pending["status"], pending["supersedes"]), ("accepted", accepted["operation"]))
        self.assertEqual(self.journal(), before[0])
        with mock.patch("builtins.input", side_effect=["replan", "yes"]):
            self.run_command(run_delivery.lead_answer, args)
        receipt = restarted.read(self.number)["receipt"]
        self.assertEqual(receipt["operation"], pending["operation"])
        self.assertEqual((receipt["status"], receipt["revision"], receipt["choice"]), ("recorded", fresh, "replan"))
        self.assertNotEqual(receipt["operation"], accepted["operation"])
        self.assertEqual(receipt["supersedes"], accepted["operation"])
        self.assertEqual(restarted.answer(self.number, fresh, "session", "replan",
                                          supersede=accepted["operation"]), receipt)
        [superseded] = self.decisions.saved(path)["superseded"]
        self.assertEqual(superseded, dict(accepted, status="superseded"))
        self.assertEqual(self.needs(), [])
        self.assertEqual(len(self.journal()), len(before[0]) + 1)
        self.assertNotIn(accepted["operation"], json.dumps(self.journal()))
        with mock.patch.dict(self.authority, head="c" * 40), self.assertRaises(self.decisions.Refused):
            restarted.answer(self.number, self.revision, "dashboard", "wait", authorize=contextlib.nullcontext)
        self.assertEqual(restarted.read(self.number)["receipt"], receipt)

    def test_private_session_acceptance_cannot_be_relaxed_on_replacement_or_reopen(self):
        show = SimpleNamespace(id=self.number, show=True)
        session = SimpleNamespace(id=self.number, session=True, message=None)
        restricted = {"sessionOnly": ["ambiguous-intent"]}
        with mock.patch.dict(self.authority, route=restricted), \
                mock.patch.object(self.decisions.state, "_append_journal_locked", side_effect=OSError), \
                mock.patch("builtins.input", side_effect=["wait", "yes"]), self.assertRaises(run_delivery.Stop):
            self.run_command(run_delivery.lead_answer, session)
        for step, status in (("restore", "accepted"), ("replace", "recorded"), ("reopen", "recorded")):
            if step == "replace":
                with mock.patch("builtins.input", side_effect=["replan", "yes"]):
                    self.assertIn("Replace", self.run_command(run_delivery.lead_answer, session))
            if step == "reopen":
                closed = state_tool.append_journal(self.state, kind="delivery.closed", data={})
                state_tool.close_finished(self.state, entry=closed["id"])
                state_tool.append_journal(self.state, kind="lane.assigned", lane="lane-1", subject="APP-1",
                                          data={"title": "Resume"})
            shown = json.loads(self.run_command(run_delivery.lead_answer, show))
            self.assertEqual(shown["status"], status)
            with mock.patch.object(self.decisions, "terminal_identity", return_value="different-terminal"), \
                    mock.patch("builtins.input") as prompt:
                self.refused(run_delivery.lead_answer, show, "original terminal")
                self.refused(run_delivery.lead_answer, session, "original terminal")
                prompt.assert_not_called()
            self.assertTrue(shown["restricted"])
            self.assertTrue(shown["receipt"]["restricted"])
            self.assertNotIn("receipt", self.lead.read(self.number))
        stored = self.decisions.saved(self.decisions.private_file(self.state, self.journal()[self.number - 1]))
        self.assertTrue(stored["superseded"][0]["restricted"])
        self.assertEqual(sum(e["kind"] == "question.answered" for e in self.journal()), 1)

    def test_an_older_session_intent_without_restriction_evidence_stays_in_the_original_terminal(self):
        path = self.decisions.private_file(self.state, self.journal()[self.number - 1])
        with mock.patch.dict(self.authority, route={"sessionOnly": ["ambiguous-intent"]}):
            revision = self.lead.read(self.number, direct=True)["revision"]
            self.lead.answer(self.number, revision, "session", "wait")
        legacy = self.decisions.saved(path)
        legacy["restricted"] = False
        legacy["accepted"].pop("restricted", None)
        self.decisions.persist(path, legacy)
        before = path.read_bytes()
        self.assertNotIn("receipt", self.lead.read(self.number))
        with mock.patch.object(self.decisions, "terminal_identity", return_value="different-terminal"), \
                self.assertRaises(self.decisions.Refused):
            self.lead.read(self.number, direct=True)
        self.assertEqual(self.lead.read(self.number, direct=True)["receipt"]["choice"], "wait")
        self.assertEqual(path.read_bytes(), before, "inspecting an older intent must not rewrite it")

    def test_finished_close_can_reopen_but_old_controls_and_an_incomplete_close_stay_blocked(self):
        def reopen():
            state_tool.append_journal(self.state, kind="lane.assigned", lane="lane-2",
                                      subject="APP-3", data={"title": "Next task"})

        old = self.lead.answer(self.number, self.revision, "session", "wait")
        unheld = self.lead.ask(dict(private_question(), holding=False))
        revision = self.lead.read(unheld)["revision"]
        closed = state_tool.append_journal(self.state, kind="delivery.closed", data={})
        state_tool.close_finished(self.state, entry=closed["id"])
        with self.assertRaises(self.decisions.Refused):
            self.lead.ask(private_question())
        reopen()
        self.assertIsNone(run_delivery.latest_close(self.journal()))
        self.assertNotEqual(self.lead.read(unheld)["revision"], revision)
        with self.assertRaises(self.decisions.Refused):
            self.lead.answer(unheld, revision, "session", "wait")
        fresh = self.lead.ask(private_question())
        self.assertEqual(self.lead.answer(fresh, self.lead.read(fresh)["revision"], "session", "wait")["status"],
                         "recorded")
        self.assertEqual(self.lead.read(self.number)["receipt"], old)
        journal = self.state / state_tool.JOURNAL_FILE
        complete = journal.read_bytes()
        state_tool.append_journal(self.state, kind="delivery.closed", data={})
        journal.write_bytes(complete)  # The close started but its journal append did not land.
        with self.assertRaises(self.decisions.Refused):
            self.lead.ask(private_question())
        reopen()
        with self.assertRaises(self.decisions.Refused):
            self.lead.ask(private_question())

    def test_one_winner_when_paired_confirmation_and_direct_answer_reach_the_same_lock(self):
        from contextlib import nullcontext
        barrier = threading.Barrier(2)
        def attempt(via, choice):
            barrier.wait(timeout=10)
            try:
                return self.lead.answer(self.number, self.revision, via, choice,
                                        authorize=nullcontext if via == "dashboard" else None)
            except self.decisions.Refused:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(attempt, "session", "wait")
            second = pool.submit(attempt, "dashboard", "replan")
            [winner] = [reply for reply in (first.result(), second.result()) if reply]
        self.assertEqual(self.lead.read(self.number)["receipt"], winner)
        self.assertEqual(len([entry for entry in self.journal() if entry["kind"] == "question.answered"]), 1)
        before = self.journal()
        same = self.lead.answer(self.number, self.revision, winner["via"], winner["choice"],
                                authorize=nullcontext if winner["via"] == "dashboard" else None)
        self.assertEqual(same, winner)
        with self.assertRaises(self.decisions.Refused):
            self.lead.answer(self.number, self.revision, "session", "replan" if winner["choice"] == "wait" else "wait")
        self.assertEqual(self.journal(), before)

    def test_stale_grant_wrong_question_and_untrusted_terminal_do_not_claim_an_answer(self):
        other = self.lead.ask(private_question())
        before = self.journal()
        for key in ("head", "repository", "delivery", "policy", "lead", "directory"):
            with self.subTest(key=key), mock.patch.dict(self.authority, {key: "changed"}), \
                    self.assertRaises(self.decisions.Refused):
                self.lead.answer(self.number, self.revision, "session", "wait")
        for number, revision, via, choice in ((other, self.revision, "session", "wait"),
                                               (self.number, self.revision, "session", "invented"),
                                               (self.number, self.revision, "dashboard", "wait"),
                                               (self.number, self.revision, "relay", "wait")):
            with self.assertRaises(self.decisions.Refused):
                self.lead.answer(number, revision, via, choice)
        with mock.patch.object(self.decisions, "terminal_identity", return_value=None), self.assertRaises(self.decisions.Refused):
            self.lead.answer(self.number, self.revision, "session", "wait")
        self.assertEqual(self.journal(), before)
        self.lead.answer(self.number, self.revision, "session", "wait")
        self.assertEqual(self.lead.read(other)["status"], "open")


class AskingTests(QuestionRecord):
    def test_only_resolving_an_open_legacy_question_allows_private_opt_in(self):
        import decisions
        lead = private_lead(self, self.state)
        self.enterContext(mock.patch.object(decisions, "registered_lead", return_value=lead))
        number = self.ask(option=OPTIONS)
        request = asked(option=OPTIONS)
        request.private = True
        self.refused(run_delivery.lead_ask, request, "earlier public question")
        self.assertFalse((self.state.parent / ".operator-questions").exists())
        answer = dict(question=number, answer="Ship it.", by="ama", choice="ship", via="session")
        before = self.journal()
        with self.assertRaisesRegex(state_tool.StateError, "only a private question"):
            state_tool.append_journal(self.state, kind="question.answered", data=dict(answer, via="dashboard"))
        self.assertEqual(self.journal(), before)
        self.run_command(run_delivery.lead_answer, answered(number, choice="ship"))
        self.assertEqual(self.journal()[-1]["data"], answer)
        self.run_command(run_delivery.lead_ask, request)
        self.assertTrue(self.journal()[-1]["data"]["private"])
        self.refused(run_delivery.lead_ask, asked(), "private")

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
        # An answer given by message clears that message's item, and its question's.
        by_message = self.ask(text="Which scope?", reason="scope-change")
        answering = self.message(question=by_message, text="the smaller one")
        self.assertIn(f"journal entry {answering} (message.received)", [item["source"] for item in self.needs()])
        state_tool.append_journal(self.state, kind="question.answered", data={
            "question": by_message, "answer": "The smaller one.", "by": "ama", "via": "message", "message": answering})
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


class CommandLineTests(QuestionRecord):
    """Each command as its command line reaches it: the parser hands its handler the arguments these rows read."""

    def test_each_command_line_reaches_its_handler_with_its_arguments(self) -> None:
        reached = []
        quiet = {name: (lambda *a, **k: None) for name in ("receive_hosted_credentials", "quarantine_hosted_checkout",
                                                           "adopt_node", "supervisor_line", "hosted_line")}
        handlers = {name: (lambda args, name=name: reached.append((name, vars(args))))
                    for name in ("lead_ask", "lead_answer", "lead_reply")}
        # A configuration of the case's own, none: main() never resolves this repository's deliveries, nor asks each
        # one's tracker.
        def no_configuration(*args, **kwargs):
            raise run_delivery.Stop("this case has no configuration")
        with mock.patch.multiple(run_delivery, hubs_registered=lambda: False, Config=no_configuration, **quiet,
                                 **handlers), \
                mock.patch.object(run_delivery.signal, "signal", lambda *a: None):
            run_delivery.main(["lead-ask", "--text", "Ship?", "--recommend", "Ship.", "--reason", "release-approval",
                               "--option", "ship=Ship it", "--option", "hold=Hold it", "--not-holding", "--subject", "APP-1"])
            run_delivery.main(["lead-answer", "7", "--text", "Ship it.", "--choice", "ship", "--by", "ama", "--session"])
            run_delivery.main(["lead-reply", "--to", "8", "--text", "Noted."])
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                run_delivery.main(["lead-answer", "7", "--text", "Ship it.", "--by", "ama"])
        self.assertEqual([name for name, _ in reached], ["lead_ask", "lead_answer", "lead_reply"])
        ask, answer, reply = (given for _, given in reached)
        self.assertEqual({key: ask[key] for key in ("text", "recommend", "reason", "option", "not_holding", "subject")},
                         {"text": "Ship?", "recommend": "Ship.", "reason": "release-approval",
                          "option": ["ship=Ship it", "hold=Hold it"], "not_holding": True, "subject": "APP-1"})
        self.assertEqual({key: answer[key] for key in ("id", "text", "choice", "by", "session")},
                         {"id": "7", "text": "Ship it.", "choice": "ship", "by": "ama", "session": True})
        self.assertEqual({key: reply[key] for key in ("to", "text")}, {"to": "8", "text": "Noted."})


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

    def test_a_peers_question_its_answer_and_a_reply_are_ingested_naming_the_ingesting_seats_own_ids(self) -> None:
        """Ids are local to each journal: b writes an entry of its own first, so a's ids and b's differ, and the
        entries a's data names arrive named by b's ids, with nothing held."""
        self.open()
        second = self.join(self.b)
        # b writes an entry of its own while a writes, so the same id names different entries on each.
        state_tool.append_journal(self.b.directory, kind="decision.recorded", data={"text": "Take lane 2", "why": "Free."})
        self.b.push()
        question = state_tool.append_journal(self.a.directory, kind="question.asked", data={
            "text": "Ship?", "recommendation": "Ship.", "reason": "release-approval", "holding": True})
        message = state_tool.append_journal(self.a.directory, kind="message.received", data={
            "sender": "ama", "senderRef": "u-1", "messageRef": "m-1", "replyTo": "p-1", "text": "ship",
            "truncated": False, "question": question["id"]})
        state_tool.append_journal(self.a.directory, kind="question.answered", data={
            "question": question["id"], "answer": "Ship.", "by": "ama", "via": "message", "message": message["id"]})
        state_tool.append_journal(self.a.directory, kind="message.sent", data={"text": "Shipping.", "inReplyTo": message["id"]})
        self.a.push()
        self.b.take()
        peers = self.b.state()["meta"]["collab"].get("peers") or {}
        self.assertEqual({seat: (peer or {}).get("heldReason") for seat, peer in peers.items() if (peer or {}).get("heldReason")},
                         {}, "nothing is held")
        journal = self.b.journal()
        local = {entry["kind"]: entry for entry in journal if entry["kind"] in
                 ("question.asked", "message.received", "question.answered", "message.sent")}
        self.assertEqual(len(local), 4, [entry["kind"] for entry in journal])
        self.assertNotEqual(local["question.asked"]["id"], question["id"], "b's ids differ from a's")
        self.assertEqual(local["message.received"]["data"]["question"], local["question.asked"]["id"])
        self.assertEqual((local["question.answered"]["data"]["question"], local["question.answered"]["data"]["message"]),
                         (local["question.asked"]["id"], local["message.received"]["id"]))
        self.assertEqual(local["message.sent"]["data"]["inReplyTo"], local["message.received"]["id"])
        # And back: a reads b's own reply to a's question by a's ids.
        state_tool.append_journal(self.b.directory, kind="message.sent",
                                  data={"text": "Seen.", "inReplyTo": local["question.asked"]["id"]})
        self.b.push()
        self.a.take()
        [reply] = [entry for entry in self.a.journal() if entry["kind"] == "message.sent" and entry["origin"]["seat"] == second]
        self.assertEqual(reply["data"]["inReplyTo"], question["id"])


# Words that would let an agent post to or read a messaging channel itself: none stands in the shipped text.
LETS_AN_AGENT_MESSAGE = (
    "post to the channel", "post it to the channel", "post to discord", "post to slack", "post in the channel",
    "message the operator", "send the operator a message", "dm the operator", "ping the operator",
    "notify the operator on", "use the messaging connector", "use your messaging connector", "with your messaging tools",
    "read the channel", "check the channel", "watch the channel", "reply in the channel", "send a message to discord",
    "post to the messaging channel", "posts the question to the messaging channel", "reads the replies there",
    "read the messaging channel", "reply in the messaging channel",
)
# A sentence that names an agent, an act of messaging and a channel, unless it says no, never or not.
AGENT = r"\b(?:the lead|leads?|lanes?|agents?|you)\b"
ACT = r"\b(?:posts?|posting|sends?|sending|reads?|reading|pings?|notif(?:y|ies)|replies)\b"
CHANNEL = r"\b(?:messaging channel|discord|slack|channel)\b"
# A denial stands before the act it denies, in the same clause: "No agent posts", "never reads", "does not post".
DENIED = re.compile(r"\b(?:no|never|not|nothing)\b(?:\s+\w+){0,3}?\s+" + ACT, re.IGNORECASE)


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
