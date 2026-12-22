"""A lane waits on its lenses in the foreground: review-prepare's prompts tell each reviewer to write its final JSON to
its result path as its last step, the round brief names that write as the lens's one permitted write, and
`review-wait` returns once every result path holds JSON that parses, or exits 4 naming the lenses still out.

The cases drive the installed release's commands on the characterization fixture, as `tests.test_run_delivery` does.
One prepared round serves every case: each case writes the result files it needs and removes them after.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.test_round_brief_template_corpus import _tool
from tests.test_run_delivery import (CONTEXT_TODO, POSIX_ONLY, Fixture, bytecode_under, commit, installed_release,
                                     setup_delivery, write_results)

ROOT = Path(__file__).resolve().parents[1]
FLOW = "python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py"


def flat(text: str) -> str:
    return " ".join(text.split())


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class ReviewWaitTests(unittest.TestCase):
    """FX-2's lane with round 1 prepared, its two lenses' results not yet written."""

    @classmethod
    def setUpClass(cls) -> None:
        for name, value in vars(installed_release()).items():
            setattr(cls, name, value)
        fx = cls.fx = Fixture(cls.generation, cls.receipt)
        cls.addClassCleanup(fx.close)
        setup_delivery(fx)
        code, out = fx.flow("lead-init", cwd=fx.main)
        assert code == 0, out
        code, out = fx.flow("lead-brief", cwd=fx.main)
        assert code == 0, out
        wt = cls.wt = fx.lane("FX-2")
        cls.review = (wt / ".orchestration/review/FX-2").resolve()
        (wt / "src/one.txt").write_text("one\n")
        commit(wt, "FX-2: one")
        fx.flow("review-prepare", "FX-2", "--round", "1", cwd=wt)  # seeds the context, and refuses until it is filled
        context = cls.review / "context.md"
        context.write_text(context.read_text().replace(next(line for line in context.read_text().splitlines()
                                                            if line.startswith(CONTEXT_TODO)), "- evidence"))
        code, cls.prepared = fx.flow("review-prepare", "FX-2", "--round", "1", cwd=wt)
        assert code == 0, cls.prepared
        cls.lenses = fx.lenses(wt)
        cls.results = [cls.review / f"result-r1-{short}.json" for _, (short, _) in cls.lenses]

    def setUp(self) -> None:
        self.assertGreaterEqual(len(self.lenses), 2, "the fixture's story has the mandated pair at least")
        for path in self.results:
            self.addCleanup(path.unlink, missing_ok=True)

    def tearDown(self) -> None:
        self.assertEqual(bytecode_under(self.generation), [], "the case left bytecode in the installed generation")

    def wait(self, *argv: str, env: dict | None = None) -> tuple[int, str]:
        return self.fx.flow("review-wait", "FX-2", "--round", "1", *argv, cwd=self.wt, env=env)

    def test_it_returns_0_once_every_result_parses_and_exits_4_naming_the_lenses_still_out(self) -> None:
        (first, _), (second, _) = self.lenses[0], self.lenses[1]
        code, out = self.wait("--seconds", "0")
        self.assertEqual(code, 4, out)
        self.assertIn(f"FX-2 round 1: still out after 0s: {', '.join(lens for lens, _ in self.lenses)}.", out)
        self.assertIn(f"Wait again: {FLOW} review-wait FX-2 --round 1", out)
        write_results(self.review, 1, "FX-2", self.lenses, only=0)
        code, out = self.wait("--seconds", "0")
        self.assertEqual(code, 4, out)
        self.assertIn(second, out)
        self.assertNotIn(first, out)
        write_results(self.review, 1, "FX-2", self.lenses)
        code, out = self.wait("--seconds", "0")
        self.assertEqual(code, 0, out)
        self.assertIn(f"FX-2 round 1: every lens's result is in. Then: {FLOW} review-reduce FX-2 --round 1", out)

    def test_results_written_while_it_waits_end_the_wait(self) -> None:
        writer = threading.Timer(1, write_results, (self.review, 1, "FX-2", self.lenses))
        self.addCleanup(writer.cancel)
        started = time.monotonic()
        writer.start()
        code, out = self.wait("--seconds", "30")
        self.assertEqual(code, 0, out)
        self.assertIn("FX-2 round 1: every lens's result is in.", out)
        self.assertLess(time.monotonic() - started, 25, "it waited out its deadline instead of seeing the results")

    def test_a_result_holding_truncated_json_is_still_out(self) -> None:
        write_results(self.review, 1, "FX-2", self.lenses)
        whole = self.results[1].read_text()
        self.results[1].write_text(whole[: len(whole) // 2])
        (first, _), (second, _) = self.lenses[0], self.lenses[1]
        code, out = self.wait("--seconds", "1")
        self.assertEqual(code, 4, out)
        self.assertIn(f"still out after 1s: {second}.", out)
        self.assertNotIn(first, out)

    def test_with_no_seconds_its_deadline_is_540_seconds_on_the_injected_clock(self) -> None:
        clock = self.fx.tmp / "clock.json"
        clock.write_text(json.dumps({"now": 1000.0, "poll": 60}))
        code, out = self.wait(env={**self.fx.env, "RUN_DELIVERY_CLOCK": str(clock)})
        self.assertEqual(code, 4, out)
        self.assertIn("still out after 540s", out)
        ticks = json.loads(clock.read_text())
        self.assertEqual((ticks["now"], sum(ticks["sleeps"]), len(ticks["sleeps"])), (1540.0, 540.0, 9))

    def test_a_round_not_prepared_or_negative_seconds_are_refused(self) -> None:
        code, out = self.fx.flow("review-wait", "FX-2", "--round", "2", cwd=self.wt)
        self.assertEqual(code, 2, out)
        self.assertIn(f"round 2 isn't prepared: {FLOW} review-prepare FX-2 --round 2 prepares it", out)
        code, out = self.wait("--seconds", "-1")
        self.assertEqual(code, 2, out)
        self.assertIn("--seconds is -1: give zero or more", out)

    def test_the_rendered_round_brief_names_the_result_path_as_the_lenss_one_permitted_write(self) -> None:
        for (lens, (short, _)), result in zip(self.lenses, self.results):
            with self.subTest(lens=lens):
                brief = flat((self.review / f"brief-r1-{short}.md").read_text())
                self.assertIn(f"Its one permitted write, when its prompt asks for it, is its final JSON to `{result}` "
                              "as its last step, before it replies with the same JSON: an exception to the read-only "
                              "rule and to touching no checkout but its own.", brief)
                self.assertNotIn("{{", brief)

    # -- review-save ------------------------------------------------------------------------------------------------

    def message(self, index: int, **over) -> str:
        """The lens's result as JSON text, as a reviewer returns it, with `over` changing fields."""
        meta = json.loads((self.review / "round-1.meta.json").read_text())
        lens = self.lenses[index][0]
        return json.dumps({"schemaVersion": "review-lens-result/1", "lensId": lens, "subjectRef": "FX-2",
                           "candidateRef": meta["candidate"], "round": 1, "outcome": "aligned", "findings": [],
                           "evidence": [f"tree {meta['tree']}"], **over}, indent=2)

    def save(self, index: int, text: str, *argv: str, from_file: bool = False) -> tuple[int, str]:
        """review-save for lens `index`, the message on stdin, or from a file with `from_file`."""
        lens = self.lenses[index][0]
        command = [sys.executable, "-B", str(self.fx.tool), "review-save", "FX-2", "--round", "1", "--lens", lens, *argv]
        if from_file:
            path = self.fx.tmp / "message.md"
            path.write_text(text)
            self.addCleanup(path.unlink, missing_ok=True)
            command += ["--from", str(path)]
        done = subprocess.run(command, input=None if from_file else text, cwd=self.wt, env=self.fx.env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300)
        return done.returncode, done.stdout

    def test_review_save_writes_the_message_without_its_fence_and_review_reduce_reduces_it(self) -> None:
        bare, fenced = self.message(0), self.message(1)
        code, out = self.save(1, f"```json\n{fenced}\n```\n", from_file=True)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.results[1].read_bytes(), fenced.encode())
        code, out = self.save(0, bare)
        self.assertEqual(code, 0, out)
        self.assertIn(f"saved {self.results[0]}", out)
        self.assertEqual(self.results[0].read_bytes(), bare.encode())
        code, out = self.wait("--seconds", "0")
        self.assertEqual(code, 0, out)
        saved = self.results[1].read_bytes()
        self.results[1].unlink()
        code, out = self.fx.flow("review-reduce", "FX-2", "--round", "1", cwd=self.wt)
        self.assertEqual(code, 2, out)
        self.assertIn(f"{self.lenses[1][0]}: missing {self.results[1]}; save its reviewer's final message with {FLOW} "
                      f"review-save FX-2 --round 1 --lens {self.lenses[1][0]}", out)
        self.results[1].write_bytes(saved)
        reduced = self.review / "round-1.json"
        self.addCleanup(reduced.unlink, missing_ok=True)
        code, out = self.fx.flow("review-reduce", "FX-2", "--round", "1", cwd=self.wt)
        self.assertEqual(code, 0, out)
        self.assertIn("FX-2 round 1: aligned", out)

    def test_review_save_refuses_what_doesnt_match_its_brief_and_writes_nothing(self) -> None:
        meta = self.review / "round-1.meta.json"
        before = meta.read_bytes()
        good = self.message(0)
        for name, text, said in (
                ("text before the fence", f"Here it is:\n```json\n{good}\n```", "isn't one JSON object"),
                ("two fences", f"```json\n{good}\n```\n```json\n{good}\n```", "isn't one JSON object"),
                ("JSON that doesn't parse", good[:-5], "isn't one JSON object"),
                ("the wrong round", self.message(0, round=2), "round is 2, expected 1"),
                ("the wrong candidate", self.message(0, candidateRef="d" * 40), f"candidateRef is '{'d' * 40}'")):
            with self.subTest(name):
                code, out = self.save(0, text)
                self.assertEqual(code, 2, out)
                self.assertIn(said, out)
                self.assertIn("nothing was written", out)
                self.assertFalse(self.results[0].exists())
        self.assertEqual(meta.read_bytes(), before, "a refused save is no attempt")
        for name, argv, said in (("a round not prepared", ["--round", "2"], "round 2 isn't prepared"),
                                 ("a lens outside the round", ["--lens", "lens.elsewhere"],
                                  "lens.elsewhere isn't one of round 1's lenses")):
            with self.subTest(name):
                command = [sys.executable, "-B", str(self.fx.tool), "review-save", "FX-2", "--round", "1", "--lens",
                           self.lenses[0][0], *argv]
                done = subprocess.run(command, input=good, cwd=self.wt, env=self.fx.env, text=True,
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300)
                self.assertEqual(done.returncode, 2, done.stdout)
                self.assertIn(said, done.stdout)
                self.assertFalse(self.results[0].exists())

    def test_review_save_keeps_a_saved_result_and_never_leaves_part_of_one(self) -> None:
        good = self.message(0)
        code, out = self.save(0, good)
        self.assertEqual(code, 0, out)
        code, out = self.save(0, f"```\n{good}\n```")
        self.assertEqual(code, 0, out)
        self.assertIn("already holds this result; nothing changed", out)
        code, out = self.save(0, self.message(0, outcome="changes-requested",
                                                 findings=[{"id": f"{self.lenses[0][1][0]}-r1-1", "severity": "P1",
                                                            "summary": "s"}]))
        self.assertEqual(code, 2, out)
        self.assertIn("already holds another result", out)
        # The same result in other bytes is other bytes: the reduce reads the file as it is.
        code, out = self.save(0, json.dumps(json.loads(good)))
        self.assertEqual(code, 2, out)
        self.assertIn("already holds another result", out)
        self.assertEqual(self.results[0].read_bytes(), good.encode())
        # Stopped between the temporary file's write and the rename: the path holds nothing, and no part of it is left.
        tool = _tool()
        target = self.results[1]
        with mock.patch.object(tool.os, "replace", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                tool.save_result(self.message(1).encode(), target, lambda result: [])
        self.assertFalse(target.exists())
        self.assertEqual([p.name for p in target.parent.glob(f".{target.name}.*")], [])
        code, out = self.wait("--seconds", "0")
        self.assertEqual(code, 4, out)
        self.assertIn(f"still out after 0s: {self.lenses[1][0]}", out)

    def test_review_prepare_names_review_wait_and_its_prompts_tell_the_reviewer_to_write_its_result(self) -> None:
        out = flat(self.prepared)
        self.assertIn("Each reviewer writes its final JSON to its result path as its last step. Wait for them in the "
                      f"foreground, inside your turn: {FLOW} review-wait FX-2 --round 1 returns once every result is in",
                      out)
        self.assertIn(f"A reviewer that returned without writing its result: pass its final message to {FLOW} "
                      "review-save FX-2 --round 1 --lens <lens>, on stdin or with --from FILE, which checks it and "
                      "saves it. Never edit a result.", out)
        self.assertNotIn("exactly as returned", out)
        for (lens, (short, _)), result in zip(self.lenses, self.results):
            with self.subTest(lens=lens):
                self.assertIn(f"- {lens} prompt: Read {self.review / f'brief-r1-{short}.md'} and follow it exactly. "
                              f"As your last step, write your final JSON to {result}, then reply with only that same "
                              f"JSON. result path: {result}", out)
        self.assertIn(f"Then: {FLOW} review-reduce FX-2 --round 1, once {FLOW} review-wait FX-2 --round 1 returns 0", out)

    def test_the_lane_briefs_your_turn_names_review_wait(self) -> None:
        for source, text in (("template", (ROOT / "skills/run-delivery/templates/lane-brief.md").read_text()),
                             ("rendered", (self.fx.main / "docs/lane-brief.md").read_text())):
            with self.subTest(source=source):
                turn = flat(re.search(r"^## Your turn\n(.*?)^## ", text, re.MULTILINE | re.DOTALL).group(1))
                flow = "{{flow}}" if source == "template" else f"{FLOW} --delivery FX-1"
                self.assertIn("Never end it just to wait for a reviewer, the gates, an in-app check or the pipeline: "
                              "wait inside the turn.", turn)
                self.assertIn(f"resume your reviewers and wait for their results with `{flow} review-wait <key> "
                              "--round <n>`", turn)
                review = flat(re.search(r"^## Review\n(.*?)^## ", text, re.MULTILINE | re.DOTALL).group(1))
                self.assertIn(f"Wait for them in the foreground with `{flow} review-wait <key> --round <n>`", review)
                self.assertIn(f"When a reviewer returned without writing its result, pass its final message to "
                              f"`{flow} review-save <key> --round <n> --lens <lens>`, on stdin or with `--from FILE`: it "
                              "checks the message against the brief and saves it to that path. Never edit a result.",
                              review)
                self.assertNotIn("exactly as returned", review)


class ReviewWaitDocumentationTests(unittest.TestCase):
    """The command table's row for review-wait."""

    def test_skill_md_documents_review_wait(self) -> None:
        skill = flat((ROOT / "skills/run-delivery/SKILL.md").read_text(encoding="utf-8"))
        self.assertIn("| Lane | `review-wait <key> --round N [--seconds S]` | Waits in the foreground, inside the lane's "
                      "turn, until every lens's result path in the round's meta holds JSON that parses, then exits 0. "
                      "When `S` runs out (default 540, inside a host's ten-minute command limit) it exits 4 naming the "
                      "lenses still out, and the lane runs it again.", skill)
        self.assertIn("`review-prepare`'s prompts tell each reviewer to write its final JSON to its result path as its "
                      "last step; a reviewer that returned without writing it has its final message saved with "
                      "`review-save`. |", skill)
        self.assertIn("| Lane | `review-save <key> --round N --lens ID [--from FILE]` | Saves a lens's final message, "
                      "from `--from FILE` or stdin, to the prepared round's result path", skill)
        # Nothing tells anyone to copy a message to a result path by hand.
        for path in sorted((ROOT / "skills").rglob("*")):
            if path.is_file() and path.suffix in (".md", ".py"):
                with self.subTest(path=str(path.relative_to(ROOT))):
                    text = flat(path.read_text(encoding="utf-8"))
                    for absent in ("exactly as returned", "final JSON there", "saving over their results",
                                   "result where it says"):
                        self.assertNotIn(absent, text)


if __name__ == "__main__":
    unittest.main()
