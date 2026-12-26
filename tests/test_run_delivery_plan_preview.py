"""run-delivery's plan preview: `plan-view --plan` builds a plan under review into a record of its own.

The preview reads the plan as committed at HEAD and its plan-review store, needs no delivery file, binding, record,
tracker or forge, and keeps its record per `reviewSlug` at `<main>/<work>/plan-preview/<slug>/`, a folder made once and
never replaced, so whatever follows it keeps following it.
"""

from __future__ import annotations

import contextlib
import datetime
import fcntl
import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import threading
import time
import tempfile
import types
import unittest
import unittest.mock
import shutil
from pathlib import Path

import re
import signal
import socket
import urllib.request

from tests import test_delivery_views_hosted as publisher_fixtures
from tests.test_orchestration_render import INVENTORY, RUNS_PAGE, python_argv
from tests.test_run_delivery import POSIX_ONLY, Fixture, commit, installed_release, sh
from tests.test_run_delivery_plan_review import OC, finding, results, slug_store
from tests.quiet_git import quieten

hosted = publisher_fixtures.hosted
TOKEN = publisher_fixtures.TOKEN

PREFIX = "Plan preview (agent review only): "
PREVIEW_SECONDS = 120  # the handed finish's bound
HOSTED = {"spec": "delivery-views-config/1", "hosted": {"origin": "https://deliveries.example.com",
                                                        "repositoryId": "repo_A", "tokenEnv": "FIXTURE_PUBLISH_TOKEN"}}
UNPUBLISHED = "plan preview (hosted): not published: FIXTURE_PUBLISH_TOKEN is unset"

PLAN = """---
title: Saved addresses
type: feat
reviewSlug: {slug}
---

# Saved addresses - Plan

## Goal

Shoppers keep their addresses
between visits.

A second paragraph is not the outcome.

## Scope

In scope:

1. Saving addresses.

Out of scope:

- Importing addresses.
- Sharing addresses
  between accounts.

The scope ends here.

## Decisions recorded here

- **Per account.** Addresses are kept per account.
  - never per device;
- Exports are CSV only.

## Finish line

All of these hold:

1. Every saved address survives a sign-out.
2. The export opens in a spreadsheet.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | SHOP-91, SHOP-92 | `src/a.py` |
| 2 | 2 | SHOP-93 | `src/b.py` |

## Stories

### SHOP-91. Saved addresses

Lane 1, tier 1, not blocked. Test-first. Files: `src/a.py`.

- Save an address.
- Scenarios:
  - an address saved
    on one device shows on another;
  - a deleted address is gone.
- Done when the sign-out row passes.

### SHOP-92. Address book export

Lane 2, tier 2, after SHOP-91. Files: `src/b.py`.

Scenarios:

- an export holds every address;
- an empty book exports a header.

Done when:

- the export opens.

### SHOP-93. A story with no criteria

It opens with no lane sentence.

## Approval handoffs

1. The operator approves the plan.
2. Product signs off the copy.
"""

OTHER = """---
reviewSlug: {slug}
---

# A plan outside the delivery layout

## Goal

Make the thing.

## Finish line

- The thing is made.

## Out of scope

- Making it twice.
"""

PROGRAM = """---
reviewSlug: {slug}
---

# A hub of epics

## Goal

Every epic in one place.

## Epics

| # | Epic | Scope | Depends on | Cut from |
| --- | --- | --- | --- | --- |
| 1 | [PH-1](PH-1-live.md): Live | <ul><li>one</li><li>two</li></ul> | none | |
| 2 | [PH-2](PH-2-archived.md): Archived | b | 1 | `integration-PH-1` |
| 3 | [PH-3](PH-3-previewed.md): Previewed | c | 2 | integration-PH-2 |
| 4 | [PH-4](PH-4-ready.md): Ready | d | 1 | |
| 5 | Not yet named | e | 4 | |
| 6 | [PH-6](../elsewhere/PH-6.md): Elsewhere | f | none | |
| 7 | [PH-7](PH-7-apart.md): Kept apart | g | 1 | |
| 8 | [PH-8](PH-8-own.md): Its own directory | h | 1 | |
| 9 | [PH-10](PH-10-copied.md): Copied under another name | i | 1 | |

## Finish line

- Every epic is delivered.
"""

MEMBER = """---
reviewSlug: {slug}
---

# {title}
"""


def folder(fx: Fixture, slug: str) -> Path:
    return fx.main.resolve() / ".orchestration/plan-preview" / slug


def files_of(path: Path) -> dict[str, tuple[int, int, int]]:
    """Each file under `path`, by its relative path: its inode, size and modification time."""
    found = {}
    for item in sorted(path.rglob("*")):
        if item.is_file() and not item.is_symlink():
            info = item.stat()
            found[str(item.relative_to(path))] = (info.st_ino, info.st_size, info.st_mtime_ns)
    return found


def journal(fx: Fixture, slug: str) -> list[dict]:
    path = folder(fx, slug) / "journal.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def committer_time(fx: Fixture, commit_id: str) -> str:
    stamp = int(sh("git", "log", "-1", "--format=%ct", commit_id, cwd=fx.main).stdout)
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stamp))


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class PlanPreviewTests(unittest.TestCase):
    """One fixture repository for the class; each case previews its own plan, under its own slug."""

    @classmethod
    def setUpClass(cls) -> None:
        for name, value in vars(installed_release()).items():
            setattr(cls, name, value)
        cls.fx = Fixture(cls.generation, cls.receipt)
        cls.addClassCleanup(cls.fx.close)
        # Hosted publishing configured with no token: the preview is built and says it wasn't published, and nothing
        # starts. With neither a live view nor hosted publishing, plan-view builds nothing at all.
        (cls.fx.main / ".agents/delivery-views.json").write_text(json.dumps(HOSTED))
        commit(cls.fx.main, "hosted publishing, with no token here")
        scripts = str(cls.fx.release / "skills/delivery-views/scripts")
        sys.path.insert(0, scripts)
        cls.addClassCleanup(sys.path.remove, scripts)
        import views_common
        cls.views = views_common

    def write(self, path: str, text: str, message: str | None = None) -> str:
        """The plan at `path`, committed unless `message` is None; returns HEAD."""
        target = self.fx.main / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        if message is not None:
            commit(self.fx.main, message)
        return sh("git", "rev-parse", "HEAD", cwd=self.fx.main).stdout.strip()

    def view(self, path: str, code: int = 0) -> str:
        done, out = self.fx.flow("plan-view", "--plan", path, cwd=self.fx.main)
        self.assertEqual(done, code, out)
        if code == 0:
            self.assertEqual(out, UNPUBLISHED + "\n")
        return out

    def start(self, path: str) -> subprocess.Popen:
        return subprocess.Popen([sys.executable, "-B", str(self.fx.tool), "plan-view", "--plan", path], cwd=self.fx.main,
                                env=self.fx.env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def built(self, slug: str) -> tuple[dict, dict, dict]:
        """The preview's plan.json, state.json and preview.json."""
        here = folder(self.fx, slug)
        return tuple(json.loads((here / name).read_text()) for name in ("plan.json", "state.json", "preview.json"))

    def test_four_unnamed_outcomes_keep_their_distinguishing_words_and_complete_text(self) -> None:
        prefix = "The customer sees " + "the detailed statement for " * 6
        outcomes = [prefix + word + "." for word in ("deposits", "refunds", "credits", "transfers")]
        text = PLAN.format(slug="statements").replace(
            "1. Every saved address survives a sign-out.\n2. The export opens in a spreadsheet.",
            "\n".join(f"- {outcome}" for outcome in outcomes))
        self.write("docs/plans/statements.md", text, "statements: the plan")
        self.view("docs/plans/statements.md")
        preview, state, _ = self.built("statements")
        self.assertEqual([line["text"] for line in state["finish"]], outcomes)
        self.assertEqual([line["text"] for line in preview["finish"]], outcomes)
        self.assertEqual(len({line["label"] for line in preview["finish"]}), 4)
        for index, line in enumerate(preview["finish"], 1):
            self.assertEqual(line["id"], f"finish-{index}")
            self.assertLessEqual(len(line["label"]), 80)
            self.assertIn(line["text"].split()[-1].rstrip("."), line["label"])

    def test_a_delivery_layout_plan_shows_its_stories_criteria_and_sections(self) -> None:
        head = self.write("docs/plans/addresses.md", PLAN.format(slug="addresses"), "addresses: the plan")
        self.view("docs/plans/addresses.md")
        plan, state, facts = self.built("addresses")
        self.views.validate_plan(plan)
        self.assertEqual(plan["outcome"], {"summary": PREFIX + "Saved addresses",
                                           "text": "Shoppers keep their addresses between visits."})
        self.assertEqual(state["meta"]["headline"], plan["outcome"]["summary"])
        self.assertEqual(plan["units"], [
            {"subject": "SHOP-91", "title": "Saved addresses", "proofs": ["review", "handed", "merged"], "criteria": [
                {"id": "shop-91-1", "text": "an address saved on one device shows on another;"},
                {"id": "shop-91-2", "text": "a deleted address is gone."},
                {"id": "shop-91-3", "text": "Done when the sign-out row passes."}]},
            {"subject": "SHOP-92", "title": "Address book export", "proofs": ["review", "handed", "merged"], "criteria": [
                {"id": "shop-92-1", "text": "an export holds every address;"},
                {"id": "shop-92-2", "text": "an empty book exports a header."},
                {"id": "shop-92-3", "text": "the export opens."}]},
            {"subject": "SHOP-93", "title": "A story with no criteria", "proofs": ["review", "handed", "merged"],
             "criteria": []}])
        self.assertEqual(state["planned"], [
            {"subject": "SHOP-91", "title": "Saved addresses", "lane": "lane-1", "stage": "planned", "files": ["src/a.py"]},
            {"subject": "SHOP-92", "title": "Address book export", "lane": "lane-2", "stage": "planned",
             "after": ["SHOP-91"], "files": ["src/b.py"]},
            {"subject": "SHOP-93", "title": "A story with no criteria", "lane": "lane-2", "stage": "planned"}])
        at = committer_time(self.fx, head)
        self.assertEqual(plan["approved"], {"at": at, "snapshot": {"units": plan["units"], "finish": plan["finish"]}})
        self.assertEqual(plan["finish"], [
            {"id": "finish-1", "label": "Every saved address survives a sign-out", "text": "Every saved address survives a sign-out.", "at": at,
             "covers": {"criteria": [], "proofs": []}},
            {"id": "finish-2", "label": "The export opens in a spreadsheet", "text": "The export opens in a spreadsheet.", "at": at,
             "covers": {"criteria": [], "proofs": []}}])
        # Seeded, so the line map finds the plan and the record agreeing on finish lines.
        self.assertEqual(state["finish"], [{"id": "finish-1", "text": "Every saved address survives a sign-out.",
                                            "met": False},
                                           {"id": "finish-2", "text": "The export opens in a spreadsheet.", "met": False}])
        self.assertEqual(plan["approvals"], [{"text": "The operator approves the plan.", "state": "waiting"},
                                             {"text": "Product signs off the copy.", "state": "waiting"}])
        self.assertEqual(plan["outOfScope"], ["Importing addresses.", "Sharing addresses between accounts."])
        self.assertEqual(plan["preview"], {
            "plan": "docs/plans/addresses.md", "commit": head, "approval": "agents-only", "layout": "delivery",
            "decisions": [{"head": "Per account.", "body": ["Addresses are kept per account.", {"items": ["never per device;"]}]},
                          {"head": "Exports are CSV only."}]})
        self.assertEqual((plan["requiredLenses"], plan["changes"], plan["evidence"]), ([], [], {}))
        self.assertEqual([kind["id"] for kind in plan["proofKinds"]], ["review", "handed", "merged"])
        self.assertNotIn("planReview", plan)
        self.assertEqual(facts, {"slug": "addresses", "plan": "docs/plans/addresses.md", "title": "Saved addresses",
                                 "commit": head})
        self.assertFalse((here := folder(self.fx, "addresses") / "live.json").exists(), here)

    def test_a_plan_outside_the_delivery_layout_still_previews(self) -> None:
        self.write("docs/plans/other.md", OTHER.format(slug="other"), "other: the plan")
        self.view("docs/plans/other.md")
        plan, state, _ = self.built("other")
        self.views.validate_plan(plan)
        self.assertEqual((plan["preview"]["layout"], plan["units"], state.get("planned", [])), ("other", [], []))
        self.assertEqual(plan["outcome"], {"summary": PREFIX + "A plan outside the delivery layout",
                                           "text": "Make the thing."})
        self.assertEqual(plan["outOfScope"], ["Making it twice."])
        self.assertEqual([line["text"] for line in plan["finish"]], ["The thing is made."])
        self.assertEqual(plan["preview"]["decisions"], [])
        self.assertNotIn("approvals", plan)

    def test_a_program_plan_previews_as_any_plan_does_and_builds_no_program(self) -> None:
        self.write("docs/plans/hub/plan.md", PROGRAM.format(slug="hub-program"), "hub: the program plan")
        # With no publishing credential the preview rebuilds the program's hub here alone, in the background, as any
        # workflow that kicks the hub does; it is waited out so nothing it writes reaches another test.
        done, out = self.fx.flow("plan-view", "--plan", "docs/plans/hub/plan.md", cwd=self.fx.main)
        self.assertEqual(done, 0, out)
        said = "program hub: rebuilding docs/plans/hub/plan.md's hub here; its output goes to "
        first, second = out.splitlines()
        self.assertEqual((first, second[:len(said)]), (UNPUBLISHED, said))
        log = Path(second[len(said):])
        roots, deadline = {str(self.fx.tmp), str(self.fx.tmp.resolve())}, time.monotonic() + 120
        while any("program-view" in line and any(root in line for root in roots)
                  for line in sh("ps", "-Ao", "command").stdout.splitlines()):
            self.assertLess(time.monotonic(), deadline, "the hub's rebuild ends")
            time.sleep(0.2)
        self.assertTrue((log.parent / "program.json").exists(), log.read_text())
        plan, state, facts = self.built("hub-program")
        self.views.validate_plan(plan)
        # Today's output: no Stories section, so the other layout, with no units drawn from the Epics table.
        self.assertEqual((plan["preview"]["layout"], plan["units"], state.get("planned", [])), ("other", [], []))
        self.assertEqual(plan["outcome"], {"summary": PREFIX + "A hub of epics",
                                           "text": "Every epic in one place."})
        self.assertEqual(facts["plan"], "docs/plans/hub/plan.md")

    def test_a_long_title_and_lists_past_the_caps_are_cut_and_said(self) -> None:
        title = "T" * 700
        goal = "G" * 2100
        lines = "".join(f"- Finish line {n} holds.\n" for n in range(1, 32))
        decisions = "".join(f"- Decision {n}.\n" for n in range(1, 103))
        scenarios = "".join(f"  - scenario {n};\n" for n in range(1, 1002))
        stories = "".join(f"### CAP-{n}. Story {n}\n\nLane 1, tier 1, not blocked.\n\n"
                          + (f"- Scenarios:\n{scenarios}\n" if n == 1 else "") for n in range(1, 202))
        text = (f"---\nreviewSlug: capped\ntitle: {title}\n---\n\n# Capped\n\n## Goal\n\n{goal}\n\n"
                f"## Decisions\n\n{decisions}\n## Finish line\n\n{lines}\n## Stories\n\n{stories}")
        self.write("docs/plans/capped.md", text, "capped: the plan")
        self.view("docs/plans/capped.md")
        plan, state, _ = self.built("capped")
        self.views.validate_plan(plan)
        summary = plan["outcome"]["summary"]
        self.assertTrue(summary.startswith(PREFIX), summary)
        self.assertLessEqual(len(summary), 600)
        self.assertEqual(summary, PREFIX + "T" * (600 - len(PREFIX) - 1) + "\u2026")
        self.assertEqual(state["meta"]["headline"], summary)
        self.assertEqual(len(plan["finish"]), 30)
        self.assertEqual(plan["finish"][-1]["text"], "Finish line 30 holds.")
        self.assertEqual(len(state["finish"]), 30)
        self.assertEqual(len(plan["preview"]["decisions"]), 100)
        self.assertEqual(([unit["subject"] for unit in plan["units"]], [row["subject"] for row in state["planned"]]),
                         ([f"CAP-{n}" for n in range(1, 201)],) * 2)
        self.assertEqual(sum(len(unit["criteria"]) for unit in plan["units"]), 1000)
        said = (" This preview leaves out what is over the plan's caps: 1 story, 1 finish line, 2 decisions, "
                "1 criterion.")
        self.assertEqual(plan["outcome"]["text"], "G" * (2000 - len(said) - 1) + "\u2026" + said)

    def test_a_preview_the_contract_refuses_is_not_written(self) -> None:
        # 1001 long criteria: the cap keeps 1000, and the units with their snapshot copy pass the 1 MiB a plan holds.
        scenarios = "".join(f"  - {'S' * 590} {n};\n" for n in range(1, 1002))
        text = (f"---\nreviewSlug: oversized\n---\n\n# Oversized\n\n## Stories\n\n### BIG-1. Big\n\n"
                f"- Scenarios:\n{scenarios}")
        self.write("docs/plans/oversized.md", text, "oversized: the plan")
        out = self.view("docs/plans/oversized.md", code=2)
        self.assertRegex(out, r"the preview of docs/plans/oversized.md holds [0-9]+ bytes, over the 1 MiB a plan may "
                              r"hold")
        here = folder(self.fx, "oversized")
        self.assertEqual(sorted(path.name for path in here.iterdir()), ["preview.lock"])

    def test_it_reads_the_plan_at_head_and_refuses_one_head_does_not_hold(self) -> None:
        self.write("docs/plans/head.md", PLAN.format(slug="head"))
        out = self.view("docs/plans/head.md", code=2)
        self.assertIn("docs/plans/head.md isn't committed at HEAD", out)
        self.assertFalse(folder(self.fx, "head").exists())
        head = self.write("docs/plans/head.md", PLAN.format(slug="head"), "head: the plan")
        (self.fx.main / "docs/plans/head.md").write_text(
            PLAN.format(slug="head").replace("title: Saved addresses", "title: Not committed"))
        self.view("docs/plans/head.md")
        plan, _, facts = self.built("head")
        self.assertEqual(plan["outcome"]["summary"], PREFIX + "Saved addresses")
        self.assertEqual((plan["preview"]["commit"], facts["commit"]), (head, head))
        sh("git", "checkout", "-q", "--", "docs/plans/head.md", cwd=self.fx.main)
        # A later commit that leaves the plan alone changes nothing: the preview names the plan's own commit.
        here, before = folder(self.fx, "head"), files_of(folder(self.fx, "head"))
        self.write("src/unrelated.txt", "unrelated\n", "an unrelated commit")
        self.assertNotEqual(sh("git", "rev-parse", "HEAD", cwd=self.fx.main).stdout.strip(), head)
        self.view("docs/plans/head.md")
        self.assertEqual(files_of(here), before)
        self.assertEqual(self.built("head")[0]["preview"]["commit"], head)

    def test_a_plan_with_no_review_slug_gets_plan_reviews_advice(self) -> None:
        self.write("docs/plans/No Slug.md", "# No slug\n\n## Goal\n\nNone.\n", "no slug: the plan")
        out = self.view("docs/plans/No Slug.md", code=2)
        self.assertIn("docs/plans/No Slug.md has no review slug, which keeps its review when the plan is renamed. Add "
                      "this front matter at its top and commit it before round 1:\n---\nreviewSlug: no-slug\n---", out)
        self.assertFalse(folder(self.fx, "no-slug").exists())

    def test_the_review_store_s_rounds_are_the_plan_review(self) -> None:
        path, slug = "docs/plans/reviewed.md", "reviewed"
        self.write(path, PLAN.format(slug=slug), "reviewed: the plan")
        store = slug_store(self.fx, slug)
        flow = lambda *argv: self.fx.flow("plan-review", *argv, "--plan", path, cwd=self.fx.main)
        self.assertEqual(flow("prepare", "--lenses", OC)[0], 0)
        results(self.fx, 1, {OC: {"findings": [finding(OC, 1, 1)]}}, store, f"{slug}.plan")
        self.assertEqual(flow("reduce")[0], 0)
        self.write(path, PLAN.format(slug=slug) + "\nRound 1 is answered.\n", "reviewed: round 1 answered")
        self.assertEqual(flow("prepare")[0], 0)
        results(self.fx, 2, {OC: {"resolved": [{"id": "outcome-correctness-r1-1", "state": "fixed",
                                                "resolution": "Answered."}]}}, store, f"{slug}.plan")
        self.assertEqual(flow("reduce")[0], 0)
        self.view(path)
        plan, _, _ = self.built(slug)
        probe = ("import json, sys, types\nsys.path.insert(0, sys.argv[1])\nimport run_delivery as flow\n"
                 "flow.CFG = flow.plan_review_config(types.SimpleNamespace(plan=sys.argv[2], action='reduce', "
                 "lenses=None))\nprint(json.dumps(flow.plan_review_of(flow.CFG)))\n")
        expected = json.loads(sh(sys.executable, "-B", "-c", probe, self.fx.tool.parent, path, cwd=self.fx.main,
                                 env=self.fx.env).stdout)
        self.assertEqual([entry["round"] for entry in expected["rounds"]], [1, 2])
        self.assertEqual(plan["planReview"], expected)
        self.views.validate_plan(plan)
        # Adopted by a delivery: the rounds are read where the store went, and the preview says it was handed.
        moved = self.fx.tmp / "adopted-store"
        store.rename(moved)
        store.mkdir()
        (store / "adopted.json").write_text(json.dumps({"delivery": "FX-9", "store": str(moved), "at": "now"}))
        here = folder(self.fx, slug)

        def finish() -> str:
            """A handed finish started by plan-view, through to its finisher's exit: its log's last line."""
            done, out = self.fx.flow("plan-view", "--plan", path, cwd=self.fx.main)
            self.assertEqual((done, out), (0, "plan preview: handed to delivery FX-9; its preview stops once the "
                                              "hosted page shows that\n"))
            finisher = json.loads((here / "handed.json").read_text())["finisher"]
            deadline = time.monotonic() + 60
            while runs(finisher):
                self.assertLess(time.monotonic(), deadline, "the handed finish ends")
                time.sleep(0.1)
            return (here / "finish.log").read_text().splitlines()[-1]
        # live.json names a pid that no longer runs the live view: the finisher says so and leaves it alone.
        bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(lambda: (bystander.kill(), bystander.wait()))
        (here / "live.json").write_text(json.dumps({"pid": bystander.pid, "port": 9}))
        self.assertTrue(finish().endswith(f" live: left pid {bystander.pid} alone: live.json names it, but it no "
                                          "longer runs the live view"))
        self.assertTrue(runs(bystander.pid))
        # Once that pid has gone, a finish started again says the view isn't running.
        bystander.kill()
        bystander.wait()
        (here / "handed.json").unlink()
        self.assertTrue(finish().endswith(" live: not running"))
        # With no live view recorded at all, it says the same.
        (here / "live.json").unlink()
        (here / "handed.json").unlink()
        self.assertTrue(finish().endswith(" live: not running"))
        plan, _, _ = self.built(slug)
        self.assertEqual((plan["preview"]["approval"], plan["preview"]["delivery"]), ("handed", "FX-9"))
        self.assertEqual(plan["planReview"], expected)
        self.views.validate_plan(plan)

    def test_a_rebuild_writes_only_what_changed_into_the_same_folder(self) -> None:
        path, slug = "docs/plans/rebuilt.md", "rebuilt"
        self.write(path, PLAN.format(slug=slug), "rebuilt: the plan")
        outside = files_of(self.fx.tmp)
        self.view(path)
        here = folder(self.fx, slug)
        made = files_of(self.fx.tmp)
        self.assertEqual({name: seen for name, seen in made.items() if not name.startswith(
            str(here.relative_to(self.fx.tmp.resolve())))}, outside, "nothing is written outside the preview folder")
        self.assertEqual([entry["kind"] for entry in journal(self.fx, slug)], ["plan.updated"])
        inode, before = here.stat().st_ino, files_of(here)
        self.view(path)
        self.assertEqual(files_of(here), before, "a build with nothing changed writes nothing")
        self.assertEqual(len(journal(self.fx, slug)), 1)
        # A story's new title, the plan's and a finish line's: the plan and the record are replaced, in the same folder,
        # with one plan.updated.
        head = self.write(path, PLAN.format(slug=slug).replace("### SHOP-93. A story with no criteria", "### SHOP-93. Renamed")
                          .replace("title: Saved addresses", "title: Kept addresses")
                          .replace("2. The export opens in a spreadsheet.", "2. The export opens anywhere."),
                          "rebuilt: renamed")
        self.view(path)
        after = files_of(here)
        self.assertEqual(here.stat().st_ino, inode)
        for name in ("plan.json", "state.json"):
            self.assertNotEqual(after[name][0], before[name][0], f"{name} is replaced")
        self.assertEqual([entry["kind"] for entry in journal(self.fx, slug)], ["plan.updated", "plan.updated"])
        plan, state, facts = self.built(slug)
        self.assertEqual(plan["units"][-1]["title"], "Renamed")
        self.assertEqual(state["planned"][-1]["title"], "Renamed")
        self.assertEqual((state["meta"]["headline"], plan["outcome"]["summary"]), (PREFIX + "Kept addresses",) * 2)
        self.assertEqual([line["text"] for line in state["finish"]],
                         ["Every saved address survives a sign-out.", "The export opens anywhere."])
        self.assertEqual((facts["commit"], plan["preview"]["commit"]), (head, head))
        # A story removed from the plan leaves both.
        text = PLAN.format(slug=slug)
        head = self.write(path, text[:text.index("### SHOP-93.")] + text[text.index("## Approval handoffs"):],
                          "rebuilt: SHOP-93 removed")
        self.view(path)
        plan, state, facts = self.built(slug)
        self.assertEqual(facts["commit"], head)
        self.assertEqual([unit["subject"] for unit in plan["units"]], ["SHOP-91", "SHOP-92"])
        self.assertEqual([row["subject"] for row in state["planned"]], ["SHOP-91", "SHOP-92"])
        self.assertEqual(here.stat().st_ino, inode)

    def test_rebuilds_wait_for_the_preview_lock_and_run_one_after_the_other(self) -> None:
        path, slug = "docs/plans/locked.md", "locked"
        self.write(path, PLAN.format(slug=slug), "locked: the plan")
        self.view(path)
        here = folder(self.fx, slug)
        self.write(path, PLAN.format(slug=slug).replace("title: Saved addresses", "title: Locked"),
                   "locked: a revision")
        before = {name: (here / name).read_bytes() for name in ("plan.json", "state.json")}
        with open(here / "preview.lock", "a+") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            waiting = self.start(path)
            self.addCleanup(lambda: waiting.poll() is None and waiting.kill())
            time.sleep(2)
            self.assertIsNone(waiting.poll(), "plan-view waits while the lock is held")
            self.assertEqual({name: (here / name).read_bytes() for name in before}, before)
        out, _ = waiting.communicate(timeout=120)
        self.assertEqual(waiting.returncode, 0, out)
        self.assertEqual([entry["kind"] for entry in journal(self.fx, slug)], ["plan.updated", "plan.updated"])
        self.assertEqual(self.built(slug)[1]["meta"]["headline"], PREFIX + "Locked")
        # Two builds started together both succeed, and the second finds nothing left to write.
        self.write(path, PLAN.format(slug=slug).replace("Saved addresses - Plan", "Together"), "locked: together")
        both = [self.start(path) for _ in range(2)]
        for started in both:
            out, _ = started.communicate(timeout=120)
            self.assertEqual(started.returncode, 0, out)
        self.assertEqual(len(journal(self.fx, slug)), 3)

    def test_a_refused_journal_puts_the_plan_back_so_the_next_build_journals_it(self) -> None:
        path, slug = "docs/plans/refused.md", "refused"
        self.write(path, PLAN.format(slug=slug), "refused: the plan")
        self.view(path)
        here = folder(self.fx, slug)
        before = (here / "plan.json").read_bytes()
        self.write(path, PLAN.format(slug=slug).replace("1. Saving addresses.", "1. Saving them."), "refused: wording")
        (here / "journal.jsonl").chmod(0o444)
        self.addCleanup((here / "journal.jsonl").chmod, 0o644)
        refused = self.start(path)
        out, _ = refused.communicate(timeout=120)
        self.assertNotEqual(refused.returncode, 0, out)
        self.assertEqual((here / "plan.json").read_bytes(), before)
        (here / "journal.jsonl").chmod(0o644)
        self.view(path)
        self.assertEqual([entry["kind"] for entry in journal(self.fx, slug)], ["plan.updated", "plan.updated"])
        self.assertNotEqual((here / "plan.json").read_bytes(), before)
        # On a first build the plan written is removed, so the next build is a first build again.
        first, slug = "docs/plans/refused-first.md", "refused-first"
        self.write(first, PLAN.format(slug=slug), "refused-first: the plan")
        fresh = folder(self.fx, slug)
        fresh.mkdir(parents=True)
        (fresh / "journal.jsonl").touch(0o444)
        self.addCleanup((fresh / "journal.jsonl").chmod, 0o644)
        refused = self.start(first)
        out, _ = refused.communicate(timeout=120)
        self.assertNotEqual(refused.returncode, 0, out)
        self.assertFalse((fresh / "plan.json").exists())
        (fresh / "journal.jsonl").chmod(0o644)
        self.view(first)
        self.assertEqual([entry["kind"] for entry in journal(self.fx, slug)], ["plan.updated"])
        self.assertTrue((fresh / "plan.json").exists())

    def test_a_preview_an_older_release_built_moves_to_the_applied_release_and_never_to_a_previous_one(self) -> None:
        receipt_file = self.fx.main / ".agent-skills/active.json"
        receipt = json.loads(receipt_file.read_text())
        applied = {key: receipt["release"][key] for key in ("releaseId", "archiveSha256")}
        older = {"releaseId": "an-older-release", "archiveSha256": "a" * 64}

        def rebuilt_after_repin(slug: str) -> tuple[Path, bytes, int, int, str]:
            """A built preview whose record an older release pins, then a plan commit; the folder, its plan.json, its
            journal's length, and plan-view's exit code and output."""
            path = f"docs/plans/{slug}.md"
            self.write(path, PLAN.format(slug=slug), f"{slug}: the plan")
            self.view(path)
            here = folder(self.fx, slug)
            state = json.loads((here / "state.json").read_text())
            self.assertEqual(state["meta"]["writerGeneration"], applied)
            state["meta"]["writerGeneration"] = older
            (here / "state.json").write_text(json.dumps(state, indent=2) + "\n")
            before, entries = (here / "plan.json").read_bytes(), len(journal(self.fx, slug))
            self.write(path, PLAN.format(slug=slug).replace("1. Saving addresses.", "1. Saving them."),
                       f"{slug}: wording")
            code, out = self.fx.flow("plan-view", "--plan", path, cwd=self.fx.main)
            return here, before, entries, code, out

        here, before, entries, code, out = rebuilt_after_repin("moved")
        self.assertEqual(code, 0, out)
        self.assertEqual(out, f"plan preview: moved the preview record to {applied['releaseId']}\n{UNPUBLISHED}\n")
        self.assertEqual(json.loads((here / "state.json").read_text())["meta"]["writerGeneration"], applied)
        self.assertEqual([entry["kind"] for entry in journal(self.fx, "moved")][entries:], ["plan.updated"])
        self.assertNotEqual((here / "plan.json").read_bytes(), before)
        # The receipt has applied a newer release, and names this generation only as its previous: nothing moves, so
        # the record's writer still refuses this generation's build, and the plan stays as it was.
        newer = {**receipt, "generation": "0" * 64,
                 "release": {**receipt["release"], "releaseId": "a-newer-release", "archiveSha256": "b" * 64},
                 "previous": {"files": [], "generation": receipt["generation"], "release": receipt["release"]}}
        self.assertEqual(receipt["generation"], self.generation.name)
        self.addCleanup(receipt_file.write_bytes, receipt_file.read_bytes())
        receipt_file.write_text(json.dumps(newer))
        here, before, entries, code, out = rebuilt_after_repin("kept")
        self.assertNotEqual(code, 0, out)
        self.assertIn("writer_generation_mismatch", out)
        self.assertNotIn("moved the preview record", out)
        self.assertEqual((here / "plan.json").read_bytes(), before)
        self.assertEqual(json.loads((here / "state.json").read_text())["meta"]["writerGeneration"], older)
        self.assertEqual(len(journal(self.fx, "kept")), entries)
        self.assertNotIn("writer-upgrade", (here / "changes.jsonl").read_text())
        # A receipt the step can't read identifies no running generation: nothing moves, and the record's writer refuses
        # the build in its own words.
        for slug, damage in (("unreadable", lambda: receipt_file.write_text("{not json")),
                             ("listed", lambda: receipt_file.write_text("[1]")), ("missing", receipt_file.unlink)):
            with self.subTest(receipt=slug):
                damage()
                here, before, entries, code, out = rebuilt_after_repin(slug)
                self.assertNotEqual(code, 0, out)
                self.assertIn("writer_generation_mismatch", out)
                self.assertNotIn("Traceback", out)
                self.assertEqual((here / "plan.json").read_bytes(), before)
                self.assertEqual(json.loads((here / "state.json").read_text())["meta"]["writerGeneration"], older)
                self.assertEqual(len(journal(self.fx, slug)), entries)


LINE_MAP = {"id": "line-map", "argv": ["python3", "-B", ".agent-skills/current/skills/delivery-views/scripts/render.py",
                                       "line-map", "--config", ".agents/delivery-views.json", "--binding",
                                       ".agents/orchestration.json", "--state-dir", "{stateDirectory}"],
            "output": "line-map.html", "timeoutSeconds": 30}
# The fixture's HTTPS goes to the fake origin, and the handed finisher, alone, reads the case's clock.
SHIM = """import http.client, pathlib, sys, time
Real = http.client.HTTPConnection
def fixture(host, port=None, timeout=None, context=None):
    assert host == "deliveries.example.com"
    return Real("127.0.0.1", {port}, timeout=timeout)
http.client.HTTPSConnection = fixture
if "PREVIEW_SLOW_PUBLISHER" in __import__("os").environ and sys.argv[0].endswith("hosted.py") and "start" in sys.argv:
    time.sleep(8)  # past the 5 seconds run-delivery gives the publisher's start
if "--finish-handed" in sys.argv:
    real, clock = time.time, pathlib.Path({clock!r})
    time.time = lambda: real() + (float(clock.read_text()) if clock.exists() else 0.0)
    if "PREVIEW_SLOW_STOP" in __import__("os").environ:  # the finisher dwells after each signal it sends
        import os
        def dwelling(send):
            return lambda pid, sig: (send(pid, sig), time.sleep(1))[0]
        os.kill, os.killpg = dwelling(os.kill), dwelling(os.killpg)
"""
LOCAL = re.compile(r"^plan preview: (http://127\.0\.0\.1:([0-9]+)/)$", re.M)
LINK = re.compile(r"^plan preview \(hosted\): (https://deliveries\.example\.com/d/[0-9a-f]{64})$", re.M)


def plan_in(value):
    """The delivery-plan/1 document inside a published cut or a page's plan block."""
    if isinstance(value, dict):
        if value.get("schemaVersion") == "delivery-plan/1":
            return value
        for item in value.values():
            found = plan_in(item)
            if found is not None:
                return found
    if isinstance(value, list):
        for item in value:
            found = plan_in(item)
            if found is not None:
                return found
    return None


def runs(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return sh("ps", "-o", "stat=", "-p", pid, check=False).stdout.strip()[:1] not in ("", "Z")


FAKE_SNAPSHOT = """import json, os, pathlib, sys
tmp = pathlib.Path(os.environ["TMPDIR"]).parent
with (tmp / "forge-asked.jsonl").open("a") as asked:
    asked.write(json.dumps(sys.argv[1:]) + "\\n")
# The program's document as the snapshot reads it, to prove what program-view wrote before running it.
program = sys.argv[sys.argv.index("--program") + 1]
(tmp / "forge-program-seen.json").write_text(pathlib.Path(program).read_text())
answer = tmp / "forge-answer.json"
if not answer.exists():
    sys.stderr.write("snapshot: the forge answered 503\\n")
    sys.exit(1)
sys.stdout.write(answer.read_text())
"""


def program_binding(kind: str) -> dict:
    """A binding whose only declaration is its forge snapshot, as a record's: with --state-dir, which a program's
    snapshot drops."""
    return {"state": {"forgeSnapshot": {"timeoutSeconds": 30, "argv": [
        sys.executable, "-B", "tools/fake_snapshot.py", "--kind", kind, "--workspace", "w", "--repo", "r",
        "--binding", ".agents/orchestration.json", "--state-dir", "{stateDirectory}", "--subject-pattern",
        "PH-[0-9]+", "--token-env", "FIXTURE_FORGE_TOKEN", "--timeout-seconds", "20"]}}}


def ship(key: str, state: str, destination: str, source: str | None = None) -> dict:
    return {"key": key, "title": f"Ship {key}", "state": state, "sourceBranch": source or f"ship/{key}-{destination}",
            "destinationBranch": destination}


ROOT = Path(__file__).resolve().parents[1]
HOSTED_FLOW: dict = {}
# The fixture repository's name, as program-view reads it from its remote's address.
REPOSITORY_NAME = "origin"


class HostedMemberTests(unittest.TestCase):
    """`program_hosted`: a member from another repository, copied from its hosted page into the hub's folder, with the
    page's two answers stood in for."""

    PAGE = "https://views.example/d/" + "a" * 64

    @staticmethod
    def load():
        """The source tree's run_delivery.py, loaded once as a module, without writing bytecode beside it."""
        if "flow" not in HOSTED_FLOW:
            previous = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            try:
                spec = importlib.util.spec_from_file_location("run_delivery_hosted_member",
                                                              ROOT / "skills/run-delivery/scripts/run_delivery.py")
                HOSTED_FLOW["flow"] = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(HOSTED_FLOW["flow"])
            finally:
                sys.dont_write_bytecode = previous
        return HOSTED_FLOW["flow"]

    @classmethod
    def setUpClass(cls) -> None:
        cls.flow = cls.load()

    def serve(self, answers: dict[str, bytes]) -> list[str]:
        asked: list[str] = []

        def read(url: str, limit: int) -> bytes:
            asked.append(url)
            if url not in answers:
                raise OSError("unreachable")
            if len(answers[url]) > limit:
                raise ValueError(f"answered more than {limit} bytes")
            return answers[url]
        patch = unittest.mock.patch.object(self.flow, "hosted_read", read)
        patch.start()
        self.addCleanup(patch.stop)
        return asked

    def cut(self, **change) -> bytes:
        value = {"schemaVersion": "hosted-delivery-snapshot/3", "sourceFingerprint": "c" * 64,
                 "document": {"state": {"planned": [{"subject": "PH-1", "stage": "settled"}]},
                              "journal": [{"kind": "lane.assigned", "at": "2026-12-03T12:00:00Z"}, "not an entry"]},
                 "needs": {"spec": "delivery-needs-you/1", "running": True, "items": [{"text": "Approve"}]}, **change}
        return json.dumps(value).encode()

    def answers(self, body: bytes, digest: str | None = None, confirmed: int | None = None) -> dict[str, bytes]:
        digest = digest or hashlib.sha256(body).hexdigest()
        current = {"digest": digest, **({"sourceConfirmedAt": confirmed} if confirmed is not None else {})}
        return {f"{self.PAGE}/current": json.dumps(current).encode(),
                f"{self.PAGE}/snapshots/{digest}": body}

    def test_a_page_s_cut_becomes_a_copy_beside_the_hub_read_as_a_record_s_folder(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            hub = Path(temporary)
            asked = self.serve(self.answers(self.cut()))
            found, warning = self.flow.program_hosted(hub, "PH-9", self.PAGE)
            folder = hub / "members/PH-9"
            self.assertEqual((found, warning), ({"source": "hosted", "path": str(folder)}, None))
            self.assertEqual(asked[0], f"{self.PAGE}/current")
            self.assertEqual(json.loads((folder / "state.json").read_text()),
                             {"planned": [{"subject": "PH-1", "stage": "settled"}]})
            self.assertEqual([json.loads(line) for line in (folder / "journal.jsonl").read_text().splitlines()],
                             [{"kind": "lane.assigned", "at": "2026-12-03T12:00:00Z"}])
            self.assertEqual(json.loads((folder / "needs-you.json").read_text())["items"], [{"text": "Approve"}])
            # When the page's viewer last confirmed the cut is kept beside it, null when it didn't say.
            self.assertEqual(json.loads((folder / "hosted-current.json").read_text()), {"sourceConfirmedAt": None})
            # A later cut without a Needs you list takes the old one away.
            self.serve(self.answers(self.cut(needs=None), confirmed=1_796_000_000_000))
            self.flow.program_hosted(hub, "PH-9", self.PAGE)
            self.assertFalse((folder / "needs-you.json").exists())
            self.assertEqual(json.loads((folder / "hosted-current.json").read_text()),
                             {"sourceConfirmedAt": 1_796_000_000_000})

    def test_a_cut_it_cannot_trust_keeps_the_last_copy_or_leaves_the_member_plan_side(self) -> None:
        body = self.cut()
        cases = {"served a cut that isn't the digest it named": self.answers(body, "d" * 64) | {
                     f"{self.PAGE}/snapshots/{'d' * 64}": body},
                 "named no digest": {f"{self.PAGE}/current": b'{"digest": "short"}'},
                 "served no delivery cut": self.answers(self.cut(schemaVersion="hosted-program-snapshot/1")),
                 "it couldn't be reached": {}}
        # A cut that matches its digest but isn't a delivery cut's shape: a list, or a journal that isn't a list.
        shapes = {"a list": b"[]", "a journal that is a number": json.dumps({
            "schemaVersion": "hosted-delivery-snapshot/3", "document": {"state": {}, "journal": 5}}).encode()}
        cases = [*cases.items(), *(("served no delivery cut", self.answers(body)) for body in shapes.values())]
        for said, answers in cases:
            with self.subTest(said=said), tempfile.TemporaryDirectory() as temporary:
                hub = Path(temporary)
                self.serve(answers)
                found, warning = self.flow.program_hosted(hub, "PH-9", self.PAGE)
                self.assertIsNone(found)
                self.assertEqual(warning, f"PH-9's hosted page couldn't be read ({said}), so its line stays plan-side")
                (hub / "members/PH-9").mkdir(parents=True)
                (hub / "members/PH-9/state.json").write_text("{}")
                found, warning = self.flow.program_hosted(hub, "PH-9", self.PAGE)
                self.assertEqual(found["source"], "hosted")
                self.assertTrue(warning.endswith("so its line keeps what it last read"))
                self.assertEqual((hub / "members/PH-9/state.json").read_text(), "{}")

    def test_without_fetching_it_reads_only_the_copy_it_holds(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            asked = self.serve({})
            self.assertEqual(self.flow.program_hosted(Path(temporary), "PH-9", self.PAGE, fetch=False), (None, None))
            self.assertEqual(asked, [])


class HubFolderResolutionTests(unittest.TestCase):
    """`hub_folder` and delivery-views' `programs_folder` are one resolution: the hub of a program plan sits under the
    binding's work directory's `program/`, whatever the delivery file says, and under the configured one only outside
    git."""

    def test_hub_folder_agrees_with_programs_folder_for_each_binding(self) -> None:
        flow = HostedMemberTests.load()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        main = Path(temporary.name).resolve() / "main"
        subprocess.run(["git", "init", "-q", str(main)], check=True)
        quieten(main)
        views = flow.plan_validator(types.SimpleNamespace(release=ROOT))
        for binding, work in (({"workRoot": ".worktrees/x"}, ".worktrees"), ({}, ".orchestration")):
            with self.subTest(binding=binding):
                c = types.SimpleNamespace(main=main, root=main, work=".elsewhere", binding=binding, release=ROOT)
                folder = flow.hub_folder(c, "docs/plans/hub/plan.md")
                self.assertEqual(folder, views.programs_folder(main, binding) / "hub")
                self.assertEqual(folder, main / work / "program" / "hub")
        # Outside git there is no main checkout to ask: the configured work directory, as before.
        apart = Path(temporary.name).resolve() / "apart"
        apart.mkdir()
        c = types.SimpleNamespace(main=apart, root=apart, work=".elsewhere", binding={}, release=ROOT)
        self.assertEqual(flow.hub_folder(c, "docs/plans/hub/plan.md"), apart / ".elsewhere" / "program" / "hub")


class HostedReadTests(unittest.TestCase):
    """`hosted_read` against a real server on this machine: it follows no redirect, takes a 200 alone, and reads no more
    than its bound; `program_hosted` says each as a page it couldn't read."""

    LIMIT = 64

    @classmethod
    def setUpClass(cls) -> None:
        cls.flow = HostedMemberTests.load()
        import http.server

        class Answer(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                if self.path.startswith("/moved"):
                    self.send_response(302)
                    self.send_header("Location", "/ok")
                    self.end_headers()
                elif self.path.startswith("/empty"):
                    self.send_response(204)
                    self.end_headers()
                else:
                    body = b"x" * (cls.LIMIT + 1 if self.path.startswith("/big") else cls.LIMIT)
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

            def log_message(self, *args) -> None:
                pass
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Answer)
        cls.addClassCleanup(cls.server.server_close)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.addClassCleanup(cls.server.shutdown)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    def test_it_reads_a_200_within_its_bound_and_refuses_a_redirect_another_status_or_more(self) -> None:
        self.assertEqual(self.flow.hosted_read(f"{self.base}/ok", self.LIMIT), b"x" * self.LIMIT)
        with self.assertRaises(OSError):
            self.flow.hosted_read(f"{self.base}/moved", self.LIMIT)
        with self.assertRaisesRegex(ValueError, "answered 204"):
            self.flow.hosted_read(f"{self.base}/empty", self.LIMIT)
        with self.assertRaisesRegex(ValueError, f"answered more than {self.LIMIT} bytes"):
            self.flow.hosted_read(f"{self.base}/big", self.LIMIT)

    def test_a_page_it_cannot_read_this_way_is_a_warning_and_the_member_stays_plan_side(self) -> None:
        for path, said in (("/moved", "answered 302"), ("/empty", "answered 204"),
                           ("/big", f"answered more than {self.LIMIT} bytes")):
            page = self.base + path
            with self.subTest(path=path), tempfile.TemporaryDirectory() as temporary, \
                    unittest.mock.patch.object(self.flow, "HOSTED_CURRENT_BYTES", self.LIMIT):
                found, warning = self.flow.program_hosted(Path(temporary), "PH-9", page)
                self.assertIsNone(found)
                self.assertEqual(warning, f"PH-9's hosted page couldn't be read ({said}), so its line stays plan-side")


class ProgramForgeTimeoutTests(unittest.TestCase):
    """The program's forge snapshot runs within its binding's `timeoutSeconds`, or 60, and one that runs out keeps the
    last forge.json: in process, with the binding and `run` stood in for."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.flow = HostedMemberTests.load()

    def snapshot(self, spec: dict, answer) -> tuple[list[dict], dict | None, str | None, Path]:
        """Take the snapshot of a program beside a forge.json holding `{"kept": true}`, with `answer` standing in for
        `run`; what `run` was asked, what it returned and the forge.json."""
        argv = [sys.executable, "-B", "tools/fake_snapshot.py", "--kind", "bitbucket", "--state-dir", "s"]
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        program = Path(temporary.name) / "program.json"
        forge = program.with_name(self.flow.PROGRAM_FORGE_FILE)
        forge.write_text('{"kept": true}\n')
        asked: list[dict] = []

        def run(command, **kw):
            asked.append({"argv": command, **kw})
            return answer(command, **kw)
        c = types.SimpleNamespace(root=Path(temporary.name), release=ROOT)
        with unittest.mock.patch.object(self.flow, "binding_state", return_value={"forgeSnapshot": {"argv": argv, **spec}}), \
                unittest.mock.patch.object(self.flow, "run", run):
            found, warning = self.flow.program_forge_snapshot(c, program)
        return asked, found, warning, forge

    def test_the_snapshot_runs_within_the_bindings_timeout_or_sixty_seconds(self) -> None:
        answered = lambda command, **kw: subprocess.CompletedProcess(command, 0, '{"items": []}\n', "")
        for spec, seconds in (({"timeoutSeconds": 7}, 7), ({"timeoutSeconds": 120}, 120), ({}, 60)):
            with self.subTest(spec=spec):
                asked, found, warning, forge = self.snapshot(spec, answered)
                self.assertEqual([call["timeout"] for call in asked], [seconds])
                self.assertEqual((found, warning), ({"items": []}, None))
                self.assertEqual(json.loads(forge.read_text()), {"items": []})

    def test_a_snapshot_that_times_out_keeps_the_last_forge_json(self) -> None:
        def slow(command, **kw):
            raise subprocess.TimeoutExpired(command, kw["timeout"])
        asked, found, warning, forge = self.snapshot({"timeoutSeconds": 7}, slow)
        self.assertEqual([call["timeout"] for call in asked], [7])
        self.assertEqual(warning, "the program's forge snapshot timed out after 7s; kept the last forge.json")
        self.assertEqual(found, {"kept": True})
        self.assertEqual(forge.read_text(), '{"kept": true}\n')


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class MemberCardTests(unittest.TestCase):
    """Member cards, in process: where a member repository's remote is, where a member's delivery is found once it has
    a card or a preview elsewhere, and how a card is pushed to its own ref on a real bare remote."""

    AT = "2026-12-03T12:00:00Z"

    @classmethod
    def setUpClass(cls) -> None:
        cls.flow = HostedMemberTests.load()

    def card(self, **change) -> dict:
        return {"spec": "member-card/1", "key": "PH-1", "plan": "docs/plans/hub/PH-1.md", "program": None,
                "slug": "hub-one", "phase": "running", "page": None, "at": self.AT, "stops": [0, 2],
                "integration": None, **change}

    def git(self, folder: Path, *argv: str) -> str:
        return subprocess.run(["git", *argv], cwd=folder, check=True, text=True, capture_output=True).stdout.strip()

    def test_a_member_repositorys_remote_is_the_hubs_with_its_owner_and_name_in_the_same_scheme(self) -> None:
        for hub in ("https://github.com/acme/admin.git", "file:///tmp/forge/acme/admin.git",
                    "git@github.com:acme/admin.git", "https://github.com/acme/admin"):
            suffix = ".git" if hub.endswith(".git") else ""
            head = hub[:hub.index("acme/")]
            for repository, owner in (("billing", "acme"), ("other/billing", "other")):
                with self.subTest(hub=hub, repository=repository):
                    self.assertEqual(self.flow.card_remote(hub, repository),
                                     (f"{head}{owner}/billing{suffix}", owner, "billing"))
        self.assertIsNone(self.flow.card_remote("admin", "billing"))

    def test_a_member_is_found_by_its_record_its_card_or_its_preview_by_plan_path(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        main = Path(temporary.name)
        record = main / "record"
        record.mkdir()
        (record / "state.json").write_text("{}\n")
        c = types.SimpleNamespace(main=main, work=".orchestration", release=ROOT, root=main)
        running = {"source": "card", "phase": "running", "page": None, "path": "/hub/members/PH-1"}
        closed = {**running, "phase": "closed"}
        with unittest.mock.patch.object(self.flow, "program_record", return_value=record), \
                unittest.mock.patch.object(self.flow, "program_archive", return_value=None):
            # A running record and a running card: the record, which is live.
            self.assertEqual(self.flow.program_found(c, main, "PH-1", "docs/plans/hub/PH-1.md", card=lambda: running),
                             {"source": "record", "path": str(record)})
            # A card that closed outranks a record that hasn't: a close is final.
            self.assertEqual(self.flow.program_found(c, main, "PH-1", "docs/plans/hub/PH-1.md", card=lambda: closed),
                             closed)
            (record / "journal.jsonl").write_text(json.dumps({"kind": "delivery.closed", "at": self.AT}) + "\n")
            self.assertEqual(self.flow.program_found(c, main, "PH-1", "docs/plans/hub/PH-1.md", card=lambda: closed),
                             {"source": "record", "path": str(record)})
        preview = main / ".orchestration/plan-preview/hub-one"
        preview.mkdir(parents=True)
        (preview / "preview.json").write_text(json.dumps({"slug": "hub-one", "plan": "docs/plans/hub/PH-1.md"}))
        with unittest.mock.patch.object(self.flow, "program_record", return_value=None), \
                unittest.mock.patch.object(self.flow, "program_archive", return_value=None):
            # No record or archive here: the card, else the preview its plan path names, though the plan isn't here.
            self.assertEqual(self.flow.program_found(c, main, "PH-1", "docs/plans/hub/PH-1.md", card=lambda: running),
                             running)
            self.assertEqual(self.flow.program_found(c, main, "PH-1", "docs/plans/hub/PH-1.md"),
                             {"source": "preview", "path": str(preview)})
            self.assertEqual(self.flow.program_found(c, main, "PH-2", "docs/plans/hub/PH-2.md"), {"source": "plan"})

    def test_a_plan_claims_the_program_that_links_it_else_the_one_program_plan_in_its_folder(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        main = Path(temporary.name)
        program_text = "# P\n\n## Epics\n\n| # | Epic | Scope | Depends on |\n| --- | --- | --- | --- |\n{rows}\n"
        files = {"docs/plans/hub/plan.md": program_text.format(rows="| 1 | [PH-1](PH-1.md): One | a | none |"),
                 "docs/plans/hub/PH-1.md": "# One\n", "docs/plans/hub/PH-2.md": "# Two, which no row names\n",
                 "docs/plans/pair/one.md": program_text.format(rows="| 1 | Unnamed | a | none |"),
                 "docs/plans/pair/two.md": program_text.format(rows="| 1 | Unnamed | a | none |"),
                 "docs/plans/pair/PH-3.md": "# Three\n", "docs/plans/alone/PH-4.md": "# Four\n"}
        for name, text in files.items():
            (main / name).parent.mkdir(parents=True, exist_ok=True)
            (main / name).write_text(text)
        c = types.SimpleNamespace(main=main, work=".orchestration", release=ROOT, root=main)
        for plan, expected in (("docs/plans/hub/PH-1.md", "docs/plans/hub/plan.md"),
                               ("docs/plans/hub/PH-2.md", "docs/plans/hub/plan.md"),
                               ("docs/plans/pair/PH-3.md", None), ("docs/plans/alone/PH-4.md", None)):
            with self.subTest(plan=plan):
                self.assertEqual(self.flow.program_claim(c, plan), expected)

    def member(self) -> tuple[types.SimpleNamespace, Path]:
        """A member delivery PH-1 in process: its record, started by the state tool, its flow log, and its program's
        hub folder; (its config, the hub folder)."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        state, hub = root / "state", root / "hub"
        hub.mkdir()
        subprocess.run([sys.executable, "-B", str(ROOT / "skills/orchestrate-work/scripts/delivery_state.py"), "--dir",
                        str(state), "init", "--headline", "One"], check=True, capture_output=True)
        c = types.SimpleNamespace(main=root, root=root, release=ROOT, state=state, flow_log=root / "flow-log",
                                  delivery="PH-1", plan=Path("docs/plans/hub/PH-1.md"))
        self.patch("hub_folder", lambda c, program: hub)
        return c, hub

    def patch(self, name: str, value) -> None:
        patcher = unittest.mock.patch.object(self.flow, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_card_step_rebuilds_a_hub_behind_its_member_and_none_that_is_fresh_or_ahead(self) -> None:
        program = "docs/plans/hub/plan.md"
        started = self.flow.time.time()
        stamp = lambda seconds: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started - seconds))
        for case, written, rebuilds in (
                ("older than 60s and than the last entry", {"updated": stamp(120)}, True),
                # Behind an entry 5 seconds old, but only 30 seconds old itself: the 60 seconds alone hold it back.
                ("fresh", {"updated": stamp(30), "entry": 5}, False),
                ("older than 60s, later than the last entry", {"updated": stamp(61)}, False),
                ("absent", None, True), ("not JSON", "{not json", True),
                # A rebuild started here since the last entry, which found nothing new, isn't started again.
                ("behind, but a rebuild started after the last entry", {"updated": stamp(120), "log": 80}, False),
                ("behind, and the last rebuild started before the last entry", {"updated": stamp(120), "log": 100},
                 True),
                ("absent, a rebuild started after the last entry", {"log": 80}, False)):
            with self.subTest(case):
                c, hub = self.member()
                built = []
                self.patch("hub_build_local", lambda c, program: built.append(program) or "rebuilt")
                # The member's last entry is 90 seconds old, unless the case says otherwise.
                entry = written.get("entry", 90) if isinstance(written, dict) else 90
                (c.state / "journal.jsonl").write_text(json.dumps({"kind": "note", "at": stamp(entry)}) + "\n")
                if isinstance(written, dict) and "log" in written:
                    log = hub / self.flow.HUB_LOG
                    log.write_text("program-view: unchanged\n")
                    os.utime(log, (started - written["log"], started - written["log"]))
                if isinstance(written, dict):
                    written = {key: value for key, value in written.items() if key not in ("log", "entry")} or None
                if written is not None:
                    (hub / "program.json").write_text(written if isinstance(written, str) else json.dumps(written))
                self.assertEqual(self.flow.hub_rebuild(c, program), "rebuilt" if rebuilds else None)
                self.assertEqual(built, [program] if rebuilds else [])

    def test_the_card_step_claims_for_a_record_set_up_before_claims_and_keeps_the_membership_item(self) -> None:
        program = "docs/plans/hub/plan.md"
        c, hub = self.member()
        self.patch("program_claim", lambda c, plan: program)
        self.assertEqual(self.flow.record_claim(c), f"claimed {program} as this delivery's program")
        self.assertIsNone(self.flow.record_claim(c))
        claimed = [json.loads(line) for line in (c.state / "journal.jsonl").read_text().splitlines()
                   if json.loads(line)["kind"] == "program.claimed"]
        self.assertEqual([entry["data"] for entry in claimed], [{"program": program}])
        self.assertEqual(json.loads((c.state / "state.json").read_text())["meta"]["program"], program)
        item = c.flow_log / "PH-1.program-membership.json"
        def hub_with(*lines: dict) -> None:
            (hub / "program.json").write_text(json.dumps({"lines": list(lines)}))
        unlisted = {"kind": "unlisted", "why": f"PH-1's record claims {program} but no Epics row names PH-1"}
        hub_with({"row": 3, "key": "PH-1", "marks": [unlisted]})
        self.flow.membership_item(c, program)
        self.assertEqual(json.loads(item.read_text()), {"program": program, "why": unlisted["why"]})
        hub_with({"row": 1, "key": "PH-1", "marks": []})
        self.flow.membership_item(c, program)
        self.assertFalse(item.exists())
        hub_with({"row": 1, "key": "PH-1", "marks": []},
                 {"row": 2, "key": "PH-2", "marks": [{"kind": "unfound", "why": "row 2 names PH-2 but links no plan"}]})
        self.flow.membership_item(c, program)
        self.assertFalse(item.exists())
        hub_with({"row": 2, "key": "PH-2", "marks": []})
        self.flow.membership_item(c, program)
        self.assertEqual(json.loads(item.read_text())["why"],
                         f"the hub has no line for PH-1, though this delivery claims {program}")

    def repositories(self) -> tuple[Path, Path, Path]:
        """A bare remote and a clone of it, in a temporary folder: (folder, remote, clone)."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        bare, clone = root / "acme/admin.git", root / "admin"
        for folder, argv in ((bare, ("init", "-q", "--bare")), (clone, ("init", "-q"))):
            folder.mkdir(parents=True)
            self.git(folder, *argv)
            quieten(folder)
        self.git(clone, "remote", "add", "origin", bare.as_uri())
        return root, bare, clone

    def test_a_deliverys_card_says_its_page_and_phase_and_once_closed_when_and_where(self) -> None:
        root, _, clone = self.repositories()
        (clone / "docs/plans/hub").mkdir(parents=True)
        (clone / "docs/plans/hub/PH-1.md").write_text("---\nreviewSlug: hub-one\n---\n# One\n")
        record = root / "record"
        record.mkdir()
        (record / "state.json").write_text(json.dumps({"finish": [{"id": "a", "met": True}],
                                                       "planned": [{"subject": "PH-11", "stage": "settled"},
                                                                   {"subject": "PH-12", "stage": "building"}]}))
        (record / "hosted-identity.json").write_text(json.dumps({"origin": "https://views.example",
                                                                 "publicId": "a" * 64}))
        c = types.SimpleNamespace(delivery="PH-1", plan=Path("docs/plans/hub/PH-1.md"), root=clone, main=clone,
                                  state=record, release=ROOT, flow_raw={})
        with unittest.mock.patch.object(self.flow, "program_record", return_value=record), \
                unittest.mock.patch.object(self.flow, "program_archive", return_value=None), \
                unittest.mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(root / "state")}):
            card = self.flow.member_card(c)
            self.assertEqual({name: card[name] for name in ("key", "plan", "slug", "phase", "page", "stops")},
                             {"key": "PH-1", "plan": "docs/plans/hub/PH-1.md", "slug": "hub-one", "phase": "running",
                              "page": "https://views.example/d/" + "a" * 64, "stops": [1, 2]})
            self.assertNotIn("closedAt", card)
            (record / "journal.jsonl").write_text(json.dumps({"kind": "delivery.closed", "at": self.AT}) + "\n")
            closed = self.flow.member_card(c)
            # The card names its archive by a locator only this machine's map resolves.
            mapped = json.loads((root / "state/agent-skills/archive-locators.json").read_text())
            self.assertEqual((closed["phase"], closed["closedAt"], closed["finishMet"],
                              mapped[closed["archive"]["locator"]]["path"]), ("closed", self.AT, True, str(record)))
            (record / "state.json").write_text(json.dumps({"finish": [{"id": "a", "met": False}]}))
            ended = self.flow.member_card(c)
            self.assertEqual((ended["phase"], ended["finishMet"]), ("ended", False))
            self.flow.program_model(c).validate_card(ended)
            # The card names the program its record claims over the one its plan's folder holds, and none where a
            # program elsewhere reads the repository's cards (`program.cards`).
            (record / "state.json").write_text(json.dumps({"meta": {"program": "docs/plans/other/plan.md"}}))
            with unittest.mock.patch.object(self.flow, "program_claim", return_value="docs/plans/hub/plan.md"):
                self.assertEqual(self.flow.member_card(c)["program"], "docs/plans/other/plan.md")
                self.assertIsNone(self.flow.member_card(types.SimpleNamespace(
                    **{**vars(c), "flow_raw": {"program": {"cards": True}}}))["program"])
        # Cards are written where a program reads them: a plan in a program plan here, or `program.cards`.
        with unittest.mock.patch.object(self.flow, "program_plan_of", return_value=None):
            self.assertFalse(self.flow.cards_wanted(c, c.plan))
            self.assertTrue(self.flow.cards_wanted(types.SimpleNamespace(flow_raw={"program": {"cards": True}}), c.plan))
        with unittest.mock.patch.object(self.flow, "program_plan_of", return_value="docs/plans/hub/plan.md"):
            self.assertTrue(self.flow.cards_wanted(c, c.plan))

    def test_plan_view_pushes_a_planning_card_naming_its_hosted_preview_once(self) -> None:
        root, bare, clone = self.repositories()
        folder = root / "preview"
        folder.mkdir()
        c = types.SimpleNamespace(root=clone, remote="origin", release=ROOT, main=clone, flow_raw={})
        plan, page = Path("docs/plans/hub/PH-1.md"), "https://views.example/d/" + "b" * 64
        stood = {"open_planning_record": None, "preview_live_config": None, "preview_hosted_on": True,
                 "plan_at_head": ("---\nreviewSlug: hub-one\n---\n# One\n", "c" * 40, self.AT),
                 "preview_folder": folder, "preview_store": (folder, None), "rebuild_preview": (folder, None),
                 "start_preview_hosted": page, "cards_wanted": True, "program_plan_of": "docs/plans/hub/plan.md"}
        with contextlib.ExitStack() as stack:
            for name, value in stood.items():
                stack.enter_context(unittest.mock.patch.object(self.flow, name, return_value=value))
            said = self.flow.preview_lines(c, plan)
            self.assertEqual(said, [f"plan preview (hosted): {page}",
                                    "member card: refs/agent-skills/cards/plan/hub-one is planning"])
            card = json.loads(self.git(bare, "show", "refs/agent-skills/cards/plan/hub-one:card.json"))
            self.assertEqual({name: card[name] for name in ("key", "plan", "program", "slug", "phase", "page")},
                             {"key": None, "plan": "docs/plans/hub/PH-1.md", "program": "docs/plans/hub/plan.md",
                              "slug": "hub-one", "phase": "planning", "page": page})
            # Nothing changed: nothing is pushed, and nothing is said of the card.
            self.assertEqual(self.flow.preview_lines(c, plan), [f"plan preview (hosted): {page}"])

    def test_the_hub_reads_a_cards_page_only_past_planning_and_never_a_card_that_isnt_one(self) -> None:
        root, bare, clone = self.repositories()
        hub = root / "hub"
        c = types.SimpleNamespace(root=clone, remote="origin", release=ROOT)
        refs = {"PH-1": "refs/agent-skills/cards/key/PH-1", "PH-2": "refs/agent-skills/cards/key/PH-2",
                "PH-3": "refs/agent-skills/cards/key/PH-3"}
        page = "https://views.example/d/" + "c" * 64
        for key, phase in (("PH-1", "planning"), ("PH-2", "running"), ("PH-3", "sideways")):
            card = self.card(key=key, phase=phase, page=page)
            self.git(clone, "update-ref", refs[key], self.flow.card_commit(clone, card, None))
        read = []

        def hosted(folder, key, url, *, fetch=True, standing=None):
            read.append((key, url))
            return None, None
        with unittest.mock.patch.object(self.flow, "program_hosted", hosted):
            planning, _ = self.flow.program_card(c, hub, "PH-1", None, None)
            self.assertEqual(planning, {"source": "card", "phase": "planning", "page": page,
                                        "path": str(hub / "members/PH-1")})
            self.assertEqual(read, [])
            running, _ = self.flow.program_card(c, hub, "PH-2", None, None)
            self.assertEqual((running["phase"], read), ("running", [("PH-2", page)]))
            refused, warning = self.flow.program_card(c, hub, "PH-3", None, None)
        self.assertIsNone(refused)
        self.assertTrue(warning.startswith("PH-3's card isn't one ($.phase"), warning)
        self.assertFalse((hub / "members/PH-3/card.json").exists())

    def test_a_card_line_is_read_from_its_pages_copy_when_there_is_one_and_else_from_the_card(self) -> None:
        from tests.delivery_views_fixtures import render
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name)
        two_hours = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 7200))
        (folder / "card.json").write_text(json.dumps(self.card(at=two_hours, stops=[1, 2],
                                                                     page="https://views.example/d/" + "e" * 64)))
        found = {"source": "card", "phase": "running", "page": None, "path": str(folder)}
        model = self.flow.program_model(types.SimpleNamespace(release=ROOT))
        now = datetime.datetime.now(datetime.timezone.utc)
        for reader in (lambda: self.flow.program_facts(model, found), lambda: render.program_facts(found, now)):
            facts = reader()
            self.assertEqual((facts["stops"], facts["needs"], facts["readAt"]), ([1, 2], [], two_hours))
            self.assertEqual([mark["kind"] for mark in model.program_state.line(1, "Ready", facts, None, now)["marks"]],
                             ["stale"])
        # Its page refused, each reader says so on the card's line, since the card was written.
        (folder / "hosted-current.json").write_text(json.dumps({"unread": "answered 403"}))
        for reader in (lambda: self.flow.program_facts(model, found), lambda: render.program_facts(found, now)):
            self.assertEqual(reader()["page"], {"kind": "page", "since": two_hours, "why": "unread-card: answered 403"})
        # The page's copy, once read, is what the line reads: here, a question for the operator.
        (folder / "state.json").write_text("{}\n")
        (folder / "hosted-current.json").write_text(json.dumps({"sourceConfirmedAt": int(time.time() * 1000)}))
        (folder / "needs-you.json").write_text(json.dumps({"spec": "delivery-needs-you/1", "running": True,
                                                           "items": [{"text": "Answer it.", "who": "operator",
                                                                      "kind": "question"}]}))
        for reader in (lambda: self.flow.program_facts(model, found), lambda: render.program_facts(found, now)):
            self.assertEqual([need["text"] for need in reader()["needs"]], ["Answer it."])

    def test_a_card_is_pushed_to_its_own_ref_once_and_built_on_the_remotes_tip_when_it_moved(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        bare, mine, theirs = root / "acme/admin.git", root / "mine", root / "theirs"
        for folder, argv in ((bare, ("init", "-q", "--bare")), (mine, ("init", "-q")), (theirs, ("init", "-q"))):
            folder.mkdir(parents=True)
            self.git(folder, *argv)
            quieten(folder)
        for folder in (mine, theirs):
            self.git(folder, "remote", "add", "origin", bare.as_uri())
        c = types.SimpleNamespace(root=mine, remote="origin", release=ROOT)
        kept, ref = root / "flow/PH-1.card.json", "refs/agent-skills/cards/key/PH-1"
        self.assertEqual(self.flow.publish_card(c, self.card(), kept), f"member card: {ref} is running")
        first = self.git(bare, "rev-parse", ref)
        self.assertEqual(json.loads(self.git(bare, "show", f"{ref}:card.json")), self.card())
        # The same card written later pushes nothing.
        self.assertIsNone(self.flow.publish_card(c, self.card(at="2026-12-03T13:00:00Z"), kept))
        self.assertEqual(self.git(bare, "rev-parse", ref), first)
        # Another machine moves the ref: the next push is refused once, then built on the remote's tip.
        other = types.SimpleNamespace(root=theirs, remote="origin", release=ROOT)
        self.git(theirs, "fetch", "-q", "origin", f"+{ref}:{ref}")
        self.assertIsNotNone(self.flow.publish_card(other, self.card(stops=[1, 2]), root / "flow/theirs.json"))
        moved = self.git(bare, "rev-parse", ref)
        self.assertEqual(self.flow.publish_card(c, self.card(stops=[2, 2]), kept), f"member card: {ref} is running")
        self.assertEqual(self.git(bare, "rev-parse", f"{ref}^"), moved)
        self.assertEqual(json.loads(self.git(bare, "show", f"{ref}:card.json"))["stops"], [2, 2])
        # A remote that can't be reached is said, and nothing fails.
        self.git(mine, "remote", "set-url", "origin", (root / "gone.git").as_uri())
        said = self.flow.publish_card(c, self.card(stops=[1, 1]), kept)
        self.assertTrue(said.startswith("member card: not pushed: "), said)
        # A card that isn't one is never pushed.
        said = self.flow.publish_card(c, self.card(phase="sideways"), kept)
        self.assertTrue(said.startswith("member card: not pushed: ProgramError"), said)


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class ProgramViewTests(unittest.TestCase):
    """`program-view --plan`: the hub's document from a program plan and what the repository holds for each member.

    One fixture repository for the class, holding one program: PH-1 with a live record in the lead's checkout and an
    archive, PH-2 with an archive and a preview, PH-3 with a preview, PH-4 with its plan and an aligned review record,
    a title-only row, a row whose plan sits outside the folder, PH-7 with its record kept apart under the work
    directory, PH-8 with its record where its delivery file's stateDirectory says and an archive, PH-10 with an archive
    whose record folder has another name, and a plan in the folder the table doesn't name."""

    PLAN = "docs/plans/hub/plan.md"

    @classmethod
    def setUpClass(cls) -> None:
        for name, value in vars(installed_release()).items():
            setattr(cls, name, value)
        cls.fx = fx = Fixture(cls.generation, cls.receipt)
        cls.addClassCleanup(fx.close)
        hub = fx.main / "docs/plans/hub"
        hub.mkdir(parents=True)
        (hub / "plan.md").write_text(PROGRAM.format(slug="hub"))
        for key, name, title in (("PH-1", "live", "Live"), ("PH-2", "archived", "Archived"),
                                 ("PH-3", "previewed", "Previewed"), ("PH-4", "ready", "Ready"),
                                 ("PH-7", "apart", "Kept apart"), ("PH-8", "own", "Its own directory"),
                                 ("PH-10", "copied", "Copied under another name"),
                                 ("PH-9", "stray", "A plan the table doesn't name")):
            (hub / f"{key}-{name}.md").write_text(MEMBER.format(slug=f"hub-{name}", title=title))
        aligned = {"schemaVersion": "plan-review-evidence/1", "outcome": "unanimous-alignment"}
        (hub / "PH-4-ready.review.json").write_text(json.dumps(aligned, indent=2) + "\n")
        (fx.main / "docs/plans/elsewhere").mkdir()
        (fx.main / "docs/plans/elsewhere/PH-6.md").write_text(MEMBER.format(slug="elsewhere", title="Elsewhere"))
        (fx.main / ".agents/deliveries").mkdir(parents=True)
        (fx.main / ".agents/deliveries/PH-8.json").write_text(json.dumps({"stateDirectory": "records/PH-8"}) + "\n")
        # The program's forge snapshot, as a binding declares it for a record: a stand-in that answers with
        # <tmp>/forge-answer.json, or fails while there is none, and records the argv it was given.
        (fx.main / "tools/fake_snapshot.py").write_text(FAKE_SNAPSHOT)
        (fx.main / ".agents/orchestration.json").write_text(json.dumps(program_binding("bitbucket"), indent=2) + "\n")
        cls.answer_file, cls.asked = fx.tmp / "forge-answer.json", fx.tmp / "forge-asked.jsonl"
        cls.answer_file.write_text(json.dumps({"schemaVersion": "work-snapshot/1", "items": [], "ships": [],
                                          "defaultBranch": "main"}) + "\n")
        commit(fx.main, "hub: the program and its members")
        # A git before 2.48 makes no origin/HEAD on fetch, and a plans.home read names the default branch by it.
        sh("git", "remote", "set-head", "origin", "main", cwd=fx.main)
        cls.record = fx.main / "lanes/PH-1/.orchestration/state"
        cls.records = {"PH-7": fx.main.resolve() / ".orchestration/deliveries/PH-7/.orchestration/state",
                       "PH-8": fx.main.resolve() / "records/PH-8"}
        cls.archives = {key: fx.tmp / "archive" / key / "latest/state" for key in ("PH-1", "PH-2", "PH-8")}
        cls.archives["PH-10"] = fx.tmp / "archive/PH-10/latest/record-copy"
        cls.previews = {key: fx.main.resolve() / ".orchestration/plan-preview" / slug
                        for key, slug in (("PH-2", "hub-archived"), ("PH-3", "hub-previewed"))}
        for folder in (cls.record, *cls.records.values(), *cls.archives.values()):
            folder.mkdir(parents=True)
            (folder / "state.json").write_text("{}\n")
        for folder in cls.previews.values():
            folder.mkdir(parents=True)
            (folder / "preview.json").write_text("{}\n")
        # What the state sheet reads: PH-1 running and heard from just now, 1 of 2 stories landed; PH-2 closed with
        # every finish line met; PH-8 running with something for the operator. PH-7's empty record never wrote its list,
        # so the hub's copy of it is stale; PH-10's empty archive is no live record, so it isn't.
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        (cls.record / "state.json").write_text(json.dumps({
            "planned": [{"subject": "PH-11", "stage": "settled"}, {"subject": "PH-12", "stage": "building"}]}))
        for folder in (cls.record, cls.records["PH-8"]):
            (folder / "journal.jsonl").write_text(json.dumps({"kind": "lane.assigned", "at": stamp}) + "\n")
            (folder / "needs-you.json").write_text(json.dumps({"spec": "delivery-needs-you/1", "running": True,
                                                               "at": stamp, "items": []}))
        (cls.records["PH-8"] / "needs-you.json").write_text(json.dumps({
            "spec": "delivery-needs-you/1", "running": True, "at": stamp,
            "items": [{"text": "Answer PH-8's question.", "kind": "question", "who": "operator"}]}))
        (cls.archives["PH-2"] / "state.json").write_text(json.dumps({"finish": [{"id": "a", "met": True}]}))
        (cls.archives["PH-2"] / "journal.jsonl").write_text(json.dumps({"kind": "delivery.closed", "at": stamp}))
        # PH-1's and PH-2's integration branches, both cut from main, pushed from another clone: the lead's checkout
        # sees them only once program-view fetches, and PH-2's Cut from names PH-1's branch it shares no work with.
        other = fx.tmp / "pusher"
        sh("git", "clone", "-q", fx.origin, other)
        quieten(other)
        for key in ("PH-1", "PH-2"):
            sh("git", "checkout", "-q", "-b", f"integration-{key}", "origin/main", cwd=other)
            (other / f"{key}.txt").write_text(key + "\n")
            commit(other, f"{key}: its own work")
            sh("git", "push", "-q", "origin", f"integration-{key}", cwd=other)
        scripts = str(fx.release / "skills/delivery-views/scripts")
        sys.path.insert(0, scripts)
        cls.addClassCleanup(sys.path.remove, scripts)
        import program
        cls.model = program

    def program_view(self, plan: str | Path = PLAN, cwd: Path | None = None, code: int = 0) -> str:
        done, out = self.fx.flow("program-view", "--plan", plan, cwd=cwd or self.fx.main)
        self.assertEqual(done, code, out)
        return out

    def document(self) -> dict:
        return json.loads((self.fx.main.resolve() / ".orchestration/program/hub/program.json").read_text())

    def card_ref(self, key: str, **given) -> tuple[str, str]:
        """A running member card for `key` on the fixture's origin, removed from it and the main checkout once the test
        ends: (its ref, its commit)."""
        ref = f"refs/agent-skills/cards/key/{key}"
        value = {"spec": "member-card/1", "key": key, "plan": f"docs/plans/hub/{key}.md", "program": None,
                 "slug": key.lower(), "phase": "running", "page": None, "stops": [0, 1],
                 "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **given}
        commit = HostedMemberTests.load().card_commit(self.fx.origin, value, None)
        sh("git", "-C", self.fx.origin, "update-ref", ref, commit)
        self.addCleanup(lambda: [subprocess.run(["git", "-C", where, "update-ref", "-d", ref], capture_output=True)
                                 for where in (self.fx.origin, self.fx.main)])
        return ref, commit

    def test_a_record_claiming_the_program_with_no_row_naming_it_is_drawn_unlisted_from_where_it_is(self) -> None:
        """A record in a lead checkout, one where its delivery file's stateDirectory says, an archive and a card, each
        claiming the program while no Epics row names its key: the hub draws each after the table's lines, unlisted,
        read from where it is, its membership is incomplete, and program-members lists it as unlisted. The card's page can't
        be read, which its line and the command each say; it is no membership problem, which a pass that doesn't fetch
        would drop again."""
        unread = "https://127.0.0.1:9/d/" + "a" * 64
        main = self.fx.main.resolve()
        hub = main / ".orchestration/program/hub"
        for key, source, folder, delivery in (
                ("PH-20", "record", main / "lanes/PH-20/.orchestration/state", None),
                ("PH-21", "record", main / "records/PH-21", {"stateDirectory": "records/PH-21",
                                                             "plan": "docs/plans/hub/PH-21.md"}),
                ("PH-25", "archive", self.fx.tmp / "archive/PH-25/latest/state", None),
                ("PH-26", "card", hub / "members/PH-26", None)):
            path = main / ".agents/deliveries" / f"{key}.json"
            with self.subTest(key=key):
                try:
                    if source == "card":
                        self.card_ref(key, program=self.PLAN, page=unread)
                    else:
                        folder.mkdir(parents=True)
                        meta = {"program": self.PLAN, **({} if delivery else {"planFile": f"docs/plans/hub/{key}.md"})}
                        (folder / "state.json").write_text(json.dumps({"meta": meta}) + "\n")
                    if delivery:
                        path.write_text(json.dumps(delivery) + "\n")
                    out = self.program_view()
                    doc = self.document()
                    self.model.validate(doc)
                    said = f"{key}'s hosted page couldn't be read (it couldn't be reached), so its line stands on its card"
                    self.assertEqual((out.count(f"program-view: warning: {said}\n"), doc["program"]["membership"]["problems"]),
                                     (int(source == "card"), []))
                    line = next(line for line in doc["lines"] if line["key"] == key)
                    # A record never wrote its "Needs you" list, so the hub's copy of it is stale, as PH-7's is.
                    self.assertEqual((line["listed"], line["found"], [mark["kind"] for mark in line["marks"]]), (
                        False, {"source": "card", "phase": "running", "page": unread, "path": str(folder)}
                        if source == "card" else {"source": source, "path": str(folder)},
                        {"record": ["stale", "unlisted"], "card": ["page", "unlisted"]}.get(source, ["unlisted"])))
                    self.assertGreater(line["row"], 9)
                    self.assertEqual(doc["program"]["membership"]["unlisted"], 1)
                    self.assertFalse(doc["program"]["membership"]["complete"])
                    read = self.model.current_members(self.fx.main, self.PLAN)
                    member = next(member for member in read["members"] if member["key"] == key)
                    self.assertEqual((read["complete"], member["source"], member["marks"][-1]),
                                     (False, source, {"kind": "unlisted", "why": line["marks"][-1]["why"]}))
                    self.assertIn(f"{key}'s {source} claims", member["marks"][-1]["why"])
                finally:
                    shutil.rmtree(folder.parents[1] if source == "archive" else folder if delivery or source == "card"
                                  else main / "lanes" / key, ignore_errors=True)
                    path.unlink(missing_ok=True)

    def test_members_whose_rows_link_no_plan_claim_their_program_and_one_pass_draws_and_tells_it(self) -> None:
        """A program whose Epics rows name two keys and link no plan, as the hub of 2026-12-17 did: the record plan-open
        opened before the program plan was written, which lead-setup of its plan finds, and the one lead-setup and
        lead-init keep in the lead checkout each claim the program before any supervisor pass, and one card step of the
        set-up member, its rebuild run to completion, draws both as members not seen yet, naming their records, puts
        each on the lead's attention, and gives the set-up member a programMembership item."""
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        credit = fx.main / "docs/plans/credit"
        credit.mkdir(parents=True)
        program = "docs/plans/credit/plan.md"
        # Each plan has stories, as lead-setup drafts a delivery from them.
        (credit / "open.md").write_text(REHEARSAL_PLAN.replace("reviewSlug: customer-credit", "reviewSlug: credit-open"))
        (credit / "setup.md").write_text(REHEARSAL_PLAN)
        commit(fx.main, "credit: two plans")
        fx.env.update(RUN_DELIVERY_LOCAL="1", RUN_DELIVERY_SUPERVISOR="off")
        code, out = fx.flow("plan-open", "--plan", "docs/plans/credit/open.md", "--key", "SHOP-1", cwd=fx.main)
        self.assertEqual(code, 0, out)
        opened = Path(re.search(r"planning record of SHOP-1 at (\S+):", out).group(1))
        self.assertNotIn("program", json.loads((opened / "state.json").read_text())["meta"])
        (fx.main / program).write_text(
            "# Credit\n\n## Epics\n\n| # | Epic | Scope | Depends on |\n| --- | --- | --- | --- |\n"
            "| 1 | [SHOP-1](https://tracker.example/browse/SHOP-1): Opened | a | none |\n"
            "| 2 | [SHOP-10](https://tracker.example/browse/SHOP-10): Set up | b | none |\n")
        commit(fx.main, "credit: a program whose rows link no plan")
        code, out = fx.flow("lead-setup", "SHOP-1", "--plan", "docs/plans/credit/open.md", "--base", "feature/FX-1",
                            "--no-authority", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn(f"claimed {program} as this delivery's program", out)
        code, out = fx.flow("lead-setup", "SHOP-10", "--plan", "docs/plans/credit/setup.md", "--base", "feature/FX-1",
                            "--no-authority", cwd=fx.main)
        self.assertEqual(code, 0, out)
        commit(fx.main, "credit setup")
        code, out = fx.flow("--delivery", "SHOP-10", "lead-init", "--no-supervisor", cwd=fx.main)
        self.assertEqual(code, 0, out)
        lead = fx.main / "lanes/SHOP-10/.orchestration/state"
        for folder in (opened, lead):
            with self.subTest(record=str(folder)):
                self.assertEqual(json.loads((folder / "state.json").read_text())["meta"]["program"], program)
                claims = [entry for entry in map(json.loads, (folder / "journal.jsonl").read_text().splitlines())
                          if entry["kind"] == "program.claimed"]
                self.assertEqual([entry["data"] for entry in claims], [{"program": program}])
        # One supervisor pass of the set-up member: its card step in process, the hub's rebuild run to completion.
        probe = ("import json, subprocess, sys, types; from pathlib import Path; sys.path.insert(0, sys.argv[1]); "
                 "import run_delivery as f; "
                 "f.subprocess = types.SimpleNamespace(**{n: getattr(subprocess, n) for n in dir(subprocess)}); "
                 "f.subprocess.Popen = lambda argv, **kw: subprocess.run(argv, **{k: v for k, v in kw.items() "
                 "if k != 'start_new_session'}); "
                 "f.CFG = c = f.Config(Path.cwd(), 'SHOP-10'); f.card_step(c); "
                 "print(json.dumps(f.needs_you(c, f.record_of(c))))")
        done = sh(sys.executable, "-B", "-c", probe, fx.tool.parent, cwd=fx.main, env=fx.env)
        needs = json.loads(done.stdout.splitlines()[-1])
        doc = json.loads((fx.main.resolve() / ".orchestration/program/credit/program.json").read_text())
        unfound = {line["key"]: line["marks"] for line in doc["lines"]}
        self.assertEqual(unfound, {key: [{"kind": "unfound", "why": f"row {row} names {key} but links no plan; "
                                                                    f"{key}'s record claims it for this program"}]
                                   for row, key in ((1, "SHOP-1"), (2, "SHOP-10"))})
        self.assertFalse(doc["program"]["membership"]["complete"])
        tokens = HostedMemberTests.load().attention_tokens(doc)
        self.assertEqual(sorted(token for token in tokens if "@unfound@" in token), ["1@unfound@@mark", "2@unfound@@mark"])
        [item] = [item for item in needs if item["kind"] == "programMembership"]
        self.assertEqual((item["text"], item["who"]),
                         (f"{program}'s hub can't place this delivery: {unfound['SHOP-10'][0]['why']}", "lead"))

    def test_current_members_reads_the_program_afresh_and_leaves_the_hub_as_it_is(self) -> None:
        self.program_view()
        hub = self.fx.main.resolve() / ".orchestration/program/hub"
        before = {path: path.read_bytes() for path in sorted(hub.rglob("*")) if path.is_file()}
        state = self.record / "state.json"
        kept_state, journal = state.read_bytes(), self.record / "journal.jsonl"
        kept_journal = journal.read_bytes()
        self.addCleanup(state.write_bytes, kept_state)
        self.addCleanup(journal.write_bytes, kept_journal)
        head = sh("git", "rev-parse", "HEAD", cwd=self.fx.main).stdout.strip()
        state.write_text(json.dumps({**json.loads(kept_state), "meta": {"baseHead": head}}))
        # PH-2's archive names the head it released, PH-3's preview the commit it shows, and PH-26, which no row names,
        # claims the program by its card.
        released, shown = "d" * 40, "c" * 40
        archived, preview = self.archives["PH-2"] / "state.json", self.previews["PH-3"] / "preview.json"
        for path, change in ((archived, {"meta": {"releasedHead": released}}), (preview, {"commit": shown})):
            self.addCleanup(path.write_bytes, path.read_bytes())
            path.write_text(json.dumps({**json.loads(path.read_text()), **change}))
        _, carded = self.card_ref("PH-26", program=self.PLAN)
        first = self.model.current_members(self.fx.main, self.PLAN)
        members = {member["key"]: member for member in first["members"]}
        self.assertEqual({key: (members[key]["source"], members[key]["stage"]) for key in ("PH-1", "PH-2", "PH-3", "PH-4")},
                         {"PH-1": ("record", "running"), "PH-2": ("archive", "closed"),
                          "PH-3": ("preview", "planning"), "PH-4": ("plan", "planning")})
        # Each member's revision is that of the source it was read from.
        planned = sh("git", "log", "-1", "--format=%H", "--", "docs/plans/hub/PH-4-ready.md", cwd=self.fx.main).stdout
        self.assertEqual({key: members[key]["revision"] for key in ("PH-1", "PH-2", "PH-3", "PH-4", "PH-26")},
                         {"PH-1": f"{head}/entry:1", "PH-2": f"{released}/entry:1", "PH-3": shown,
                          "PH-4": planned.strip(), "PH-26": carded})
        self.assertEqual((members["PH-4"]["plan"], members["PH-4"]["slug"], members["PH-4"]["marks"]),
                         ("docs/plans/hub/PH-4-ready.md", "hub-ready", []))
        self.assertEqual(members["PH-7"]["marks"], [{"kind": "stale", "why": "evidence that can't be read"}])
        self.assertEqual((first["complete"], first["problems"]), (False, []))
        # One journal entry later, the base head unchanged, the record's revision moves.
        journal.write_text(kept_journal.decode() + json.dumps({"kind": "lane.assigned", "at": "2026-12-03T12:00:00Z"})
                           + "\n")
        again = {member["key"]: member for member in self.model.current_members(self.fx.main, self.PLAN)["members"]}
        self.assertEqual(again["PH-1"]["revision"], f"{head}/entry:2")
        self.assertEqual({path: path.read_bytes() for path in sorted(hub.rglob("*")) if path.is_file()}, before)
        # A read that can't be made says why, with no member, and raises nothing.
        for root, plan in ((self.fx.tmp / "nowhere", self.PLAN), (self.fx.main, "docs/plans/hub/missing.md")):
            with self.subTest(root=root.name, plan=plan):
                failed = self.model.current_members(root, plan)
                self.assertEqual((failed["complete"], failed["members"], len(failed["problems"])), (False, [], 1))
                self.assertTrue(failed["problems"][0]["cause"])

    def test_a_claim_on_a_program_plan_no_longer_there_is_a_problem_and_each_slug_follows_one_rule(self) -> None:
        """PH-1's record claims a program plan moved away since, as a renamed program's deliveries do until they claim
        again; PH-4's plan has a review slug the operator desk can't pin, so its member slug is its plan path's."""
        state, ready = self.record / "state.json", self.fx.main / "docs/plans/hub/PH-4-ready.md"
        kept_state, kept_ready = state.read_bytes(), ready.read_bytes()
        self.addCleanup(state.write_bytes, kept_state)
        self.addCleanup(ready.write_bytes, kept_ready)
        gone = "docs/plans/hub/gone.md"
        state.write_text(json.dumps({**json.loads(kept_state),
                                     "meta": {"program": gone, "planFile": "docs/plans/hub/PH-1-live.md"}}))
        ready.write_text(MEMBER.format(slug="4-ready", title="Ready"))
        read = self.model.current_members(self.fx.main, self.PLAN)
        said = f"row 1 names PH-1, but PH-1's record claims {gone}, a program plan that is no longer there"
        self.assertEqual((read["complete"], [problem for problem in read["problems"] if problem.get("key") == "PH-1"]),
                         (False, [{"key": "PH-1", "plan": "docs/plans/hub/PH-1-live.md", "cause": said}]))
        slugs = {member["key"]: member["slug"] for member in read["members"]}
        digest = hashlib.sha256(b'"docs/plans/hub/PH-4-ready.md"').hexdigest()[:20]
        self.assertEqual((slugs["PH-1"], slugs["PH-3"], slugs["PH-4"]), ("hub-live", "hub-previewed", f"plan-{digest}"))
        self.assertEqual(slugs["PH-4"], self.model.member_slug("docs/plans/hub/PH-4-ready.md", "4-ready"))
        # A claim on another program plan that is still there is a problem naming both plans.
        other = "docs/plans/other/plan.md"
        (self.fx.main / other).parent.mkdir()
        self.addCleanup(shutil.rmtree, (self.fx.main / other).parent, True)
        (self.fx.main / other).write_text("# Other\n\n## Epics\n\n| # | Epic | Scope | Depends on |\n"
                                          "| --- | --- | --- | --- |\n| 1 | Unnamed | a | none |\n")
        state.write_text(json.dumps({**json.loads(kept_state),
                                     "meta": {"program": other, "planFile": "docs/plans/hub/PH-1-live.md"}}))
        read = self.model.current_members(self.fx.main, self.PLAN)
        said = f"row 1 names PH-1, but PH-1's record claims it for {other}, not {self.PLAN}"
        self.assertEqual([problem for problem in read["problems"] if problem.get("key") == "PH-1"],
                         [{"key": "PH-1", "plan": "docs/plans/hub/PH-1-live.md", "cause": said}])

    def test_the_hubs_cut_links_only_the_members_this_publisher_holds_and_no_local_path(self) -> None:
        """`program-cut`, the hub's watcher's collect: the program as its members are now, projected for the hosted
        viewer. PH-1's live record holds this publisher's hosted identity, so its line opens PH-1's hosted page; PH-2's
        archive holds another repository's, so its line opens nothing."""
        views = self.fx.main / ".agents/delivery-views.json"
        before = views.read_bytes() if views.exists() else None
        self.addCleanup(lambda: views.write_bytes(before) if before is not None else views.unlink(missing_ok=True))
        views.write_text(json.dumps(publisher_fixtures.CFG))
        identity = {"spec": "hosted-delivery-identity/1", "origin": publisher_fixtures.CFG["hosted"]["origin"],
                    "repositoryId": publisher_fixtures.CFG["hosted"]["repositoryId"], "publicId": "a" * 64,
                    "receipt": {"sequence": 1}}
        for folder, change in ((self.record, {}), (self.archives["PH-2"], {"repositoryId": "another", "publicId": "b" * 64})):
            path = folder / "hosted-identity.json"
            path.write_text(json.dumps({**identity, **change}))
            self.addCleanup(path.unlink, missing_ok=True)
        done, out = self.fx.flow("program-cut", "--plan", self.PLAN, cwd=self.fx.main)
        self.assertEqual(done, 0, out)
        cut = json.loads(out.strip().splitlines()[-1])
        self.assertEqual(cut["schemaVersion"], "hosted-program-snapshot/1")
        lines = {line["key"]: line for line in cut["lines"] if line["key"]}
        self.assertEqual({key: line["href"] for key, line in lines.items() if line["href"]},
                         {"PH-1": publisher_fixtures.CFG["hosted"]["origin"] + "/d/" + "a" * 64})
        self.assertEqual((lines["PH-1"]["source"], lines["PH-2"]["source"], lines["PH-3"]["source"]),
                         ("record", "archive", "preview"))
        said = json.dumps(cut)
        for local in (str(self.fx.main.resolve()), str(self.fx.tmp), "plan-preview", '"path"'):
            self.assertNotIn(local, said)
        # It publishes nothing itself, and writes no hub registry: the watcher it serves does the publishing.
        self.assertFalse(any((self.fx.main / ".git/agent-skills/programs").glob("*.json")))

    def test_program_wait_wakes_on_the_hubs_new_item_once_and_program_wake_reads_it(self) -> None:
        hub = self.fx.main.resolve() / ".orchestration/program/hub"
        for name in ("program-attention.json", "program-wakes.jsonl", "program-wakes.read"):
            self.addCleanup((hub / name).unlink, missing_ok=True)
        done, out = self.fx.flow("program-wait", "--plan", self.PLAN, "--timeout", "0", cwd=self.fx.main)
        self.assertEqual(done, 0, out)
        wake = json.loads(out[out.index("{"):])
        self.assertIn({"row": 8, "key": "PH-8", "what": "Answer PH-8's question.", "since": None,
                       "waitingOn": "operator", "token": "8@question@@operator"}, wake["items"])
        # The same item at the next wait wakes nothing: it ends when its time runs out.
        done, out = self.fx.flow("program-wait", "--plan", self.PLAN, "--timeout", "0", cwd=self.fx.main)
        self.assertEqual(done, 3, out)
        done, out = self.fx.flow("program-wake", "--plan", self.PLAN, cwd=self.fx.main)
        self.assertEqual(done, 0, out)
        self.assertIn("- line 8 (PH-8): Answer PH-8's question; waiting on the operator", out)
        done, out = self.fx.flow("program-wake", "--plan", self.PLAN, cwd=self.fx.main)
        self.assertIn("program-wake: no unread wake", out)

    def test_each_member_is_found_where_its_delivery_is_first(self) -> None:
        out = self.program_view()
        doc = self.document()
        self.model.validate(doc)
        target = self.fx.main.resolve() / ".orchestration/program/hub/program.json"
        self.assertIn(f"program-view: A hub of epics: 8 lines, 7 members; ", out)
        self.assertIn(str(target), out)
        self.assertIn("program-view: warning: row 6 names PH-6 with a plan outside docs/plans/hub/ and names no "
                      "repository, so it is no member of this program: give its repository after its title, as "
                      "`Title (repository)`", out)
        membership = doc["program"]["membership"]
        self.assertEqual({name: value for name, value in doc["program"].items() if name != "membership"}, {
            "name": "A hub of epics", "plan": self.PLAN, "folder": "hub", "default": "main",
            "repository": REPOSITORY_NAME, "state": "Needs you",
            "headline": "Line 8 needs you: Answer PH-8's question.",
            "note": "Line 7 is out of date: nothing new from it for over an hour.", "closed": [1, 8],
            "attention": {"needs": [{"rows": [8], "text": "Answer PH-8's question.", "kind": "question", "since": None,
                                     "waitingOn": "operator"}],
                          "waiting": []},
            "ready": {"state": "unchecked", "base": None, "default": None, "behind": None, "at": None, "items": [],
                      "resolved": []}})
        self.assertIn("program-view: Needs you: Line 8 needs you: Answer PH-8's question.\n", out)
        lines = {line["row"]: line for line in doc["lines"]}
        self.assertEqual(sorted(lines), [1, 2, 3, 4, 5, 7, 8, 9])
        # No record here claims the program, so its membership is the table's: PH-7's copy is stale, and the members
        # with neither a plan file nor anything delivered are not seen yet.
        self.assertEqual({name: value for name, value in membership.items() if name != "oldest"},
                         {"complete": False, "listed": 7, "unlisted": 0, "unfound": 0, "stale": 1, "problems": []})
        self.assertIsInstance(membership["oldest"], str)
        self.assertNotIn("PH-9", [line["key"] for line in doc["lines"]])
        # The live record wins over the archive; the archive over the preview.
        self.assertEqual(lines[1]["found"], {"source": "record", "path": str(self.record.resolve())})
        self.assertEqual(lines[2]["found"]["source"], "archive")
        self.assertEqual(Path(lines[2]["found"]["path"]).resolve(), self.archives["PH-2"].resolve())
        self.assertEqual(lines[3]["found"], {"source": "preview", "path": str(self.previews["PH-3"])})
        # The record kept apart, and the one its delivery file places (over its archive), are live records too.
        self.assertEqual(lines[7]["found"], {"source": "record", "path": str(self.records["PH-7"])})
        self.assertEqual(lines[8]["found"], {"source": "record", "path": str(self.records["PH-8"])})
        # An archive whose record folder isn't named after the state directory is still the archive.
        self.assertEqual(lines[9]["found"]["source"], "archive")
        self.assertEqual(Path(lines[9]["found"]["path"]).resolve(), self.archives["PH-10"].resolve())
        self.assertEqual((lines[3]["state"], lines[3]["reviewAligned"]), ("Planning", False))
        self.assertEqual((lines[4]["found"], lines[4]["state"], lines[4]["reviewAligned"]),
                         ({"source": "plan"}, "Ready", True))
        self.assertEqual((lines[5]["key"], lines[5]["member"], lines[5]["state"]), (None, False, "Proposed"))
        self.assertEqual([lines[n]["cutFrom"] for n in (1, 2, 3)], [None, "integration-PH-1", "integration-PH-2"])
        self.assertEqual(lines[1]["scope"], "one; two")
        # The state sheet, read from each record or archive, and stacking from Cut from and Depends on.
        self.assertEqual({n: (lines[n]["state"], lines[n]["marks"], lines[n]["stops"]) for n in lines}, {
            1: ("Building", [], [1, 2]), 2: ("Closed", [], [0, 0]), 3: ("Planning", [], None),
            4: ("Ready", [], None), 5: ("Proposed", [], None), 7: ("Idle", [{"kind": "stale"}], [0, 0]),
            8: ("Needs you", [], [0, 0]), 9: ("Idle", [], [0, 0])})
        # PH-1 and PH-2 have integration branches on the remote, found by the fetch; the rest are dashed.
        self.assertEqual({n: (lines[n]["from"], lines[n]["dashed"]) for n in lines}, {
            1: (None, False), 2: (1, False), 3: (2, True), 4: (1, True), 5: (4, True), 7: (1, True), 8: (1, True),
            9: (1, True)})
        self.assertIn("program-view: warning: row 2 shares no work with integration-PH-1, which its Cut from names: "
                      "its integration branch was cut from main's history, so check its Cut from\n", out)
        # Built again with nothing changed, the document is left as it was.
        self.assertIn("; unchanged ", self.program_view())
        self.assertEqual(self.document(), doc)

    def test_a_member_from_another_repository_is_read_from_its_hosted_copy_and_a_page_it_cannot_read_is_said(self):
        """A program whose rows name the repository each delivers from: PH-31 links its hosted page, which can't be read
        here, so it keeps the copy an earlier read left beside the hub; PH-32 names its repository by a forge link and
        links its plan there, so it is Planning; PH-33 links a hosted page never read, so it is plan-side."""
        folder = self.fx.main / "docs/plans/cross"
        folder.mkdir()
        self.addCleanup(shutil.rmtree, folder)
        unread = "https://127.0.0.1:9/d/" + "a" * 64
        (folder / "plan.md").write_text(
            "# Across repositories\n\n## Epics\n\n| # | Epic | Scope | Depends on | Group |\n"
            "| --- | --- | --- | --- | --- |\n"
            f"| 1 | [PH-31]({unread}): Payroll export (payroll) | a | none | Money |\n"
            "| 2 | [PH-32](https://github.com/acme/billing/blob/main/docs/plan.md): Invoices | b | 1 | Money |\n"
            f"| 3 | [PH-33](../../../payroll/plan.md): Tax tables ([payroll]({unread.replace('a' * 64, 'b' * 64)})) "
            "| c | 1 and 2 | |\n")
        hub = self.fx.main.resolve() / ".orchestration/program/cross"
        self.addCleanup(shutil.rmtree, hub, True)
        kept = hub / "members/PH-31"
        kept.mkdir(parents=True)
        (kept / "state.json").write_text(json.dumps({"planned": [{"subject": "PH-41", "stage": "settled"},
                                                                 {"subject": "PH-42", "stage": "planned"}]}))
        (kept / "journal.jsonl").write_text(json.dumps({"kind": "lane.assigned", "at": time.strftime(
            "%Y-%m-%dT%H:%M:%SZ", time.gmtime())}) + "\n")
        # The copy was last read two hours ago, and the page can't be read now: the hub's copy is stale.
        read = time.time() - 2 * 3600
        os.utime(kept / "state.json", (read, read))
        out = self.program_view("docs/plans/cross/plan.md")
        doc = json.loads((hub / "program.json").read_text())
        self.model.validate(doc)
        self.assertEqual(doc["warnings"], [])
        lines = {line["row"]: line for line in doc["lines"]}
        self.assertEqual({n: (line["key"], line["member"], line["found"], line["state"], line["repository"],
                              line["group"]) for n, line in lines.items()}, {
            1: ("PH-31", True, {"source": "hosted", "path": str(kept)}, "Idle", "payroll", "Money"),
            2: ("PH-32", True, {"source": "plan"}, "Planning", "billing", "Money"),
            3: ("PH-33", True, {"source": "plan"}, "Planning", "payroll", None)})
        self.assertEqual((lines[1]["stops"], lines[3]["dependsOn"]), ([1, 2], [1, 2]))
        # Its page unread and never confirmed, it says so since the copy was last read.
        self.assertEqual(lines[1]["marks"], [{"kind": "stale", "since": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                                                                     time.gmtime(read))},
                                             {"kind": "page", "why": "unread-copy: it couldn't be reached",
                                              "since": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(read))}])
        self.assertIn("program-view: warning: PH-31's hosted page couldn't be read (it couldn't be reached), so its line keeps "
                      "what it last read", out)
        self.assertIn("program-view: warning: PH-33's hosted page couldn't be read (it couldn't be reached), so its line stays "
                      "plan-side", out)

    def test_it_reads_the_working_tree_that_holds_the_plan_wherever_it_is_run(self) -> None:
        tree = self.fx.tmp / "other-tree"
        sh("git", "worktree", "add", "-q", "--detach", tree, "HEAD", cwd=self.fx.main)
        self.addCleanup(sh, "git", "worktree", "remove", "--force", tree, cwd=self.fx.main)
        # Uncommitted there: the working tree is what is read, never HEAD. PH-3's plan is gone, so it is Proposed.
        (tree / "docs/plans/hub/PH-3-previewed.md").unlink()
        (tree / "docs/plans/hub/PH-4-ready.review.json").unlink()
        self.program_view(tree / self.PLAN, cwd=self.fx.tmp)
        lines = {line["row"]: line for line in self.document()["lines"]}
        self.assertEqual((lines[3]["found"], lines[3]["state"]), ({"source": "none"}, "Proposed"))
        self.assertEqual(lines[4]["state"], "Planning")
        self.assertEqual(lines[1]["found"]["source"], "record")
        self.program_view()  # and back, for the other cases

    def test_a_delivery_named_by_two_program_plans_refuses_both_builds(self) -> None:
        second = self.fx.main / "docs/plans/hub/plan-next.md"
        second.write_text("# Next\n\n## Epics\n\n| # | Epic | Scope | Depends on |\n| --- | --- | --- | --- |\n"
                          "| 1 | [PH-4](PH-4-ready.md): Ready, again | d | none |\n")
        self.addCleanup(second.unlink)
        for plan in (self.PLAN, "docs/plans/hub/plan-next.md"):
            out = self.program_view(plan, code=2)
            self.assertIn("PH-4 is also a member of", out)
            self.assertIn(self.PLAN, out)
            self.assertIn("docs/plans/hub/plan-next.md", out)

    def test_a_hub_is_never_overwritten_by_another_program_plan_of_the_same_folder_name(self) -> None:
        self.program_view()
        before = self.document()
        table = ("# Another\n\n## Epics\n\n| # | Epic | Scope | Depends on |\n| --- | --- | --- | --- |\n"
                 "| 1 | [PH-11](PH-11.md): Eleven | k | none |\n")
        for plan in ("docs/plans/hub/plan-next.md", "docs/elsewhere/hub/plan.md"):
            path = self.fx.main / plan
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(table)
            self.addCleanup(path.unlink)
            out = self.program_view(plan, code=2)
            self.assertIn(f"is the hub of {self.PLAN}, and {plan} would take its place", out)
            self.assertEqual(self.document(), before)

    def test_a_hub_whose_plan_is_gone_or_unreadable_is_rebuilt(self) -> None:
        table = ("# Solo {n}\n\n## Epics\n\n| # | Epic | Scope | Depends on |\n| --- | --- | --- | --- |\n"
                 "| 1 | Unnamed | s | none |\n")
        first, second = self.fx.main / "docs/first/solo/plan.md", self.fx.main / "docs/second/solo/plan.md"
        hub = self.fx.main.resolve() / ".orchestration/program/solo/program.json"
        for path, n in ((first, 1), (second, 2)):
            path.parent.mkdir(parents=True)
            path.write_text(table.format(n=n))
        self.addCleanup(second.unlink)
        self.program_view(first.relative_to(self.fx.main))
        first.unlink()  # renamed away: the hub it named no longer holds a program plan in the tree
        self.program_view(second.relative_to(self.fx.main))
        self.assertEqual(json.loads(hub.read_text())["program"]["plan"], "docs/second/solo/plan.md")
        hub.write_text("{not json")
        self.assertIn("; wrote ", self.program_view(second.relative_to(self.fx.main)))
        self.assertEqual(json.loads(hub.read_text())["program"]["name"], "Solo 2")

    def closed(self, folder: Path) -> None:
        """Close the record or archive in `folder` with every finish line met, for this case only."""
        saved = {name: (folder / name).read_text() if (folder / name).exists() else None
                 for name in ("state.json", "journal.jsonl")}

        def restore() -> None:
            for name, text in saved.items():
                if text is None:
                    (folder / name).unlink(missing_ok=True)
                else:
                    (folder / name).write_text(text)
        self.addCleanup(restore)
        (folder / "state.json").write_text(json.dumps({"finish": [{"id": "a", "met": True}]}))
        (folder / "journal.jsonl").write_text(json.dumps({"kind": "delivery.closed", "at": "2026-12-01T00:00:00Z"}))

    def answer(self, ships: list[dict] | None, raw: str | None = None) -> None:
        """What the forge answers from now on, for this case only; None fails the snapshot, and `raw` is answered as
        it is."""
        before = self.answer_file.read_text() if self.answer_file.exists() else None
        self.addCleanup(lambda: self.answer_file.write_text(before) if before is not None
                        else self.answer_file.unlink(missing_ok=True))
        if raw is not None:
            self.answer_file.write_text(raw)
        elif ships is None:
            self.answer_file.unlink(missing_ok=True)
        else:
            self.answer_file.write_text(json.dumps({"schemaVersion": "work-snapshot/1", "items": [],
                                                         "ships": ships, "defaultBranch": "main"}))

    def forge(self) -> Path:
        return self.fx.main.resolve() / ".orchestration/program/hub/forge.json"

    def test_each_line_reads_its_release_from_the_program_s_forge_snapshot(self) -> None:
        self.closed(self.records["PH-7"])
        self.closed(self.archives["PH-10"])
        self.answer([ship("PH-2", "merged", "dev-alt-8"), ship("PH-7", "merged", "main"),
                     ship("PH-10", "merged", "dev-alt-8"), ship("PH-10", "open", "main"),
                     ship("PH-1", "merged", "main"), ship("PH-12", "merged", "main")])
        asked = self.asked.read_text().count("\n") if self.asked.exists() else 0
        out = self.program_view()
        doc = self.document()
        lines = {line["row"]: line for line in doc["lines"]}
        merge = {n for need in doc["program"]["attention"]["needs"] if need["kind"] == "shipPullRequest"
                 for n in need["rows"]}
        self.assertEqual({n: (lines[n]["state"], lines[n]["release"], n in merge) for n in (1, 2, 7, 9)}, {
            # A live record wins whatever its ship pull requests say, which its release still reports.
            1: ("Building", {"state": "On main", "branch": None, "waiting": False}, False),
            2: ("In QA", {"state": "In QA", "branch": "dev-alt-8", "waiting": False}, False),
            7: ("On main", {"state": "On main", "branch": None, "waiting": False}, False),
            9: ("In QA", {"state": "In QA", "branch": "dev-alt-8", "waiting": True}, True)})
        self.assertNotIn("warning: the program's forge snapshot", out)
        # The binding's own snapshot, in program mode: no --state-dir, and the program's document to read.
        argv = json.loads(self.asked.read_text().splitlines()[asked])
        self.assertNotIn("--state-dir", argv)
        self.assertEqual(argv[-2:], ["--program", str(self.fx.main.resolve() / ".orchestration/program/hub/program.json")])
        self.assertEqual(argv[:4], ["--kind", "bitbucket", "--workspace", "w"])
        self.assertEqual(json.loads(self.forge().read_text())["ships"][0]["key"], "PH-2")

    def test_a_record_s_snapshot_command_becomes_the_program_s(self) -> None:
        argv = ["python3", "-B", ".agent-skills/current/skills/delivery-views/scripts/snapshot.py", "--kind",
                "bitbucket", "--workspace", "eshyft", "--binding", ".agents/orchestration.json", "--state-dir",
                "{stateDirectory}", "--ship-key", "PH-1", "--ship-key=PH-2", "--state-dir=/x", "--program", "/old",
                "--token-env", "T", "--timeout-seconds", "40"]
        made = self.fx.call("program_forge_command", argv, "/p/program.json", "/gen", cwd=self.fx.main)
        self.assertEqual(made, ["python3", "-B", "/gen/skills/delivery-views/scripts/snapshot.py", "--kind",
                                "bitbucket", "--workspace", "eshyft", "--binding", ".agents/orchestration.json",
                                "--token-env", "T", "--timeout-seconds", "40", "--program", "/p/program.json"])
        # A snapshot command of the repository's own is run as it is.
        own = self.fx.call("program_forge_command", ["sh", "tools/snapshot.sh", "--kind", "github"], "/p", "/gen",
                           cwd=self.fx.main)
        self.assertEqual(own, ["sh", "tools/snapshot.sh", "--kind", "github", "--program", "/p"])
        bare = self.fx.call("program_forge_command", ["python3", "skills/delivery-views/scripts/snapshot.py"], "/p",
                            "/gen", cwd=self.fx.main)
        self.assertEqual(bare, ["python3", "/gen/skills/delivery-views/scripts/snapshot.py", "--program", "/p"])

    def test_a_closed_member_with_only_an_open_ship_pull_request_is_closed_and_asks_the_operator_to_merge(self):
        self.closed(self.archives["PH-10"])
        self.answer([ship("PH-10", "open", "dev-alt-8")])
        self.program_view()
        doc = self.document()
        line = {line["row"]: line for line in doc["lines"]}[9]
        self.assertEqual((line["state"], line["marks"], line["release"]),
                         ("Closed", [], {"state": None, "branch": None, "waiting": True}))
        self.assertIn({"rows": [9], "text": "Merge its ship pull request", "kind": "shipPullRequest", "since": None,
                       "waitingOn": "operator"}, doc["program"]["attention"]["needs"])

    def test_a_member_whose_folder_is_removed_after_a_build_keeps_its_built_line(self) -> None:
        """PH-10's archive closed and PH-7's record, kept apart and running, are built; then both folders go. The next
        build keeps each line as the last one drew it: the closed one final with no marks, the other stale since that
        build."""
        self.closed(self.archives["PH-10"])
        self.program_view()
        first = self.document()
        built = {line["row"]: line for line in first["lines"]}
        self.assertEqual((built[9]["state"], built[7]["state"]), ("Closed", "Idle"))
        aside = self.fx.tmp / "aside"
        aside.mkdir(exist_ok=True)
        for name, folder in (("PH-10", self.archives["PH-10"]), ("PH-7", self.records["PH-7"])):
            moved = aside / name
            shutil.move(str(folder), str(moved))
            self.addCleanup(shutil.move, str(moved), str(folder))
        self.program_view()
        doc = self.document()
        lines = {line["row"]: line for line in doc["lines"]}
        self.assertEqual((lines[9]["state"], lines[9]["found"], lines[9]["stops"], lines[9]["marks"]),
                         ("Closed", built[9]["found"], built[9]["stops"], []))
        self.assertEqual((lines[7]["state"], lines[7]["found"], lines[7]["stops"], lines[7]["marks"]),
                         ("Idle", built[7]["found"], built[7]["stops"], [{"kind": "stale", "since": first["updated"]}]))
        # PH-8, whose record still reads, is read afresh as before.
        self.assertEqual(lines[8]["state"], "Needs you")

    def test_a_snapshot_that_fails_keeps_the_last_one_and_the_program_still_builds(self) -> None:
        self.closed(self.archives["PH-10"])
        self.answer([ship("PH-10", "merged", "dev-alt-8")])
        self.program_view()
        kept = self.forge().read_text()
        self.answer(None)
        out = self.program_view()
        self.assertEqual(out.count("program-view: warning: the program's forge snapshot failed (1): snapshot: the "
                                   "forge answered 503; kept the last forge.json\n"), 1, out)
        self.assertEqual(self.forge().read_text(), kept)
        lines = {line["row"]: line for line in self.document()["lines"]}
        self.assertEqual(lines[9]["state"], "In QA")  # read from the kept snapshot
        # An answer that is no JSON object is kept out the same way.
        self.answer(None, raw="[]\n")
        out = self.program_view()
        self.assertEqual(out.count("program-view: warning: the program's forge snapshot answered with something "
                                   "other than a JSON object; kept the last forge.json\n"), 1, out)
        self.assertEqual(self.forge().read_text(), kept)

    def test_the_hubs_cut_says_a_failed_snapshot_on_stderr_and_prints_only_its_cut(self) -> None:
        """`program-cut` with the program's forge snapshot due and failing: it says so on stderr, which the hub's
        watcher keeps in hosted-hub.log, and its stdout is the cut alone."""
        views = self.fx.main / ".agents/delivery-views.json"
        before = views.read_bytes() if views.exists() else None
        self.addCleanup(lambda: views.write_bytes(before) if before is not None else views.unlink(missing_ok=True))
        views.write_text(json.dumps(publisher_fixtures.CFG))
        self.closed(self.archives["PH-10"])
        self.answer([ship("PH-10", "merged", "dev-alt-8")])
        self.program_view()
        self.answer(None)
        # The kept snapshot is older than the watcher's interval, so this pass takes another.
        stale = time.time() - 600
        os.utime(self.forge(), (stale, stale))
        done = subprocess.run([sys.executable, "-B", str(self.fx.tool), "program-cut", "--plan", self.PLAN],
                              cwd=self.fx.main, env=self.fx.env, text=True, capture_output=True, timeout=300)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("program-cut: the program's forge snapshot failed (1): snapshot: the forge answered 503; kept "
                      "the last forge.json\n", done.stderr)
        cut = json.loads(done.stdout)
        self.assertEqual(cut["schemaVersion"], "hosted-program-snapshot/1")
        self.assertEqual(done.stdout, json.dumps(cut, separators=(",", ":")) + "\n")

    def test_the_first_build_reads_the_last_snapshot_so_the_program_never_loses_its_releases(self) -> None:
        self.closed(self.archives["PH-10"])
        self.answer([ship("PH-10", "merged", "dev-alt-8")])
        self.program_view()
        out = self.program_view()
        # The document the snapshot read already carried PH-10's release, from the last forge.json, and nothing was
        # rewritten on this second run.
        seen = json.loads((self.fx.tmp / "forge-program-seen.json").read_text())
        self.assertEqual({line["row"]: line["release"] for line in seen["lines"]}[9],
                         {"state": "In QA", "branch": "dev-alt-8", "waiting": False})
        self.assertIn("; unchanged ", out)

    def test_a_forge_snapshot_that_is_neither_github_nor_bitbucket_is_not_run(self) -> None:
        self.closed(self.archives["PH-10"])
        self.answer([ship("PH-10", "merged", "dev-alt-8")])
        binding = self.fx.main / ".agents/orchestration.json"
        before = binding.read_text()
        self.addCleanup(binding.write_text, before)
        binding.write_text(json.dumps(program_binding("github")) + "\n")
        asked = self.asked.read_text() if self.asked.exists() else ""
        self.program_view()
        self.assertEqual(json.loads(self.asked.read_text()[len(asked):].splitlines()[0])[:2], ["--kind", "github"])
        self.assertEqual({line["row"]: line["state"] for line in self.document()["lines"]}[9], "In QA")
        # A binding that names delivery-views' snapshot.py by the installed generation's path runs this generation's
        # own: the real snapshot, which here has no token to read the forge with.
        real = program_binding("github")
        real["state"]["forgeSnapshot"]["argv"][2] = ".agent-skills/current/skills/delivery-views/scripts/snapshot.py"
        real["state"]["forgeSnapshot"]["argv"][5:9] = ["--owner", "o", "--repo", "r"]
        binding.write_text(json.dumps(real) + "\n")
        out = self.program_view()
        self.assertIn("program-view: warning: the program's forge snapshot failed (1): snapshot: ", out)
        for kind in ("jira", None):
            with self.subTest(kind=kind):
                binding.write_text(json.dumps(program_binding(kind) if kind else {"state": {}}) + "\n")
                self.forge().unlink(missing_ok=True)
                asked = self.asked.read_text() if self.asked.exists() else ""
                out = self.program_view()
                said = ("the binding's forge snapshot is --kind jira, not github or bitbucket" if kind else
                        "the binding declares no state.forgeSnapshot")
                self.assertIn(f"program-view: warning: {said}, so no line reads a release state\n", out)
                self.assertEqual(self.asked.read_text() if self.asked.exists() else "", asked)
                self.assertFalse(self.forge().exists())
                lines = {line["row"]: line for line in self.document()["lines"]}
                self.assertEqual((lines[9]["state"], lines[9]["release"]), ("Closed", None))

    def test_the_hub_reads_cards_on_its_own_remote_and_a_member_repositorys_and_a_preview_by_its_plan_path(self):
        """A program of four: PH-21's plan is in a lead's worktree, with its preview in the main checkout; PH-22 runs on
        another machine, known by its card on the hub's own remote; PH-23 is planned in another repository, whose card
        the hub fetches from that repository's remote, derived from its own, and matches by the plan its row's forge
        link names; PH-24 is planned here under the same slug. One program-view reads them all."""
        flow, fx = HostedMemberTests.load(), self.fx
        page = lambda mark: "https://127.0.0.1:9/d/" + mark * 64  # refused at once: the card's own facts stand
        folder = fx.main / "docs/plans/cards"
        folder.mkdir()
        hub = fx.main.resolve() / ".orchestration/program/cards"
        preview = fx.main / ".orchestration/plan-preview/cards-local"
        # The member repository's owner is the one its row's forge link names, not the hub's: its remote is the hub's
        # with that owner and name, in the same scheme.
        partner = f"partner-{fx.tmp.name}"
        billing = fx.tmp.parent / partner / "billing.git"
        self.addCleanup(shutil.rmtree, folder, True)
        self.addCleanup(shutil.rmtree, hub, True)
        self.addCleanup(shutil.rmtree, preview, True)
        self.addCleanup(shutil.rmtree, billing.parent, True)
        (folder / "plan.md").write_text(
            "# Cards\n\n## Epics\n\n| # | Epic | Scope | Depends on |\n| --- | --- | --- | --- |\n"
            "| 1 | [PH-21](PH-21-local.md): Planned in a lead's worktree | a | none |\n"
            "| 2 | [PH-22](PH-22-carded.md): Running on another machine | b | none |\n"
            f"| 3 | [PH-23](https://github.com/{partner}/billing/blob/main/docs/plans/billing.md): Billing | c | "
            "none |\n"
            "| 4 | [PH-24](PH-24-same.md): Planned here under the same slug | d | none |\n")
        preview.mkdir(parents=True)
        (preview / "preview.json").write_text(json.dumps({"slug": "cards-local", "plan": "docs/plans/cards/PH-21-local.md"}))
        billing.parent.mkdir()
        sh("git", "init", "-q", "--bare", billing)
        quieten(billing)
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

        def card(remote: Path, ref: str, **given) -> str:
            value = {"spec": "member-card/1", "program": None, "slug": "same-slug", "at": stamp, **given}
            commit = flow.card_commit(remote, value, None)
            sh("git", "-C", remote, "update-ref", ref, commit)
            return commit
        card(fx.origin, "refs/agent-skills/cards/key/PH-22", key="PH-22", plan="docs/plans/cards/PH-22-carded.md",
             slug="cards-carded", phase="running", page=page("a"), stops=[1, 3], program="docs/plans/cards/plan.md")
        own = card(fx.origin, "refs/agent-skills/cards/plan/same-slug", key=None,
                   plan="docs/plans/cards/PH-24-same.md", phase="planning", page=page("b"))
        card(billing, "refs/agent-skills/cards/plan/same-slug", key=None, plan="docs/plans/billing.md",
             phase="planning", page=page("c"))
        self.addCleanup(lambda: [sh("git", "-C", fx.origin, "update-ref", "-d", ref) for ref in (
            "refs/agent-skills/cards/key/PH-22", "refs/agent-skills/cards/plan/same-slug")])
        out = self.program_view("docs/plans/cards/plan.md")
        doc = json.loads((hub / "program.json").read_text())
        # PH-22's card is read as a claim and again for its row: its page unread both times is said once.
        said = "PH-22's hosted page couldn't be read (it couldn't be reached), so its line stands on its card"
        self.assertEqual((out.count(f"program-view: warning: {said}\n"), doc["program"]["membership"]["problems"]),
                         (1, []))
        lines = {line["row"]: line for line in doc["lines"]}
        self.assertEqual({row: (line["state"], line["found"].get("source"), line["found"].get("page"))
                          for row, line in lines.items()}, {
            1: ("Planning", "preview", None), 2: ("Idle", "card", page("a")), 3: ("Planning", "card", page("c")),
            4: ("Planning", "card", page("b"))})
        self.assertEqual((lines[1]["found"]["path"], lines[2]["stops"]), (str(preview.resolve()), [1, 3]))
        self.assertEqual(json.loads((hub / "members/PH-22/card.json").read_text())["key"], "PH-22")
        # The member repository's cards were fetched beside the hub's own, never over them.
        owner = partner
        self.assertEqual(sh("git", "-C", fx.main, "rev-parse", "refs/agent-skills/cards/plan/same-slug").stdout.strip(), own)
        self.assertTrue(sh("git", "-C", fx.main, "rev-parse",
                           f"refs/agent-skills-peers/cards/{owner}/billing/plan/same-slug").stdout.strip())
        # A card claiming no program is read for its row alone: its page unread is said all the same, once.
        card(fx.origin, "refs/agent-skills/cards/key/PH-22", key="PH-22", plan="docs/plans/cards/PH-22-carded.md",
             slug="cards-carded", phase="running", page=page("a"), stops=[1, 3])
        self.assertEqual(self.program_view("docs/plans/cards/plan.md").count(f"program-view: warning: {said}\n"), 1)
        # A card the own member writes next builds on its own ref's tip.
        c = types.SimpleNamespace(root=fx.main, remote="origin", release=ROOT)
        said = flow.publish_card(c, {"spec": "member-card/1", "key": None, "plan": "docs/plans/cards/PH-24-same.md",
                                     "program": None, "slug": "same-slug", "phase": "planning", "page": page("d"),
                                     "at": stamp}, fx.tmp / "kept-card.json")
        self.assertEqual(said, "member card: refs/agent-skills/cards/plan/same-slug is planning")
        self.assertEqual(sh("git", "-C", fx.origin, "rev-parse", "refs/agent-skills/cards/plan/same-slug^").stdout.strip(), own)
        # A card deleted on the member repository's remote goes from the hub's peers refs too: it reads no longer.
        sh("git", "-C", billing, "update-ref", "-d", "refs/agent-skills/cards/plan/same-slug")
        self.program_view("docs/plans/cards/plan.md")
        self.assertNotEqual(subprocess.run(["git", "-C", fx.main, "rev-parse", "--verify", "--quiet",
                                            f"refs/agent-skills-peers/cards/{owner}/billing/plan/same-slug"],
                                           capture_output=True).returncode, 0)
        row = {line["row"]: line for line in json.loads((hub / "program.json").read_text())["lines"]}[3]
        self.assertEqual((row["state"], row["found"]["source"]), ("Planning", "plan"))

    def test_a_member_closed_on_another_machine_reads_closed_from_its_card_and_stays_once_its_card_goes(self):
        """A program of two, closed on another machine: a second clone of the origin, with its own work folder, archive
        folder and HOME, closes PH-31 and PH-32 through `hub_after` with cards on. This clone holds no record or archive
        of PH-31, and a record of PH-32 still running: the hub reads both Closed, then PH-31 Ended for a close with a
        finish line unmet. Each card the origin holds names no machine, home or absolute path: its archive by a locator
        only that clone's own map resolves. Once PH-31's card is deleted on the origin, the hub keeps its line, naming
        the locator."""
        flow, fx = HostedMemberTests.load(), self.fx
        folder = fx.main / "docs/plans/far"
        hub = fx.main.resolve() / ".orchestration/program/far"
        far = fx.tmp / "far-machine"
        running = fx.main.resolve() / ".orchestration/deliveries/PH-32/.orchestration/state"
        for path in (folder, hub, far, running.parents[1]):
            self.addCleanup(shutil.rmtree, path, True)
        folder.mkdir()
        (folder / "plan.md").write_text(
            "# Far\n\n## Epics\n\n| # | Epic | Scope | Depends on |\n| --- | --- | --- | --- |\n"
            "| 1 | [PH-31](PH-31-far.md): Closed elsewhere | a | none |\n"
            "| 2 | [PH-32](PH-32-handed.md): Handed on, then closed elsewhere | b | none |\n")
        running.mkdir(parents=True)
        (running / "state.json").write_text("{}\n")
        (running / "journal.jsonl").write_text(json.dumps({"kind": "lane.assigned", "at": "2026-12-01T00:00:00Z"}) + "\n")
        sh("git", "clone", "-q", fx.origin, far / "clone")
        quieten(far / "clone")
        for key, name in (("PH-31", "far"), ("PH-32", "handed")):
            plan = far / "clone/docs/plans/far" / f"{key}-{name}.md"
            plan.parent.mkdir(parents=True, exist_ok=True)
            plan.write_text(MEMBER.format(slug=f"far-{name}", title=key))
            archive = far / "archive" / key / "latest/state"
            archive.mkdir(parents=True)
            (archive / "state.json").write_text("{}\n")
        self.addCleanup(lambda: [sh("git", "-C", fx.origin, "update-ref", "-d", f"refs/agent-skills/cards/key/{key}")
                                 for key in ("PH-32",)])

        def close(key: str, name: str, met: bool = True) -> None:
            archive = far / "archive" / key / "latest/state"
            (archive / "state.json").write_text(json.dumps({"finish": [{"id": "a", "met": met}]}))
            (archive / "journal.jsonl").write_text(json.dumps({"kind": "delivery.closed", "at": "2026-12-01T00:00:00Z"}))
            c = types.SimpleNamespace(delivery=key, plan=Path(f"docs/plans/far/{key}-{name}.md"), root=far / "clone",
                                      main=far / "clone", state=far / "work" / key, release=ROOT, remote="origin",
                                      flow_raw={"program": {"cards": True}}, flow_log=far / "work/logs")
            with unittest.mock.patch.object(flow, "cfg", return_value=c), \
                    unittest.mock.patch.object(flow, "program_record", return_value=None), \
                    unittest.mock.patch.object(flow, "program_archive", return_value=archive), \
                    unittest.mock.patch.object(flow, "program_plan_of", return_value=None), \
                    unittest.mock.patch.object(flow, "kick_hub", return_value=None), \
                    unittest.mock.patch.object(flow, "hubs_registered", return_value=False), \
                    unittest.mock.patch.object(flow.socket, "gethostname", return_value="far-machine"), \
                    unittest.mock.patch.dict(os.environ, {"HOME": str(far / "home"),
                                                          "XDG_STATE_HOME": str(far / "state")}), \
                    unittest.mock.patch("sys.stdout", io.StringIO()) as said:
                flow.hub_after(types.SimpleNamespace(command="lead-close"))
            self.assertIn(f"refs/agent-skills/cards/key/{key} is {'closed' if met else 'ended'}", said.getvalue())
            card = json.loads(sh("git", "-C", fx.origin, "show",
                                 f"refs/agent-skills/cards/key/{key}:card.json").stdout)
            published = json.dumps(card)
            for private in ("far-machine", socket.gethostname(), str(far), str(Path.home()), str(fx.tmp)):
                self.assertNotIn(private, published)

            def strings(value):
                if isinstance(value, dict):
                    return [text for item in value.values() for text in strings(item)]
                return [text for item in value for text in strings(item)] if isinstance(value, list) else [value]
            self.assertEqual([text for text in strings(card) if isinstance(text, str) and (
                text.startswith(("/", "~", "\\")) or re.match(r"^[A-Za-z]:[\\/]", text))], [])
            # Only this clone's own map, outside any card, resolves the locator to the archive.
            mapped = json.loads((far / "state/agent-skills/archive-locators.json").read_text())
            self.assertEqual(mapped[card["archive"]["locator"]]["path"], str(archive))
            locators[key] = card["archive"]["locator"]

        locators: dict[str, str] = {}

        def lines() -> tuple[dict, dict]:
            self.program_view("docs/plans/far/plan.md")
            doc = json.loads((hub / "program.json").read_text())
            return {line["key"]: line for line in doc["lines"]}, doc
        close("PH-31", "far")
        close("PH-32", "handed")
        drawn, _ = lines()
        self.assertEqual({key: (line["state"], line["found"]["source"], line["marks"]) for key, line in drawn.items()},
                         {"PH-31": ("Closed", "card", []), "PH-32": ("Closed", "card", [])})
        first = locators["PH-31"]
        close("PH-31", "far", met=False)
        self.assertEqual(locators["PH-31"], first)  # a second close of one archive names it by the same locator
        drawn, _ = lines()
        self.assertEqual(drawn["PH-31"]["state"], "Ended")
        # PH-31's card is deleted on the origin: the hub keeps the line it last built, and names its archive's locator.
        sh("git", "-C", fx.origin, "update-ref", "-d", "refs/agent-skills/cards/key/PH-31")
        drawn, doc = lines()
        self.assertEqual((drawn["PH-31"]["state"], drawn["PH-31"]["found"]["source"]), ("Ended", "card"))
        self.assertIn(f"row 1: PH-31's card can't be read now, so its line is kept as last built; its archive is "
                      f"locator {first}, which the machine it closed on maps to its folder", doc["warnings"])

    def test_with_plans_home_set_the_hub_reads_its_plans_from_their_home_and_without_it_from_the_tree(self) -> None:
        """With `plans.home`, the program plan, its folder's other plans and each member's plan and review record are
        read from `origin/main`'s tip, under `integration` a member's from its integration branch's tip; without it,
        from the working tree."""
        fx, main = self.fx, self.fx.main
        tip = sh("git", "rev-parse", "origin/main", cwd=main).stdout.strip()
        sh("git", "push", "-q", "origin", "HEAD:main", cwd=main)
        self.addCleanup(sh, "git", "update-ref", "refs/remotes/origin/main", tip, cwd=main)
        self.addCleanup(sh, "git", "push", "-q", "--force", "origin", f"{tip}:main", cwd=main)
        config, plan = main / ".agents/run-delivery.json", main / self.PLAN
        review, sibling = main / "docs/plans/hub/PH-4-ready.review.json", main / "docs/plans/hub/other.md"
        kept = {path: path.read_bytes() for path in (config, plan, review)}
        self.addCleanup(lambda: [path.write_bytes(data) for path, data in kept.items()])
        self.addCleanup(sibling.unlink, missing_ok=True)
        # The working tree differs from origin/main's: row 4's title, PH-4's review record gone, and a second program
        # plan naming PH-4, which refuses any build that reads it.
        plan.write_text(kept[plan].decode().replace("[PH-4](PH-4-ready.md): Ready |", "[PH-4](PH-4-ready.md): Here |"))
        review.unlink()
        sibling.write_text(PROGRAM.format(slug="other").replace("# A hub of epics", "# Another hub"))
        settings = json.loads(kept[config])

        def lines(home: str | None) -> dict[int, dict]:
            config.write_text(json.dumps({**settings, **({"plans": {"home": home}} if home else {})}, indent=2) + "\n")
            self.program_view()
            return {line["row"]: line for line in self.document()["lines"]}
        drawn = lines("default")
        self.assertEqual((drawn[4]["title"], drawn[4]["reviewAligned"]), ("Ready", True))
        self.assertTrue(drawn[1]["planFile"])
        self.assertFalse(drawn[1]["reviewAligned"])
        # Under integration, PH-1's plan and review record are read from the branch its record names, which alone
        # holds an aligned review, not from integration-PH-1; PH-4, with no integration branch, from origin/main.
        self.pushed("lifecycle-PH-1", {"docs/plans/hub/PH-1-live.review.json": json.dumps({
            "schemaVersion": "plan-review-evidence/1", "outcome": "unanimous-alignment"}) + "\n"})
        state = self.record / "state.json"
        self.addCleanup(state.write_bytes, state.read_bytes())
        state.write_text(json.dumps({**json.loads(state.read_text()),
                                     "meta": {"integration": {"base": "lifecycle-PH-1"}}}))
        drawn = lines("integration")
        self.assertEqual((drawn[1]["planFile"], drawn[1]["reviewAligned"], drawn[4]["title"],
                          drawn[4]["reviewAligned"]), (True, True, "Ready", True))
        # Without the key, the working tree, as before: the second program plan there refuses the build.
        config.write_text(kept[config].decode())
        out = self.program_view(code=2)
        self.assertIn("PH-1 is also a member of docs/plans/hub/other.md", out)
        sibling.unlink()
        drawn = {line["row"]: line for line in (self.program_view(), self.document())[1]["lines"]}
        self.assertEqual((drawn[4]["title"], drawn[4]["reviewAligned"]), ("Here", False))

    def test_with_plans_home_set_a_members_slug_and_plan_revision_are_read_where_the_hub_read_its_plan(self) -> None:
        """A member's slug and plan-only revision come from the source the hub read its plan from: PH-4's review slug
        changed on origin/main alone is what current_members reports, with origin/main's commit; under `integration`,
        from its integration branch's tip; and a plan that source lacks makes the membership incomplete."""
        main, config = self.fx.main, self.fx.main / ".agents/run-delivery.json"
        tip = sh("git", "rev-parse", "origin/main", cwd=main).stdout.strip()
        sh("git", "push", "-q", "origin", "HEAD:main", cwd=main)
        self.addCleanup(sh, "git", "update-ref", "refs/remotes/origin/main", tip, cwd=main)
        self.addCleanup(sh, "git", "push", "-q", "--force", "origin", f"{tip}:main", cwd=main)
        settings = json.loads(config.read_bytes())
        self.addCleanup(config.write_bytes, config.read_bytes())
        ready = "docs/plans/hub/PH-4-ready.md"

        def ph4(home: str) -> tuple:
            config.write_text(json.dumps({**settings, "plans": {"home": home}}, indent=2) + "\n")
            read = self.model.current_members(main, self.PLAN)
            member = next(member for member in read["members"] if member["key"] == "PH-4")
            return member["slug"], member["revision"], [problem for problem in read["problems"]
                                                         if problem.get("key") == "PH-4"]

        def complete(home: str) -> tuple:
            """program-members' own completeness, with the hub's membership taken as complete: this fixture's is
            not, for reasons of its own, so only a plan the member's source lacks can make it incomplete here."""
            config.write_text(json.dumps({**settings, "plans": {"home": home}}, indent=2) + "\n")
            flow = HostedMemberTests.load()
            real = flow.build_program_view

            def build(*args, **kwargs):
                doc, where, wrote = real(*args, **kwargs)
                doc["program"]["membership"].update(complete=True, problems=[])
                return doc, where, wrote
            with unittest.mock.patch.object(flow, "build_program_view", build), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                flow.program_members_command(types.SimpleNamespace(plan=str(main / self.PLAN)))
            built = json.loads(out.getvalue())
            return built["complete"], [problem["key"] for problem in built["problems"]]
        planned = sh("git", "log", "-1", "--format=%H", "--", ready, cwd=main).stdout.strip()
        self.assertEqual(ph4("default"), ("hub-ready", planned, []))
        self.pushed("main", {ready: MEMBER.format(slug="hub-new", title="Ready") + "One more line.\n"})
        self.program_view()
        home = sh("git", "rev-parse", "origin/main", cwd=main).stdout.strip()
        self.assertEqual(ph4("default"), ("hub-new", home, []))
        self.assertEqual((main / ready).read_text(), MEMBER.format(slug="hub-ready", title="Ready"))
        # Under integration, PH-4's plan is read from the home's tip while the remote has no integration-PH-4, and
        # from integration-PH-4 once it has.
        self.assertEqual(ph4("integration"), ("hub-new", home, []))
        self.pushed("integration-PH-4", {ready: MEMBER.format(slug="hub-branch", title="Ready")})
        # The commit pushed, read in the clone that pushed it: main sees the branch only once ph4 fetches.
        branch = sh("git", "rev-parse", "HEAD", cwd=self.fx.tmp / "pusher").stdout.strip()
        self.assertEqual(ph4("integration"), ("hub-branch", branch, []))
        # A branch that lacks the plan can't give its slug or revision: the membership is incomplete, saying where.
        other = self.fx.tmp / "pusher"
        sh("git", "rm", "-q", ready, cwd=other)
        commit(other, "integration-PH-4: without its plan")
        sh("git", "push", "-q", "--force", "origin", "HEAD:refs/heads/integration-PH-4", cwd=other)
        slug, revision, problems = ph4("integration")
        self.assertEqual(len(problems), 1, problems)
        self.assertIn(f"origin/integration-PH-4:{ready} can't be read", problems[0]["cause"])
        # program-members' own completeness: complete with every member's plan on the home, and incomplete, naming
        # PH-4, once its plan is gone from there.
        self.assertEqual(complete("default"), (True, []))
        sh("git", "fetch", "-q", "origin", cwd=other)
        sh("git", "checkout", "-q", "--detach", "origin/main", cwd=other)
        sh("git", "rm", "-q", ready, cwd=other)
        commit(other, "main: without PH-4's plan")
        sh("git", "push", "-q", "origin", "HEAD:main", cwd=other)
        self.assertEqual(complete("default"), (False, ["PH-4"]))

    def pushed(self, branch: str, files: dict[str, str]) -> None:
        """Push `files`, on origin/main's tip, to origin's `branch` from another clone, and put origin and the main
        checkout's view of it back once the test ends."""
        other, main = self.fx.tmp / "pusher", self.fx.main
        sh("git", "fetch", "-q", "origin", cwd=other)
        sh("git", "checkout", "-q", "--detach", "origin/main", cwd=other)
        for name, text in files.items():
            (other / name).parent.mkdir(parents=True, exist_ok=True)
            (other / name).write_text(text)
        commit(other, f"{branch}: its own plans")
        before = sh("git", "rev-parse", "--verify", "--quiet", f"origin/{branch}", cwd=other, check=False).stdout.strip()
        sh("git", "push", "-q", "--force", "origin", f"HEAD:refs/heads/{branch}", cwd=other)
        if before:
            self.addCleanup(sh, "git", "update-ref", f"refs/remotes/origin/{branch}", before, cwd=main)
            self.addCleanup(sh, "git", "push", "-q", "--force", "origin", f"{before}:refs/heads/{branch}", cwd=main)
        else:
            self.addCleanup(subprocess.run, ["git", "update-ref", "-d", f"refs/remotes/origin/{branch}"], cwd=main,
                            capture_output=True)
            self.addCleanup(sh, "git", "push", "-q", "origin", "--delete", branch, cwd=main)

    def test_with_plans_home_set_a_hub_is_judged_held_by_its_plan_at_the_home_though_the_tree_lacks_it(self) -> None:
        """The plan holding a hub is read from the home: gone from the working tree but still on origin/main, it still
        holds its hub, and another program plan of the same folder name is refused."""
        table = ("# Homed {n}\n\n## Epics\n\n| # | Epic | Scope | Depends on |\n| --- | --- | --- | --- |\n"
                 "| 1 | Unnamed | s | none |\n")
        first, second = "docs/first/homed/plan.md", "docs/second/homed/plan.md"
        self.pushed("main", {first: table.format(n=1), second: table.format(n=2)})
        config = self.fx.main / ".agents/run-delivery.json"
        self.addCleanup(config.write_bytes, config.read_bytes())
        config.write_text(json.dumps({**json.loads(config.read_text()), "plans": {"home": "default"}}, indent=2) + "\n")
        for plan, n in ((first, 1), (second, 2)):
            (self.fx.main / plan).parent.mkdir(parents=True)
            (self.fx.main / plan).write_text(table.format(n=n))
        self.addCleanup(shutil.rmtree, self.fx.main / "docs/second")
        self.addCleanup(shutil.rmtree, self.fx.main.resolve() / ".orchestration/program/homed", ignore_errors=True)
        self.program_view(first)
        shutil.rmtree(self.fx.main / "docs/first")
        self.assertIn(f"is the hub of {first}, and {second} would take its place", self.program_view(second, code=2))

    def test_with_plans_home_set_and_the_remotes_head_unknown_program_view_is_refused(self) -> None:
        """A home names the remote's default branch; with origin/HEAD unset here it is refused, never read from the
        binding's base."""
        main, config = self.fx.main, self.fx.main / ".agents/run-delivery.json"
        head = sh("git", "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD", cwd=main, check=False).stdout.strip()
        # A newer git's fetch makes origin/HEAD again unless told not to, as a remote added by hand may be.
        sh("git", "config", "remote.origin.followRemoteHEAD", "never", cwd=main)
        self.addCleanup(sh, "git", "config", "--unset", "remote.origin.followRemoteHEAD", cwd=main)
        if head:
            sh("git", "symbolic-ref", "--delete", "refs/remotes/origin/HEAD", cwd=main)
            self.addCleanup(sh, "git", "symbolic-ref", "refs/remotes/origin/HEAD", head, cwd=main)
        self.addCleanup(config.write_bytes, config.read_bytes())
        config.write_text(json.dumps({**json.loads(config.read_text()), "plans": {"home": "default"}}, indent=2) + "\n")
        self.assertIn("plans.home is default, but origin's default branch isn't known here; run git remote set-head "
                      "origin --auto", self.program_view(code=2))

    def test_program_view_prints_the_local_hubs_address_or_the_command_that_starts_its_server(self) -> None:
        out = self.program_view()
        self.assertIn("program-view: no live server runs for this repository; start one, and the hub is at "
                      "/program/hub/ there: python3 -B ", out)
        self.assertIn("render_state.py live --dir .orchestration/state --binding .agents/orchestration.json "
                      "--if-absent\n", out)
        empty = self.fx.tmp / "hub-server"
        empty.mkdir(exist_ok=True)
        server = subprocess.Popen([sys.executable, "-B", str(self.fx.release / "skills/orchestrate-work/scripts/"
                                   "render_state.py"), "live", "--dir", str(empty), "--repo", str(self.fx.main)],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
        self.addCleanup(server.stdout.close)
        self.addCleanup(lambda: server.poll() is None and (os.killpg(server.pid, signal.SIGTERM), server.wait(10)))
        address = json.loads(server.stdout.readline())["live"]
        self.assertIn(f"program-view: local hub: http://{address}/program/hub/\n", self.program_view())

    def test_the_local_hub_named_is_a_standing_servers_before_a_previews(self) -> None:
        flow = HostedMemberTests.load()
        c, plan = flow.program_config(str(self.fx.main / self.PLAN))
        entries = [{"host": "127.0.0.1", "port": 1, "preview": True, "liveRuns": True},
                   {"host": "127.0.0.1", "port": 2, "liveRuns": False}, {"host": "127.0.0.1", "port": 3, "liveRuns": True}]
        served = types.SimpleNamespace(verified_entries=lambda common: entries, _common_directory=lambda main: main,
                                 _address=lambda host, port: f"{host}:{port}")
        with unittest.mock.patch.dict(sys.modules, {"render_state": served}), \
                unittest.mock.patch.object(sys, "path", list(sys.path)):
            self.assertEqual(flow.program_local_hub(c, plan), "local hub: http://127.0.0.1:3/program/hub/")

    def test_a_plan_with_no_epics_table_is_refused(self) -> None:
        out = self.program_view("docs/plans/hub/PH-4-ready.md", code=2)
        self.assertIn("has no Epics table, so it is no program plan", out)
        out = self.program_view("docs/plans/hub/missing.md", code=2)
        self.assertIn("no program plan at", out)

    def ready_push(self, branch: str, *commits: dict[str, str], onto: str = "main",
                   subject: str | None = None) -> None:
        """Push to origin's `branch` one commit per mapping of files, on origin's `onto` as it is now, from another
        clone, and put origin and the main checkout's view of `branch` back once the test ends."""
        other, main = self.fx.tmp / "pusher", self.fx.main
        sh("git", "fetch", "-q", "origin", cwd=other)
        before = sh("git", "rev-parse", "--verify", "--quiet", f"origin/{branch}", cwd=other, check=False).stdout.strip()
        sh("git", "checkout", "-q", "--detach", f"origin/{onto}", cwd=other)
        for n, files in enumerate(commits):
            for name, text in files.items():
                (other / name).parent.mkdir(parents=True, exist_ok=True)
                (other / name).write_text(text)
            commit(other, subject or f"{branch}: change {n + 1}")
        sh("git", "push", "-q", "--force", "origin", f"HEAD:refs/heads/{branch}", cwd=other)
        if before:
            self.addCleanup(sh, "git", "fetch", "-q", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}",
                            cwd=main)
            self.addCleanup(sh, "git", "push", "-q", "--force", "origin", f"{before}:refs/heads/{branch}", cwd=other)

    def ready_setup(self, builds: list[dict], health: list[str], home: str | None = None,
                    prepare: list[list[str]] | None = None) -> Path:
        """Declare `program.builds` and the binding's `fullHealth` for this test, and `plans.home` and the binding's
        prepare steps when given; returns the file each build and the suite append a line to when they run."""
        main, ran = self.fx.main, self.fx.tmp / f"ran-{self.id().rsplit('.', 1)[-1]}.log"
        config, binding = main / ".agents/run-delivery.json", main / ".agents/orchestration.json"
        for path in (config, binding):
            self.addCleanup(path.write_bytes, path.read_bytes())
        hub = main.resolve() / ".orchestration/program/hub"
        self.addCleanup(lambda: [(hub / name).unlink(missing_ok=True) for name in ("ready.json",)])
        self.addCleanup(shutil.rmtree, hub / "ready-logs", ignore_errors=True)
        if home:  # the hub reads its plans from origin/main's tip, so it must hold them
            tip = sh("git", "rev-parse", "origin/main", cwd=main).stdout.strip()
            sh("git", "push", "-q", "origin", "HEAD:main", cwd=main)
            self.addCleanup(sh, "git", "update-ref", "refs/remotes/origin/main", tip, cwd=main)
            self.addCleanup(sh, "git", "push", "-q", "--force", "origin", f"{tip}:main", cwd=main)
        settings = json.loads(config.read_text())
        builds = [{**build, "timeoutSeconds": 60} for build in builds]
        config.write_text(json.dumps({**settings, "program": {"builds": builds},
                                      **({"plans": {"home": home}} if home else {})}, indent=2) + "\n")
        binding.write_text(json.dumps({**json.loads(binding.read_text()), "fullHealth": health,
                                       **({"prepare": prepare} if prepare else {})}, indent=2) + "\n")
        return ran

    def ready(self, *argv: str, code: int) -> tuple[str, dict, dict]:
        """program-ready on the hub's plan: what it printed, its ready.json and the hub's program.ready."""
        done, out = self.fx.flow("program-ready", "--plan", self.PLAN, *argv, cwd=self.fx.main)
        self.assertEqual(done, code, out)
        record = json.loads((self.fx.main.resolve() / ".orchestration/program/hub/ready.json").read_text())
        return out, record, self.document()["program"]["ready"]

    def test_program_ready_on_a_base_behind_with_a_conflict_lists_it_and_runs_no_build_or_suite(self) -> None:
        ran = self.fx.tmp / "ran-behind.log"
        self.ready_setup([{"id": "compile", "argv": ["sh", "-c", f"echo build >> {ran}"]}], ["sh", "-c", f"echo suite >> {ran}"])
        self.ready_push("integration-PH-1", {"src/a.txt": "base\n"})
        self.ready_push("main", {"src/a.txt": "main\n"}, {"src/b.txt": "b\n"})
        out, record, ready = self.ready("--base", "integration-PH-1", code=1)
        self.assertEqual((record["spec"], record["base"], record["default"], record["behind"], record["conflicts"],
                          record["builds"], record["suite"]),
                         ("program-ready/1", "integration-PH-1", "main", 2, ["src/a.txt"], [], None))
        self.assertFalse(ran.exists())
        self.assertEqual((ready["state"], ready["base"], ready["behind"], ready["items"]),
                         ("failing", "integration-PH-1", 2, [{"kind": "conflict", "name": "src/a.txt", "why": None}]))
        self.assertIn("integration-PH-1 is 2 commits behind main", out)
        self.assertEqual(list((self.fx.main.resolve() / ".orchestration/program-ready").glob("*")), [])

    def test_program_ready_names_a_failing_build_with_its_last_line_and_still_runs_the_suite(self) -> None:
        ran = self.fx.tmp / "ran-build.log"
        self.ready_setup([{"id": "fine", "argv": ["sh", "-c", f"echo fine in $(basename $PWD) >> {ran}"], "cwd": "src"},
                          {"id": "broken", "argv": ["sh", "-c", "echo first; echo 'error: it broke' >&2; exit 1"]}],
                         ["sh", "-c", f"echo suite >> {ran}"])
        self.ready_push("integration-PH-1", {"src/a.txt": "base\n"})
        self.ready_push("main", {"src/b.txt": "b\n"})
        out, record, ready = self.ready("--base", "integration-PH-1", code=1)
        self.assertEqual(ran.read_text(), "fine in src\nsuite\n")
        self.assertEqual([(build["id"], build["exit"]) for build in record["builds"]], [("fine", 0), ("broken", 1)])
        self.assertEqual(record["suite"]["exit"], 0)
        self.assertEqual((ready["state"], ready["items"]),
                         ("failing", [{"kind": "build", "name": "broken", "why": "error: it broke"}]))
        log = self.fx.main.resolve() / ".orchestration/program/hub" / record["builds"][1]["log"]
        self.assertEqual(log.read_text(), "first\nerror: it broke\n")
        self.assertIn("error: it broke", record["builds"][1]["tail"])

    def test_program_ready_names_the_suite_when_every_build_passes_and_it_fails(self) -> None:
        self.ready_setup([{"id": "fine", "argv": ["sh", "-c", "exit 0"]}], ["sh", "-c", "echo 'suite: 3 failed'; exit 1"])
        self.ready_push("integration-PH-1", {"src/a.txt": "base\n"})
        _, record, ready = self.ready("--base", "integration-PH-1", code=1)
        self.assertEqual(record["suite"]["exit"], 1)
        self.assertEqual((ready["state"], ready["items"]),
                         ("failing", [{"kind": "suite", "name": "fullHealth", "why": "suite: 3 failed"}]))

    def test_a_ready_base_reads_stale_once_either_remote_head_moves(self) -> None:
        self.ready_setup([{"id": "fine", "argv": ["sh", "-c", "exit 0"]}], ["sh", "-c", "exit 0"])
        self.ready_push("integration-PH-1", {"src/a.txt": "base\n"})
        out, record, ready = self.ready("--base", "integration-PH-1", code=0)
        self.assertEqual((ready["state"], ready["items"], record["conflicts"]), ("ready", [], []))
        self.assertIn("program-ready: ready for release", out)
        for branch in ("main", "integration-PH-1"):
            self.ready_push(branch, {f"src/{branch}.txt": "moved\n"}, onto=branch)
            self.program_view()
            self.assertEqual(self.document()["program"]["ready"]["state"], "stale")
            self.ready("--base", "integration-PH-1", code=0)

    def plan_conflict(self, home: str) -> str:
        """program-ready with PH-4's plan, and PH-1's own plan, edited on both the base, by an ordinary commit, and the
        default branch, under `plans.home: home`: both resolve to their home's side and are listed, and the run goes
        on. Returns what the build read of each plan at the merged tree."""
        ran = self.fx.tmp / f"ran-plans-{home}.log"
        ready, own = "docs/plans/hub/PH-4-ready.md", "docs/plans/hub/PH-1-live.md"
        self.ready_setup([{"id": "read", "argv": ["sh", "-c", f"cat {ready} {own} >> {ran}"]}], ["sh", "-c", "exit 0"],
                         home=home)
        self.ready_push("integration-PH-1", {ready: "# Ready, on the base\n", own: "# Live, on the base\n"})
        self.ready_push("main", {ready: "# Ready, at home\n", own: "# Live, at home\n"})
        _, record, drawn = self.ready("--base", "integration-PH-1", code=0)
        self.assertEqual((record["conflicts"], record["resolved"], drawn["state"], drawn["resolved"]),
                         ([], [own, ready], "ready", [own, ready]))
        return ran.read_text()

    def test_program_ready_resolves_plan_conflicts_to_the_default_branch_under_a_default_home(self) -> None:
        self.assertEqual(self.plan_conflict("default"), "# Ready, at home\n# Live, at home\n")

    def test_program_ready_resolves_plan_conflicts_to_the_base_under_an_integration_home(self) -> None:
        self.assertEqual(self.plan_conflict("integration"), "# Ready, on the base\n# Live, on the base\n")

    def test_a_failing_prepare_step_ends_the_run_as_a_build_and_a_later_run_clears_its_log(self) -> None:
        ran = self.fx.tmp / "ran-prepare.log"
        self.ready_setup([{"id": "compile", "argv": ["sh", "-c", f"echo build >> {ran}"]}],
                         ["sh", "-c", f"echo suite >> {ran}"], prepare=[["sh", "-c", "echo 'prep: no venv'; exit 3"]])
        self.ready_push("integration-PH-1", {"src/a.txt": "base\n"})
        _, record, drawn = self.ready("--base", "integration-PH-1", code=1)
        self.assertEqual(([(build["id"], build["exit"]) for build in record["builds"]], record["suite"]),
                         ([("prepare", 3)], None))
        self.assertEqual(drawn["items"], [{"kind": "build", "name": "prepare", "why": "prep: no venv"}])
        self.assertFalse(ran.exists())
        logs = self.fx.main.resolve() / ".orchestration/program/hub/ready-logs"
        self.assertEqual((logs / "prepare.log").read_text(), "prep: no venv\n")
        binding = self.fx.main / ".agents/orchestration.json"
        binding.write_text(json.dumps({**json.loads(binding.read_text()), "prepare": []}, indent=2) + "\n")
        _, _, drawn = self.ready("--base", "integration-PH-1", code=0)
        self.assertEqual((drawn["state"], logs.exists()), ("ready", False))

    def test_program_ready_with_no_base_given_checks_the_one_every_member_shares(self) -> None:
        main, other = self.fx.main, self.fx.tmp / "pusher"
        head = sh("git", "rev-parse", "origin/integration-PH-2", cwd=main).stdout.strip()
        sh("git", "push", "-q", "origin", "--delete", "integration-PH-2", cwd=main)
        sh("git", "update-ref", "-d", "refs/remotes/origin/integration-PH-2", cwd=main)
        self.addCleanup(sh, "git", "fetch", "-q", "origin", "+refs/heads/integration-PH-2:refs/remotes/origin/integration-PH-2",
                        cwd=main)
        self.addCleanup(sh, "git", "push", "-q", "origin", f"{head}:refs/heads/integration-PH-2", cwd=other)
        self.ready_setup([], ["sh", "-c", "exit 0"])
        _, record, _ = self.ready(code=0)
        self.assertEqual(record["base"], "integration-PH-1")

    def test_program_builds_are_refused_unless_each_has_an_id_of_its_own_an_argv_and_a_timeout(self) -> None:
        read = HostedMemberTests.load().read_program_builds
        build = {"id": "web", "argv": ["make"], "timeoutSeconds": 60}
        self.assertEqual(read({"builds": [build, {**build, "id": "api", "cwd": "api"}]}, "x"),
                         ([build, {**build, "id": "api", "cwd": "api"}], []))
        self.assertEqual(read(None, "x"), ([], []))
        self.assertEqual(read({"builds": [build, build]}, "x"), ([], ["x program.builds names web twice"]))
        for bad in ({**build, "timeoutSeconds": "60"}, {**build, "timeoutSeconds": 0}, {**build, "argv": []},
                    {**build, "id": "a b"}, {**build, "cwd": "../up"}, {**build, "cwd": "/abs"}, {**build, "other": 1},
                    {k: v for k, v in build.items() if k != "timeoutSeconds"}):
            with self.subTest(bad=bad):
                self.assertEqual(read({"builds": [bad]}, "x")[0], [])
                self.assertIn("program.builds must be a list of", read({"builds": [bad]}, "x")[1][0])

    def test_program_ready_lists_a_members_own_plan_its_base_amended_as_a_conflict(self) -> None:
        ran = self.fx.tmp / "ran-amended.log"
        self.ready_setup([{"id": "compile", "argv": ["sh", "-c", f"echo build >> {ran}"]}],
                         ["sh", "-c", f"echo suite >> {ran}"], home="default")
        plan, other = "docs/plans/hub/PH-1-live.md", "docs/plans/hub/PH-2-archived.md"
        self.ready_push("integration-PH-1", {plan: "# Live, amended\n"}, subject="PH-1: plan change amend the plan")
        # PH-2's own amendment on PH-1's base is no member's of that base: its plan goes to its home's side.
        self.ready_push("integration-PH-1", {other: "# Archived, amended\n"}, onto="integration-PH-1",
                        subject="PH-2: plan change amend the plan")
        self.ready_push("main", {plan: "# Live, at home\n", other: "# Archived, at home\n"})
        _, record, ready = self.ready("--base", "integration-PH-1", code=1)
        self.assertEqual((record["conflicts"], record["resolved"], record["builds"], record["suite"]),
                         ([plan], [other], [], None))
        self.assertEqual(ready["items"], [{"kind": "conflict", "name": plan, "why": None}])
        self.assertFalse(ran.exists())

    def test_a_program_ready_checkout_its_run_left_is_removed_as_a_suite_checkout_is(self) -> None:
        flow = HostedMemberTests.load()
        c, _ = flow.program_config(str(self.fx.main / self.PLAN))
        folder = flow.ready_folder(c)
        self.assertEqual(folder, self.fx.main.resolve() / ".orchestration/program-ready")
        head = sh("git", "rev-parse", "HEAD", cwd=self.fx.main).stdout.strip()
        ended = subprocess.Popen(["true"])
        ended.wait()
        made = {}
        for name, pid in (("left", ended.pid), ("running", os.getpid())):
            (folder / f"hub-{name}").mkdir(parents=True)
            self.addCleanup(shutil.rmtree, folder / f"hub-{name}", ignore_errors=True)
            made[name] = folder / f"hub-{name}" / "checkout"
            sh("git", "worktree", "add", "--detach", "-q", str(made[name]), head, cwd=self.fx.main)
            self.addCleanup(subprocess.run, ["git", "worktree", "remove", "--force", str(made[name])], cwd=self.fx.main,
                            capture_output=True)
            (folder / f"hub-{name}" / flow.SUITE_OWNER).write_text(json.dumps({"pid": pid, "commit": head}))
        removed, kept = flow.clear_suite_checkouts(c)
        self.assertEqual(removed, [f"removed the program-ready checkout of {head[:12]} that a run left at {made['left']}"])
        self.assertFalse(made["left"].parent.exists())
        self.assertIn(f"its run (pid {os.getpid()}) is still going", kept[str(made["running"])])
        self.assertTrue(made["running"].exists())

    def test_program_ready_with_no_base_given_is_refused_naming_the_members_branches(self) -> None:
        self.ready_setup([], ["sh", "-c", "exit 0"])
        done, out = self.fx.flow("program-ready", "--plan", self.PLAN, cwd=self.fx.main)
        self.assertEqual(done, 2, out)
        self.assertIn("integration-PH-1", out)
        self.assertIn("integration-PH-2", out)
        self.assertIn("--base", out)


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class PreviewWriterMoveTests(unittest.TestCase):
    """`preview_writer_move`: whether plan-view moves a preview record's writer pin, without a fixture repository."""

    @classmethod
    def setUpClass(cls) -> None:
        path = Path(__file__).resolve().parents[1] / "skills/run-delivery/scripts/run_delivery.py"
        previous = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        sys.path.insert(0, str(path.parent))
        try:
            spec = importlib.util.spec_from_file_location("run_delivery_for_writer_moves", path)
            cls.rd = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cls.rd)
        finally:
            sys.path.remove(str(path.parent))
            sys.dont_write_bytecode = previous

    def test_it_moves_an_older_or_missing_pin_only_to_the_applied_running_generation(self) -> None:
        move = self.rd.preview_writer_move
        older = {"releaseId": "an-older-release", "archiveSha256": "a" * 64}
        applied = {"releaseId": "the-applied-release", "archiveSha256": "b" * 64}
        previous = {"releaseId": "a-previous-release", "archiveSha256": "c" * 64}
        # Running the applied generation: an older pin moves from its digest, and an unpinned record from `unpinned`.
        self.assertEqual(move(older, applied, applied), "a" * 64)
        self.assertEqual(move(None, applied, applied), "unpinned")
        # Nothing moves when the pin is already the running generation's.
        self.assertIsNone(move(applied, applied, applied))
        # Nor when the running generation is the receipt's previous, whatever the record holds.
        for pinned in (older, None, applied):
            self.assertIsNone(move(pinned, previous, applied))
        # Nor when the running generation can't be identified, or the receipt names no current one.
        for pinned in (older, None):
            self.assertIsNone(move(pinned, None, applied))
            self.assertIsNone(move(pinned, applied, None))
            self.assertIsNone(move(pinned, None, None))
        # A malformed pin is left for the state tool to refuse.
        self.assertIsNone(move({"releaseId": "no-digest"}, applied, applied))
        self.assertIsNone(move("a" * 64, applied, applied))


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class PlanDecisionTests(unittest.TestCase):
    """How the plan reader turns a plan's decisions section into headed decisions, without a fixture repository."""

    @classmethod
    def setUpClass(cls) -> None:
        import importlib.util

        path = Path(__file__).resolve().parents[1] / "skills/run-delivery/scripts/run_delivery.py"
        previous = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        sys.path.insert(0, str(path.parent))
        try:
            spec = importlib.util.spec_from_file_location("run_delivery_for_decisions", path)
            cls.rd = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cls.rd)
        finally:
            sys.path.remove(str(path.parent))
            sys.dont_write_bytecode = previous

    def read(self, section: str) -> list:
        return self.rd.plan_decisions("## Decisions\n\n" + section)

    def test_a_bold_lead_heads_the_decision_and_its_paragraphs_and_bullets_are_kept(self) -> None:
        self.assertEqual(self.read(
            "Read me first, not a decision.\n\n"
            "1. **The supervisor words each item.** Headlines embed the actor, so the page\n"
            "   can't swap a name in. Three wordings:\n"
            "   - `said`, for the seat that wrote\n"
            "     the list;\n"
            "   - `saidAll`, for no seat.\n"
            "\n"
            "   The hosted page reads `saidAll`.\n"
            "2. **The summary is the pass's.**\n"
            "## Next\n- not a decision\n"), [
            {"head": "The supervisor words each item.",
             "body": ["Headlines embed the actor, so the page can't swap a name in. Three wordings:",
                      {"items": ["`said`, for the seat that wrote the list;", "`saidAll`, for no seat."]},
                      "The hosted page reads `saidAll`."]},
            {"head": "The summary is the pass's."}])

    def test_a_lead_that_runs_on_into_its_sentence_ends_at_the_bold(self) -> None:
        self.assertEqual(self.read("- **Compounding is the lead's work**, in the `delivery` scope.\n"
                                   "- **No round bound**; it runs to alignment.\n"
                                   "- **Two lenses**. Both of them.\n"), [
            {"head": "Compounding is the lead's work.", "body": ["In the `delivery` scope."]},
            {"head": "No round bound.", "body": ["It runs to alignment."]},
            {"head": "Two lenses.", "body": ["Both of them."]}])

    def test_without_a_bold_lead_the_first_sentence_heads_it(self) -> None:
        self.assertEqual(self.read("- Exports are CSV only. Nothing else is asked for, and **Excel** waits.\n"
                                   "- One sentence, with no full stop\n"), [
            {"head": "Exports are CSV only.", "body": ["Nothing else is asked for, and Excel waits."]},
            {"head": "One sentence, with no full stop"}])

    def test_a_long_decision_is_kept_whole_and_only_an_overlong_block_is_cut(self) -> None:
        long, overlong = "a" * 500 + ".", "b" * 700
        decided = self.read(f"- **Long.** {long}\n\n  {long}\n\n  {overlong}\n")
        self.assertEqual(decided, [{"head": "Long.", "body": [long, long, "b" * 599 + "\u2026"]}])
        many = self.read("- **Many.** One.\n" + "".join(f"  - item {n}\n" for n in range(25)) + "".join(
            f"\n  Paragraph {n}.\n" for n in range(25)))
        self.assertEqual(len(many[0]["body"]), self.rd.PLAN_DECISION_BLOCKS)
        self.assertEqual(len(many[0]["body"][1]["items"]), self.rd.PLAN_DECISION_ITEMS)


class PreviewCriteriaLabelTests(unittest.TestCase):
    """The labels the plan preview reads a story's criteria from are the ones plan-work's delivery format names."""

    @classmethod
    def setUpClass(cls) -> None:
        import importlib.util

        root = Path(__file__).resolve().parents[1]
        path = root / "skills/run-delivery/scripts/run_delivery.py"
        previous = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        sys.path.insert(0, str(path.parent))
        try:
            spec = importlib.util.spec_from_file_location("run_delivery_for_criteria_labels", path)
            cls.rd = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cls.rd)
        finally:
            sys.path.remove(str(path.parent))
            sys.dont_write_bytecode = previous
        skill = (root / "skills/plan-work/SKILL.md").read_text(encoding="utf-8")
        cls.format = skill.split("## Plan Format for a Delivery", 1)[1].split("\n## ", 1)[0]

    def named(self) -> tuple:
        """The backticked spans of the format's one bullet about the plan preview, in order."""
        bullets = [b for b in re.split(r"\n(?=- )", self.format) if b.startswith("- ") and "plan preview" in b]
        self.assertEqual(len(bullets), 1, bullets)
        return tuple(re.findall(r"`([^`]+)`", bullets[0]))

    def test_the_format_names_exactly_the_labels_the_preview_reads(self) -> None:
        self.assertEqual(self.named(), self.rd.PREVIEW_CRITERIA_LABELS)
        self.assertEqual(self.rd.PREVIEW_CRITERIA_LABELS, ("Scenarios:", "Done when"))
        with unittest.mock.patch.object(self.rd, "PREVIEW_CRITERIA_LABELS",
                                        (*self.rd.PREVIEW_CRITERIA_LABELS, "Acceptance criteria:")):
            self.assertNotEqual(self.named(), self.rd.PREVIEW_CRITERIA_LABELS)
        with unittest.mock.patch.object(self.rd, "PREVIEW_CRITERIA_LABELS", ("Scenarios:",)):
            self.assertNotEqual(self.named(), self.rd.PREVIEW_CRITERIA_LABELS)

    def test_only_a_named_label_gives_criteria(self) -> None:
        body = ("Lane 1, tier 1, not blocked.\n\n"
                "Acceptance criteria:\n\n- Saved addresses survive a sign-out.\n\n"
                "Done when:\n\n- The address book lists them.\n\n"
                "Scenarios:\n\n- Save one, sign out, sign in.\n")
        self.assertEqual(self.rd.preview_criteria(body), ["Save one, sign out, sign in.", "The address book lists them."])
        with unittest.mock.patch.object(self.rd, "PREVIEW_CRITERIA_LABELS",
                                        (*self.rd.PREVIEW_CRITERIA_LABELS, "Acceptance criteria:")):
            self.assertEqual(self.rd.preview_criteria(body), ["Save one, sign out, sign in.", "The address book lists them.",
                                                              "Saved addresses survive a sign-out."])
        self.assertEqual(self.rd.preview_criteria("Lane 1, tier 1, not blocked.\n"), [])

    def test_build_preview_reads_its_labels_only_through_the_constant(self) -> None:
        import inspect

        source = inspect.getsource(self.rd.build_preview)
        self.assertIn("preview_criteria(", source)
        self.assertNotIn("plan_labelled_list(", source)

class ServedPreviewTests(unittest.TestCase):
    """plan-view and the plan-review commands serving and publishing the preview, end to end: one fixture repository,
    a fake hosted origin that the publisher reaches through a shim, and real live servers and watchers, each stopped by
    its recorded pid."""

    run_quietly = True

    @classmethod
    def setUpClass(cls) -> None:
        for name, value in vars(installed_release()).items():
            setattr(cls, name, value)
        cls.fx = fx = Fixture(cls.generation, cls.receipt)
        cls.addClassCleanup(fx.close)
        cls.origin = publisher_fixtures.ReceiverTests("test_actual_lost_response_reconciles_and_confirmation_is_fresh_"
                                                       "collection_only")
        cls.origin.setUp()
        cls.addClassCleanup(cls.origin.doCleanups)
        shim = fx.tmp / "shim"
        shim.mkdir()
        cls.clock = fx.tmp / "finisher-clock"
        (shim / "sitecustomize.py").write_text(SHIM.format(port=cls.origin.server.server_port, clock=str(cls.clock)))
        cls.marker = fx.tmp / "tracker-publisher-ran"
        cls.env = {**fx.env, "FIXTURE_PUBLISH_TOKEN": TOKEN, "PYTHONPATH": str(shim)}

    def setUp(self) -> None:
        self.clock.unlink(missing_ok=True)
        self.origin.api.code = None
        self.origin.api = publisher_fixtures.FakeAPI()

    def configure(self, *, live: bool | str = True, publish: bool | str = True) -> None:
        """The binding and delivery-views configuration: a liveHome naming the line map (or, with live="builtin", a
        builtin renderer), and hosted publishing (or, with publish="invalid", a hosted member the publisher refuses),
        each on or off; committed when they change."""
        main = self.fx.main
        binding = main / ".agents/orchestration.json"
        views = main / ".agents/delivery-views.json"
        renderers = [LINE_MAP, {"id": "page", "builtin": "static-page", "output": "delivery.html"}]
        state = {"directory": ".orchestration/state", "renderers": renderers,
                 "publishers": [{"id": "tracker", "argv": [sys.executable, "-c",
                                                           f"open({str(self.marker)!r}, 'w').close()"]}]}
        if live:
            state["liveHome"] = "page" if live == "builtin" else "line-map"
        for path, wanted in ((binding, {"base": {"ref": "feature/FX-1", "remote": "origin"}, "state": state}),
                             (views, None if not publish else publisher_fixtures.CFG if publish is True else
                              {**publisher_fixtures.CFG, "hosted": {**publisher_fixtures.CFG["hosted"],
                                                                    "origin": "http://invalid.example.com"}})):
            if wanted is None:
                path.unlink(missing_ok=True)
            else:
                path.write_text(json.dumps(wanted, indent=2) + "\n")
        if sh("git", "status", "--porcelain", cwd=main).stdout.strip():
            commit(main, "the preview's configuration")

    def plan(self, slug: str, text: str | None = None) -> str:
        path = f"docs/plans/{slug}.md"
        target = self.fx.main / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text if text is not None else PLAN.format(slug=slug))
        commit(self.fx.main, f"{slug}: the plan")
        self.addCleanup(self.stop_all, slug)
        return path

    def stop_all(self, slug: str) -> None:
        """What the case's preview started, stopped by the pids its folder records."""
        here = folder(self.fx, slug)
        with contextlib.suppress(OSError, hosted.PublishError):
            hosted.stop(here)
        live = json.loads((here / "live.json").read_text()) if (here / "live.json").exists() else {}
        if live.get("pid") and runs(live["pid"]):
            os.killpg(live["pid"], signal.SIGTERM)

    def flow(self, *argv, env: dict | None = None, code: int = 0) -> str:
        done, out = self.fx.flow(*argv, cwd=self.fx.main, env=env or self.env)
        self.assertEqual(done, code, out)
        return out

    def page_plan(self, address: str) -> dict | None:
        with urllib.request.urlopen(address, timeout=10) as answer:
            page = answer.read().decode()
        found = re.search(r'<script type="application/json" id="delivery-plan">(.*?)</script>', page, re.S)
        return plan_in(json.loads(found.group(1))) if found else None

    def cut_plan(self) -> dict | None:
        cuts = [call for call in self.origin.api.calls if call[1] == "snapshots"]
        return plan_in(json.loads(cuts[-1][2])) if cuts else None

    def until(self, check, what: str, seconds: float = 60) -> None:
        deadline = time.monotonic() + seconds
        while not check():
            self.assertLess(time.monotonic(), deadline, what)
            time.sleep(0.2)

    def pids(self, slug: str) -> tuple[int, int]:
        here = folder(self.fx, slug)
        return (json.loads((here / "live.json").read_text())["pid"],
                json.loads((here / hosted.OWNER).read_text())["pid"])

    def review_round(self, path: str, slug: str, n: int) -> str:
        """One plan-review round, prepared and reduced: what reduce printed."""
        store = slug_store(self.fx, slug)
        if n > 1:
            target = self.fx.main / path
            target.write_text(target.read_text() + f"\nRound {n - 1} is answered.\n")
            commit(self.fx.main, f"{slug}: round {n - 1} answered")
        self.flow("plan-review", "prepare", "--plan", path, *(["--lenses", OC] if n == 1 else []))
        given = {OC: {"findings": [finding(OC, n, 1)]}} if n == 1 else {
            OC: {"resolved": [{"id": "outcome-correctness-r1-1", "state": "fixed", "resolution": "Answered."}]}}
        results(self.fx, n, given, store, f"{slug}.plan")
        return self.flow("plan-review", "reduce", "--plan", path)

    def test_a_preview_is_served_published_and_followed_through_a_review_round(self) -> None:
        self.configure()
        path, slug = self.plan("served"), "served"
        out = self.flow("plan-view", "--plan", path)
        local, link = LOCAL.search(out), LINK.search(out)
        self.assertEqual(out, f"plan preview: {local.group(1)}\nplan preview (hosted): {link.group(1)}\n")
        here = folder(self.fx, slug)
        built = json.loads((here / "plan.json").read_text())
        shown = self.page_plan(local.group(1))
        self.assertEqual((shown["preview"], shown["outcome"]), (built["preview"], built["outcome"]))
        self.assertEqual([unit["subject"] for unit in shown["units"]], ["SHOP-91", "SHOP-92", "SHOP-93"])
        self.until(lambda: self.cut_plan() is not None, "the origin holds a cut")
        cut = self.cut_plan()
        self.assertEqual(cut["preview"], built["preview"])
        self.assertTrue(cut["outcome"]["summary"].startswith(PREFIX))
        live_pid, watcher_pid = self.pids(slug)
        inode = here.stat().st_ino
        # The live server runs the derived configuration alone, so the binding's tracker publisher never runs.
        argv = sh("ps", "-ww", "-o", "args=", "-p", live_pid).stdout
        config = json.loads(re.search(r"--state-config (\{.*\}) --preview", argv).group(1))
        self.assertEqual(config, {"directory": str(here), "renderers": [LINE_MAP], "liveHome": "line-map"})
        # A round reduced reaches the page and the cut, with no restart of either process.
        reduced = self.review_round(path, slug, 1)
        self.assertEqual([line for line in reduced.splitlines() if line.startswith("plan preview")],
                         [f"plan preview: {local.group(1)}", f"plan preview (hosted): {link.group(1)}"])
        rounds = lambda plan: [entry["round"] for entry in (plan or {}).get("planReview", {}).get("rounds", [])]
        self.until(lambda: rounds(self.page_plan(local.group(1))) == [1], "the page shows round 1")
        self.until(lambda: rounds(self.cut_plan()) == [1], "the origin holds round 1")
        self.assertEqual((self.pids(slug), here.stat().st_ino), ((live_pid, watcher_pid), inode))
        self.assertFalse(self.marker.exists(), "the binding's tracker publisher never runs for a preview")
        # Every sidecar is the preview folder's own: nothing lands beside it or in a delivery's record folder.
        self.assertTrue({"live.json", "hosted-view-config.json", "hosted-view-binding.json", hosted.OWNER,
                         hosted.IDENTITY} <= {item.name for item in here.iterdir()})
        self.assertEqual([item.name for item in here.parent.iterdir() if not item.is_dir()], [])
        self.assertFalse((self.fx.main / ".orchestration/state").exists())
        # The standing server's runs page lists the running preview, with both links.
        standing = self.fx.tmp / "standing"
        (standing / "runs-store").mkdir(parents=True)
        (standing / "empty").mkdir()
        tools = self.fx.tmp / "tools"
        tools.mkdir(exist_ok=True)
        config = {"directory": str(standing / "state"), "publishers": [],
                  "renderers": [{"id": "runs", "output": "runs.html", "argv": [*python_argv(RUNS_PAGE, tools, "runs"),
                                 str(standing / "runs-store"), str(standing / "runs.count")]}],
                  "liveRuns": {"renderer": "runs", "inventory": {"argv": [*python_argv(INVENTORY, tools, "inventory"),
                               str(standing / "runs-store"), str(standing / "inventory.count"), "ok"],
                               "timeoutSeconds": 10}}}
        server = subprocess.Popen([sys.executable, "-B", str(self.fx.release / "skills/orchestrate-work/scripts/"
                                   "render_state.py"), "live", "--dir", str(standing / "empty"), "--repo",
                                   str(self.fx.main), "--state-config", json.dumps(config)],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
        self.addCleanup(lambda: server.poll() is None and (os.killpg(server.pid, signal.SIGTERM), server.wait(10)))
        address = "http://" + json.loads(server.stdout.readline())["live"] + "/view/runs.html"
        row = {"live": f"127.0.0.1:{local.group(2)}", "plan": path, "title": "Saved addresses", "hosted": link.group(1)}

        def listed() -> bool:
            with urllib.request.urlopen(address, timeout=10) as answer:
                said = re.search(r'id="said">(.*?)</script>', answer.read().decode(), re.S)
            return said is not None and json.loads(json.loads(said.group(1))["previews"] or "[]") == [row]
        self.until(listed, "the runs page lists the preview")
        # --stop stops what the preview recorded, and only that.
        bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(lambda: (bystander.kill(), bystander.wait()))
        stopped = self.flow("plan-view", "--plan", path, "--stop")
        self.assertIn("plan preview (hosted): stopped", stopped)
        self.assertIn(f"stopped the live view (pid {live_pid})", stopped)
        self.until(lambda: not runs(live_pid) and not runs(watcher_pid), "both preview processes stop", 15)
        self.assertTrue(runs(bystander.pid) and server.poll() is None)

    def test_adoption_hands_the_preview_over_and_its_processes_stop(self) -> None:
        self.configure()
        path, slug = self.plan("adopted"), "adopted"
        self.flow("plan-view", "--plan", path)
        for n in (1, 2):
            self.review_round(path, slug, n)
        live_pid, watcher_pid = self.pids(slug)
        expected = f"adopted the plan review (2 rounds) from {slug_store(self.fx, slug)} into "
        # The finisher dwells a second after each signal, so a write after the view has gone can't hide in the poll.
        said = self.adopt(slug, env={**self.env, "PREVIEW_SLOW_STOP": "1"})
        self.assertTrue(said.startswith(expected), said)
        self.until(lambda: not runs(live_pid) and not runs(watcher_pid), "the handed finish stops both", 90)
        here = folder(self.fx, slug)
        # Once both have gone, the finish writes nothing more in the folder, up to its finisher's exit.
        stopped = files_of(here)
        finisher = json.loads((here / "handed.json").read_text())["finisher"]
        self.until(lambda: not runs(finisher), "the finisher exits", 30)
        self.assertEqual(files_of(here), stopped)
        self.assertRegex((here / "finish.log").read_text().splitlines()[-1],
                         rf" live: stopping the live view \(pid {live_pid}\) on port [0-9]+$")
        built = json.loads((here / "plan.json").read_text())
        self.assertEqual((built["preview"]["approval"], built["preview"]["delivery"]), ("handed", "FX-9"))
        self.assertEqual([entry["round"] for entry in built["planReview"]["rounds"]], [1, 2])
        self.assertEqual(self.cut_plan()["preview"]["approval"], "handed")
        # A later plan-view on the adopted store changes nothing.
        before = files_of(here)
        out = self.flow("plan-view", "--plan", path)
        self.assertEqual(out, f"plan preview: the review of {path} was adopted by delivery FX-9; its plan shows on that "
                              "delivery's own views\n")
        self.assertEqual(files_of(here), before)

    def test_plan_open_takes_the_preview_over_and_only_the_planning_record_is_rebuilt(self) -> None:
        self.configure()
        path, slug = self.plan("opened"), "opened"
        self.flow("plan-view", "--plan", path)
        self.until(lambda: self.cut_plan() is not None, "the origin holds a cut")
        live_pid, watcher_pid = self.pids(slug)
        env = {**self.env, "RUN_DELIVERY_SUPERVISOR": "off"}
        out = self.flow("plan-open", "--plan", path, "--key", "FX-7", env=env)
        record = Path(re.search(r"planning record of FX-7 at (\S+):", out).group(1))
        self.addCleanup(self.stop_record, record)
        self.assertIn("plan preview: handed to the planning record of FX-7", out)
        # The handed finish leaves the preview's last cut handed to the key, with its server and publisher gone.
        self.until(lambda: not runs(live_pid) and not runs(watcher_pid), "the handed finish stops both", 90)
        here = folder(self.fx, slug)
        finisher = json.loads((here / "handed.json").read_text())["finisher"]
        self.until(lambda: not runs(finisher), "the finisher exits", 30)
        handed = json.loads((here / "plan.json").read_text())["preview"]
        self.assertEqual((handed["approval"], handed["delivery"]), ("handed", "FX-7"))
        cuts = [plan_in(json.loads(call[2])) for call in self.origin.api.calls if call[1] == "snapshots"]
        own = [cut for cut in cuts if cut and "endorsements" not in cut["preview"]]
        self.assertEqual((own[-1]["preview"]["approval"], own[-1]["preview"]["delivery"]), ("handed", "FX-7"))
        # A plan-review round from here rebuilds the planning record's plan, and no preview folder is touched.
        before = files_of(here)
        reduced = self.review_round(path, slug, 1)
        self.assertIn("plan: the planning record of FX-7: ", reduced)
        built = json.loads((record / "plan.json").read_text())
        self.assertEqual(([entry["round"] for entry in built["planReview"]["rounds"]], built["preview"]["endorsements"]),
                         ([1], []))
        self.assertEqual(files_of(here), before)

    def stop_record(self, record: Path) -> None:
        """The planning record's hosted publisher, which plan-open started, stopped by the pid its folder records."""
        with contextlib.suppress(OSError, hosted.PublishError):
            hosted.stop(record)

    def adopt(self, slug: str, delivery: str = "FX-9", env: dict | None = None) -> str:
        """adopt_plan_review on the slug's store into `delivery`, as lead-setup and lead-init call it: what it
        returned."""
        probe = ("import json, sys\nfrom pathlib import Path\nsys.path.insert(0, sys.argv[1])\nimport run_delivery as flow\n"
                 "c = flow.CFG = flow.Config(Path.cwd(), need_delivery=False, pick=False)\n"
                 "print(json.dumps(flow.adopt_plan_review(c, Path(sys.argv[2]), sys.argv[3])))\n")
        done = sh(sys.executable, "-B", "-c", probe, self.fx.tool.parent, slug_store(self.fx, slug), delivery,
                  cwd=self.fx.main,
                  env=env or self.env)
        self.assertEqual(done.stdout.count("\n"), 1, done.stdout)
        return json.loads(done.stdout)

    def test_with_the_origin_silent_the_handed_finish_waits_its_bound_then_stops(self) -> None:
        self.configure()
        path, slug = self.plan("silent"), "silent"
        self.flow("plan-view", "--plan", path)
        self.until(lambda: self.cut_plan() is not None, "the origin holds a cut")
        live_pid, watcher_pid = self.pids(slug)
        # From here the origin takes no cut: every snapshot waits until the case ends.
        released = threading.Event()
        self.addCleanup(released.set)
        answering = self.origin.api

        def silent(method, operation, body=None, headers=None):
            if operation == "snapshots":
                released.wait(120)
            return answering(method, operation, body, headers)
        self.origin.api = silent
        self.review_round(path, slug, 1)
        here = folder(self.fx, slug)
        identity = lambda: json.loads((here / hosted.IDENTITY).read_text())
        self.until(lambda: identity()["pending"] is not None, "the round's cut waits at the origin")
        pending = identity()["pending"]
        self.adopt(slug, "FX-8")
        self.until(lambda: json.loads((here / "plan.json").read_text())["preview"]["approval"] == "handed",
                   "the finisher rebuilds the preview as handed")
        log = here / "finish.log"
        waiting = re.compile(r"waiting for a cut after sequence [0-9]+ until ([0-9.]+)")
        self.until(lambda: log.exists() and waiting.search(log.read_text()), "the finisher waits")
        deadline = float(waiting.search(log.read_text()).group(1))
        # The round's cut is still pending at the origin: the finisher counts it, so its acceptance can't end the wait.
        self.assertIn(f"waiting for a cut after sequence {pending['sequence']} until", log.read_text())
        self.assertAlmostEqual(deadline - time.time(), PREVIEW_SECONDS, delta=30)
        # Its clock moved to five seconds before its bound: it still waits two seconds on.
        self.clock.write_text(str(deadline - 5 - time.time()))
        time.sleep(2)
        self.assertTrue(runs(live_pid) and runs(watcher_pid), "both still run just before the bound")
        self.clock.write_text(str(deadline + 1 - time.time()))
        self.until(lambda: not runs(live_pid) and not runs(watcher_pid), "both stop after the bound", 30)

    def test_what_runs_follows_what_the_repository_configures(self) -> None:
        cases = [  # (live, hosted, token, the lines printed, whether a record is built)
            ("neither", False, False, True, [], False),
            ("builtin", "builtin", False, True, [], False),
            ("hosted only", False, True, True, ["hosted"], True),
            ("live only", True, False, True, ["local"], True),
            ("no token", True, True, False, ["local", "unpublished"], True),
            ("invalid hosted", False, "invalid", True, ["invalid"], True),
            ("slow publisher", True, True, True, ["local", "unavailable"], True),
        ]
        for name, live, publish, token, lines, built in cases:
            with self.subTest(name):
                self.configure(live=live, publish=publish)
                slug = "configured-" + re.sub(r"[^a-z]+", "-", name)
                path = self.plan(slug)
                env = dict(self.env) if token else {k: v for k, v in self.env.items() if k != "FIXTURE_PUBLISH_TOKEN"}
                if name == "slow publisher":
                    env["PREVIEW_SLOW_PUBLISHER"] = "1"
                out = self.flow("plan-view", "--plan", path, env=env)
                said = [("local" if LOCAL.fullmatch(line) else "hosted" if LINK.fullmatch(line) else
                         "unpublished" if line == UNPUBLISHED else
                         "invalid" if line == "plan preview (hosted): not published: hosted: configuration_invalid" else
                         "unavailable" if line == "plan preview (hosted): not published: publisher_unavailable" else
                         line) for line in out.splitlines()]
                self.assertEqual(said, lines)
                here = folder(self.fx, slug)
                self.assertEqual(here.exists(), built)
                self.assertEqual((here / "live.json").exists(), "local" in lines)
                self.assertEqual((here / hosted.OWNER).exists(), "hosted" in lines)
                if built:
                    # preview.json keeps a hosted link only when the publisher gave one.
                    facts = json.loads((here / "preview.json").read_text())
                    self.assertEqual(facts.get("hosted"), LINK.search(out).group(1) if "hosted" in lines else None)
                else:
                    # --stop with no preview says so, and stops nothing.
                    self.assertEqual(self.flow("plan-view", "--plan", path, "--stop"),
                                     f"plan preview: {path} has no preview\n")
                if not built:
                    # The plan-review commands say nothing of a preview either, and build none.
                    reduced = self.review_round(path, slug, 1)
                    ended = self.flow("plan-review", "end", "--plan", path, "--reason", "The operator decided.")
                    self.assertNotIn("plan preview", reduced + ended)
                    self.assertFalse(here.exists())

    def test_the_live_view_is_reused_from_its_generation_restarted_from_another_and_asks_for_its_derived_port(self):
        self.configure(publish=False)
        path, slug = self.plan("ported"), "ported"
        top = str(self.fx.main.resolve())
        derived = self.fx.call("derived_live_port", top, "plan-ported", cwd=self.fx.main)
        env = {k: v for k, v in self.env.items() if k != "RUN_DELIVERY_LIVE_PORT"}
        # The test holds the derived port, so the view binds a free one and records the one it asked for.
        with socket.socket() as held:
            held.bind(("127.0.0.1", derived))
            held.listen()
            first = self.flow("plan-view", "--plan", path, env=env)
            live = json.loads((folder(self.fx, slug) / "live.json").read_text())
        self.assertEqual(live["fallback"]["wanted"], derived)
        self.assertEqual(first, f"plan preview: http://127.0.0.1:{live['port']}/\n")
        # The same generation's view is reused.
        self.assertEqual(self.flow("plan-view", "--plan", path, env=env), first)
        self.assertEqual(json.loads((folder(self.fx, slug) / "live.json").read_text())["pid"], live["pid"])
        # One from another generation's render_state.py is stopped by its pid and started again.
        recorded = folder(self.fx, slug) / "live.json"
        recorded.write_text(json.dumps({**live, "renderState": "/another/generation/render_state.py"}))
        self.flow("plan-view", "--plan", path, env=env)
        self.until(lambda: not runs(live["pid"]), "the other generation's view stops", 15)
        again = json.loads(recorded.read_text())
        self.assertNotEqual(again["pid"], live["pid"])
        self.assertTrue(runs(again["pid"]))

    def test_a_preview_that_fails_never_changes_a_plan_review_command_or_an_adoption(self) -> None:
        self.configure(publish=False)
        scenarios = "".join(f"  - {'S' * 590} {n};\n" for n in range(1, 1002))
        slug = "broken"
        path = self.plan(slug, f"---\nreviewSlug: {slug}\n---\n\n# Broken\n\n## Stories\n\n### BIG-1. Big\n\n"
                               f"- Scenarios:\n{scenarios}")
        out = self.flow("plan-view", "--plan", path, code=2)
        self.assertIn(f"the preview of {path} holds", out)
        refused = f"plan preview: not built: the preview of {path} holds"
        for argv in (["prepare", "--lenses", OC], ["reduce"], ["end", "--reason", "The operator decided."]):
            if argv[0] == "reduce":
                results(self.fx, 1, {OC: {"findings": [finding(OC, 1, 1)]}}, slug_store(self.fx, slug), f"{slug}.plan")
            said = self.flow("plan-review", *argv, "--plan", path)
            self.assertEqual([line for line in said.splitlines() if line.startswith("plan preview")][0][:len(refused)],
                             refused)
        # Adoption: with no preview folder, or with a handed finish that fails, it says and does what it always did.
        self.configure(live=False, publish=False)
        for name in ("none", "failing"):
            with self.subTest(name):
                other = f"adopt-{name}"
                path = self.plan(other)
                self.review_round(path, other, 1)
                here = folder(self.fx, other)
                if name == "failing":
                    here.mkdir(parents=True)
                    (here / "preview.json").write_text(json.dumps({"slug": other, "plan": path}))
                    (here / "finish.log").mkdir()  # the finisher's log can't be opened
                before = files_of(self.fx.main / ".orchestration/plan-preview")
                said = self.adopt(other, f"FX-{7 if name == 'none' else 6}")
                self.assertTrue(said.startswith("adopted the plan review (1 round) from "), said)
                # Neither writes a preview: none was there, and the failing one never marks itself handed.
                self.assertEqual(files_of(self.fx.main / ".orchestration/plan-preview"), before)
        # With a preview configured again, plan-view on the store adopted with none says where its plan shows.
        self.configure(publish=False)
        delivery = "FX-7"
        self.assertEqual(self.flow("plan-view", "--plan", "docs/plans/adopt-none.md"),
                         f"plan preview: the review of docs/plans/adopt-none.md was adopted by delivery {delivery}; its "
                         "plan shows on that delivery's own views\n")
        self.assertFalse(folder(self.fx, "adopt-none").exists())


REHEARSAL_PLAN = """---
title: Sell on credit
reviewSlug: customer-credit
---

## Goal

Find a product, record credit and show the remaining balance.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | SHOP-11 | `filter` |
| 1 | 2 | SHOP-12 | `credit` |
| 2 | 1 | SHOP-13 | `receipt` |

## Stories

### SHOP-11. Add a category filter

Lane 1, tier 1, not blocked.

### SHOP-12. Record credit on a balance

Lane 2, tier 1, not blocked.

Done when:

- Repeating the sale cannot double the balance.

### SHOP-13. Show the receipt

Lane 1, tier 2, after SHOP-12.

## Approval handoffs

1. A supervisor checks the totals.

## Finish line

1. The balance agrees with the ledger.
"""


def rehearsal_vectors():
    return json.loads((Path(__file__).parent / "fixtures/model-selection/strategy.json").read_bytes())


def rehearsal_adapter():
    """Complete declarations. The adapter, lock, server and builds must stay untouched."""
    return dict(lease="app-session", port=4201, lock="private-adapter.lock", baseline="private-baseline",
                build=dict(argv=["unsafe", "private-build-command"], artifact="private-build-output"),
                serve=dict(argv=["unsafe", "private-serve-command", "{dir}", "{port}"]),
                check=dict(argv=["unsafe", "private-check-command", "{spec}", "{args}"]))


class RehearsalCheckout:
    """One temporary clone, real host projections and private observations. Never write into the generation."""

    plan_path = "docs/plans/customer-credit.md"
    script = "skills/run-delivery/scripts/rehearse.py"

    def __init__(self, test):
        self.test = test
        self.release = installed_release()
        self.examples = rehearsal_vectors()
        self.home = Path(test.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.home / "shop"
        sh("git", "init", "-q", "-b", "main", self.root)
        quieten(self.root)
        (self.root / ".agent-skills").mkdir()
        (self.root / ".agent-skills/current").symlink_to(self.release.generation)
        shutil.copy2(self.release.receipt, self.root / ".agent-skills/active.json")
        (self.root / ".gitignore").write_text(".orchestration/\n.agent-skills/\n")
        self.plan = self.root / self.plan_path
        self.plan.parent.mkdir(parents=True)
        self.plan.write_text(REHEARSAL_PLAN)
        self.config = self.root / ".agents"
        self.config.mkdir()
        self.flow = {"schemaVersion": "delivery-flow/1", "gates": [{"id": "lint", "argv": ["unsafe"]}],
                     "messaging": {"adapter": ["unsafe"], "conversation": "operators",
                                   "roster": [{"sender": "maintainer", "label": "Owner"}]}}
        (self.config / "run-delivery.json").write_text(json.dumps(self.flow))
        self.registration = self.root / ".git/model-selection/source.json"
        self.private = self.root / ".git/delivery-strategy/customer-credit.rehearsal.json"
        self.marker = self.home / "external-calls"
        for name in ("unsafe", "claude", "codex", "gh", "curl", "node", "git-remote-https"):
            fake = self.home / name
            fake.write_text(f'#!/bin/sh\necho called >> "{self.marker}"\nexit 1\n')
            fake.chmod(0o700)
        self.env = dict(os.environ, PATH=str(self.home) + os.pathsep + os.environ["PATH"])
        commit(self.root, "Plan and setup")

    def register(self, mode="select"):
        (self.config / "model-policy.json").write_text(json.dumps(self.examples["model"] | {"mode": mode}))
        (self.config / "delivery-strategy.json").write_text(json.dumps(self.examples["strategy"]))
        commit(self.root, "Register the strategy")
        self.registration.parent.mkdir(mode=0o700, exist_ok=True)
        head = sh("git", "rev-parse", "HEAD", cwd=self.root).stdout.strip()
        self.registration.write_text(json.dumps({"commit": head}))
        return head

    def observe(self, source, host="codex"):
        facts = {}
        for subject, name in (("SHOP-11", "filter"), ("SHOP-12", "credit")):
            item = json.loads(json.dumps(self.examples[name]["facts"]))
            item["scope"] = dict(delivery="customer-credit", subject=subject, candidate=source["head"],
                                 target=source["target"], revision=source["version"])
            item["grant"]["scope"] = item["scope"].copy()
            item["live"][0]["host"] = host
            facts[subject] = item
        snapshot = dict(version=1, source=source["identity"], observedAt=int(time.time()),
                        actor="maintainer", subjects=facts, installation="available", signIn="verified")
        self.save(snapshot)
        return snapshot

    def save(self, snapshot):
        self.private.parent.mkdir(mode=0o700, exist_ok=True)
        self.private.write_text(json.dumps(snapshot))
        self.private.chmod(0o600)

    def live_setup(self):
        """Create two independent ready assignments whose setup can change without changing the live rows."""
        stories = {"SHOP-11": dict(title="Add a category filter", lane="lane-1"),
                   "SHOP-12": dict(title="Record credit on a balance", lane="lane-2")}
        (self.config / "deliveries").mkdir()
        self.register()
        flow = self.reader().flow
        record = flow.state_reader(flow.GENERATION / flow.STATE_TOOL).initial_state("Credit")
        record["meta"]["trackerParent"] = "SHOP-10"
        record["lanes"] = [dict(id=row["lane"], title="Work", focus="", state="assigned", waitingOn=None,
                                since="2026-10-21T09:00:00Z") for row in stories.values()]
        record["planned"] = [dict(subject=key, stage="planned", **row) for key, row in stories.items()]
        folder = self.root / ".orchestration/lanes/SHOP-10/.orchestration/state"
        folder.mkdir(parents=True)
        (folder / "state.json").write_text(json.dumps(record))
        return dict(schemaVersion="delivery-flow-delivery/1", plan=self.plan_path, delivery="SHOP-10",
                    headline="Credit", stories=stories)

    def compare_setup(self, setup):
        (self.config / "run-delivery.json").write_text(json.dumps(self.flow))
        (self.config / "deliveries/SHOP-10.json").write_text(json.dumps(setup))
        commit(self.root, "Read committed setup with fresh observations")
        target = ("--delivery", "SHOP-10")
        self.observe(self.read(plan=target)["source"])
        return self.read("--autonomy", "autonomous", plan=target)

    def lead_config(self, flow):
        """Observe the real configuration checks against this fixture with all external effects disabled."""
        with unittest.mock.patch.object(flow, "shelf_for", return_value=flow.Shelf(self.root)), \
                unittest.mock.patch.object(flow, "main_checkout", return_value=self.root), \
                unittest.mock.patch.object(flow, "setting", return_value=None), \
                unittest.mock.patch.object(flow, "load_harness", return_value=(None, "inert fixture")), \
                unittest.mock.patch.object(subprocess, "Popen", side_effect=AssertionError):
            return flow.Config(self.root, need_delivery=False, pick=False)

    def reader(self):
        """Load the installed command for fine-grained sensor cases, with no host process available."""
        spec = importlib.util.spec_from_file_location("private_rehearsal", self.release.generation / self.script)
        module = importlib.util.module_from_spec(spec)
        with unittest.mock.patch.dict(sys.modules), unittest.mock.patch.object(sys, "path", list(sys.path)), \
                unittest.mock.patch.object(sys, "dont_write_bytecode", True):
            for name in ("rehearsal", "run_delivery"):
                sys.modules.pop(name, None)
            spec.loader.exec_module(module)
        return module

    def read(self, *flags, host="codex", plain=False, plan=None, error=False):
        projection = ".agents" if host == "codex" else ".claude"
        script = self.release.install / projection / self.script
        self.test.assertEqual(script.resolve(), (self.root / ".agent-skills/current" / self.script).resolve())
        before = files_of(self.root)
        result = sh(sys.executable, "-I", "-B", script, *(plan or ("--plan", self.plan_path)),
                    "--host", host, *flags, *([] if plain else ["--json"]),
                    cwd=self.root, env=self.env, check=False)
        self.test.assertEqual(result.returncode, int(error), result)
        self.test.assertEqual(result.stderr, "")
        self.test.assertFalse(self.marker.exists())
        self.test.assertEqual(files_of(self.root), before)
        return result.stdout if plain else json.loads(result.stdout)


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class DeliveryRehearsalTests(unittest.TestCase):
    def setUp(self):
        self.shop = RehearsalCheckout(self)

    def test_a_current_proposal_needs_explicit_approval_and_rechecks_cost_and_host_before_start(self):
        from tests.test_run_delivery import StrategyDelivery

        example = StrategyDelivery(self, autonomy="guided")
        before = files_of(example.root)
        view = example.preview()
        self.assertEqual(view["approvalRevision"], example.view["approvalRevision"])
        self.assertEqual(before, files_of(example.root))
        self.assertTrue(view["advisory"])
        self.assertFalse(example.record.exists())
        self.assertFalse(example.received())
        denied = sh(sys.executable, "-I", "-B", example.scripts / "rehearse.py", *example.args, "--accept",
                    view["approvalRevision"], cwd=example.root, env=example.fx.env, input="approve\n", check=False)
        self.assertEqual(denied.returncode, 1)
        self.assertIn("terminal", denied.stdout)
        example.snapshot["meter"]["value"] = 3
        example.save()
        self.assertNotEqual(example.preview()["approvalRevision"], view["approvalRevision"])
        example.accept(ok=False)
        example.snapshot["meter"]["value"] = 2
        example.save()
        # Approval cannot promise a single autonomy if the program supplies conflicting defaults.
        args = example.args
        example.args = args[:-2]
        for row, autonomy in zip(example.snapshot["subjects"].values(), ("supervised", "autonomous")):
            row["program"] = dict(defaults=dict(autonomy=autonomy))
        example.save()
        example.view = example.preview()
        self.assertIn("--autonomy", example.accept(ok=False))
        self.assertFalse((example.files / "approved").exists())
        example.args = args
        for row in example.snapshot["subjects"].values():
            row.pop("program")
        original = example.snapshot["subjects"]["FX-2"]["live"]
        example.snapshot["subjects"]["FX-2"]["live"] = original[:1]
        example.save()
        example.view = example.preview()
        missing = example.accept(ok=False)
        self.assertIn("reviewer", missing)
        self.assertIn("adversarial", missing)
        self.assertFalse((example.files / "approved").exists())
        example.snapshot["subjects"]["FX-2"]["live"] = original
        example.save()
        example.view = example.preview()
        example.accept()
        example.snapshot["meter"]["value"] = 3
        example.save()
        self.assertIn("preview", example.go("lead-init", ok=False))
        self.assertFalse(example.record.exists())
        example.snapshot["meter"]["value"] = 2
        example.snapshot["subjects"]["FX-2"]["live"][0]["host"] = "claude-code"
        example.save()
        example.go("lead-init")
        self.assertEqual([row["lane"] for row in example.show()["planned"]], [None, "lane-2"])
        example.dispatch("FX-2", ok=False)
        example.snapshot["meter"]["value"] = 3
        example.save()
        self.assertIn("preview", example.dispatch("FX-3", ok=False))
        self.assertEqual(example.received(), [])
        example.snapshot["meter"]["value"] = 2
        example.save()
        example.dispatch("FX-3")
        self.assertEqual(len(example.received()), 1)
        self.assertEqual(example.received()[0]["subjects"], ["FX-3"])
        self.assertEqual(example.received()[0]["arguments"], {"model": "sample-strong", "effort": "maximum"})

    def test_one_plan_reports_real_work_and_unknown_authority_without_private_files(self):
        view = self.shop.read("--project", "--risk", "SHOP-12=financial")
        self.assertTrue(view["advisory"])
        self.assertEqual(view["outcome"]["summary"], "Sell on credit")
        self.assertEqual(view["gates"], ["lint"])
        self.assertEqual(view["approvals"][0]["text"], "A supervisor checks the totals.")
        self.assertIn(view["finish"][0]["label"], ("The balance agrees with the ledger.",
                                                  "The balance agrees with the ledger"))
        first, second, third = view["stories"]
        self.assertEqual([s["lane"] for s in view["stories"]], ["lane-1", "lane-2", "lane-1"])
        self.assertEqual(third["after"], ["SHOP-12"])
        self.assertEqual(second["riskFloor"], "advanced")
        self.assertIsNone(first["riskFloor"])
        self.assertEqual(first["proposal"]["execution"], "inherited")
        self.assertEqual(first["proposal"]["permissions"], [])
        self.assertEqual(first["readiness"]["status"], "unknown")
        self.assertEqual(view["ready"], [])
        self.assertIn("assignment", first["asks"]["assignment"])
        self.assertFalse(self.shop.private.parent.exists())
        self.assertFalse(self.shop.registration.parent.exists())
        self.assertFalse((self.shop.root / ".orchestration").exists())
        prose = self.shop.read(plain=True)
        for phrase in ("Sell on credit", "Advisory", "Unknown", "Show the receipt", "lead", "monitor"):
            self.assertIn(phrase, prose)

    def test_registration_is_independent_of_candidate_files_and_drafts_disappear(self):
        head = self.shop.register()
        (self.shop.config / "model-policy.json").write_text(json.dumps(dict(version=1, mode="off")))
        (self.shop.config / "delivery-strategy.json").write_text(json.dumps(dict(version=1, defaults={"assurance": "critical"})))
        self.shop.plan.write_text(REHEARSAL_PLAN.replace("Sell on credit", "Reconcile credit"))
        commit(self.shop.root, "A new plan and candidate settings")
        before = self.shop.read()
        self.assertNotEqual(before["source"]["head"], head)
        self.assertEqual(before["source"]["policyCommit"], head)
        self.assertEqual(before["outcome"]["summary"], "Reconcile credit")
        result = before["stories"][0]["proposal"]
        self.assertEqual(result["mode"], "select")
        self.assertEqual(result["choices"]["assurance"], dict(value="standard", source="repository", preset="routine"))
        self.shop.observe(before["source"])
        original = self.shop.read()
        (self.shop.config / "delivery-strategy.json").write_text('{"version":0}')
        self.shop.plan.write_text("candidate sentinel")
        edited = self.shop.read("--intelligence", "quality", "--assurance", "critical")
        self.assertNotIn("candidate sentinel", json.dumps(edited))
        self.assertEqual(edited["source"]["policyCommit"], head)
        self.assertEqual(edited["sourceRevision"], original["sourceRevision"])
        self.assertNotEqual(edited["revision"], original["revision"])
        self.assertEqual(edited["stories"][0]["before"], original["stories"][0]["proposal"])
        self.assertEqual(edited["stories"][1]["proposal"]["roles"][0]["model"], "sample-strong")
        self.assertEqual(edited["stories"][2]["proposal"]["roles"], [])
        self.assertEqual(edited["stories"][2]["proposal"]["permissions"], [])
        self.assertEqual(self.shop.read(), original)
        self.assertEqual(self.shop.read("--ambiguous")["status"], "draft")
        self.assertEqual(self.shop.read("--intelligence", "unsupported")["status"], "blocked")
        self.shop.registration.write_text('{"commit":"untrusted"}')
        refused = self.shop.read(error=True)
        self.assertEqual(refused["status"], "blocked")
        self.assertNotIn("untrusted", json.dumps(refused))

    def test_bad_observation_or_changed_scope_never_relaxes_a_minimum(self):
        self.shop.register()
        basis = self.shop.read()["source"]
        for field, value in (("source", "old"), ("observedAt", 1), ("actor", "other")):
            snapshot = self.shop.observe(basis)
            self.shop.save(snapshot | {field: value})
            view = self.shop.read("--autonomy", "autonomous")
            self.assertFalse(view["ready"])
            self.assertFalse(view["stories"][0]["proposal"]["permissions"])
        for field, value in (("subject", "SHOP-11"), ("candidate", "other"), ("revision", 2), ("target", "next")):
            snapshot = self.shop.observe(basis)
            credit = snapshot["subjects"]["SHOP-12"]
            credit["scope"][field] = credit["grant"]["scope"][field] = value
            self.shop.save(snapshot)
            credit = self.shop.read()["stories"][1]
            self.assertEqual(credit["readiness"]["status"], "unknown")
            self.assertFalse(credit["proposal"]["permissions"])
        self.shop.observe(basis)
        self.assertEqual(self.shop.read("--risk", "SHOP-12=financial")["stories"][1]["riskFloor"], "advanced")
        self.assertEqual(self.shop.read()["stories"][1]["riskFloor"], "advanced")

    def test_a_strategy_subject_cannot_supply_the_missing_identity_of_a_private_preview(self):
        shop = self.shop
        other = shop.plan.with_name("another-credit-plan.md")
        other.write_text(shop.plan.read_text().replace("Sell on credit", "Another proposal"))
        setup = shop.live_setup()
        (shop.config / "deliveries/SHOP-10.json").write_text(json.dumps(setup))
        commit(shop.root, "Set up the original proposal alongside another with the same subject")
        reader = shop.reader()
        with contextlib.chdir(shop.root):
            def contexts():
                return (reader.read_context(shop.plan_path, "codex"),
                        reader.read_context(str(other.relative_to(shop.root)), "codex"),
                        reader.read_context(None, "codex", delivery="SHOP-10"))

            source = contexts()[0]["source"]
            snapshot = shop.observe(source)
            credit = snapshot["subjects"]["SHOP-12"]
            original, sibling, live = contexts()
            self.assertEqual(original["observed"]["subjects"]["SHOP-12"], credit)
            for candidate in (sibling, live):
                for key in ("head", "delivery", "version"):
                    self.assertEqual(candidate["source"][key], source[key])
                self.assertNotEqual(candidate["source"]["identity"], source["identity"])
                self.assertFalse(candidate["observed"])

            # The standalone command still owns this exact subject, but it has no observation envelope.
            shop.private.unlink()
            standalone = shop.private.with_name("customer-credit.json")
            standalone.write_text(json.dumps(credit))
            standalone.chmod(0o600)
            self.assertEqual(reader.strategy.private_facts("customer-credit"), credit)
            for context in contexts():
                self.assertFalse(context["observed"])
                self.assertFalse(reader.rehearsal.compare(context)["stories"][1]["proposal"]["roles"])

    def test_program_project_and_named_preset_on_the_installed_command(self):
        shop = self.shop
        shop.register()
        snapshot = shop.observe(shop.read()["source"])
        snapshot["subjects"]["SHOP-11"]["program"] = dict(defaults={"autonomy": "autonomous"}, limits={"concurrency": 2})
        shop.save(snapshot)
        inherited = shop.read()
        self.assertEqual(inherited["ready"], ["SHOP-11"])
        self.assertEqual(inherited["stories"][0]["proposal"]["choices"]["autonomy"],
                         dict(value="autonomous", source="program"))
        project = shop.read("--project")["stories"][0]
        self.assertEqual(project["readiness"]["status"], "asks")
        self.assertEqual(project["proposal"]["choices"]["autonomy"], dict(value="guided", source="repository", preset="routine"))
        self.assertEqual(project["proposal"]["concurrency"]["value"], 2)
        careful = shop.read("--preset", "careful")["stories"][0]
        self.assertEqual(careful["proposal"]["choices"], {
            name: dict(value=value, source="delivery", preset="careful")
            for name, value in shop.examples["strategy"]["presets"]["careful"].items()})
        self.assertEqual([item["name"] for item in careful["proposal"]["checks"]],
                         ["tests", "smoke", "independent", "adversarial"])
        self.assertIn("human", careful["asks"]["integration"])
        chat = shop.read("--preset", "careful", plain=True)
        self.assertIn("Standard → Frontier", chat)
        self.assertIn("person must review the evidence", chat)

    def test_verified_host_access_and_owner_only_files_are_required_for_readiness(self):
        shop = self.shop
        shop.register()
        snapshot = shop.observe(shop.read()["source"])
        args = ("--autonomy", "autonomous")
        allowed = shop.read(*args)
        self.assertEqual(allowed["ready"], ["SHOP-11", "SHOP-12"])
        self.assertTrue(all("assign" in row["proposal"]["permissions"] for row in allowed["stories"][:2]))
        shop.private.chmod(0o644)
        denied = shop.read(*args)
        self.assertFalse(denied["ready"])
        self.assertTrue(all(not row["proposal"]["permissions"] for row in denied["stories"]))
        shop.private.chmod(0o600)
        self.assertEqual(shop.read(*args), allowed)
        for key, value, why in (("signIn", "required", "Sign in"), ("installation", "missing", "Install")):
            shop.save(snapshot | {key: value})
            result = shop.read(*args)
            self.assertEqual(result[key], value)
            self.assertIn(why, result["firstDecision"])
            self.assertFalse(result["ready"])
            shop.save(snapshot)
            self.assertEqual(shop.read(*args), allowed)

    def test_satisfied_approvals_and_a_renewed_request_follow_the_resolver(self):
        shop = self.shop
        shop.register()
        reader = shop.reader()
        with contextlib.chdir(shop.root):
            shop.observe(reader.read_context(shop.plan_path, "codex")["source"])
            context = reader.read_context(shop.plan_path, "codex")
        compare, describe = reader.rehearsal.compare, reader.rehearsal.describe
        context["stories"] = context["stories"][:1]
        facts = context["observed"]["subjects"]["SHOP-11"]
        facts["limits"].update(checkpoints=["owner"], checks=["integration"])
        first = compare(context)["stories"][0]["proposal"]
        approvals = ["checkpoint:owner", "strategy", "integration"]
        facts["decisions"] = {key: dict(scope=facts["scope"], actor="maintainer", fresh=True, result="approved",
                                       revision=first["revision"]) for key in approvals}
        current = compare(context)
        self.assertEqual(current["ready"], ["SHOP-11"])
        row = current["stories"][0]
        self.assertIn("integration", row["proposal"]["decisions"]["integration"]["missing"])
        self.assertEqual(row["pending"]["integration"], [])
        self.assertIn("Owner approved", describe(current))
        self.assertIn("Strategy approved", describe(current))
        self.assertIn("Integration approved", describe(current))
        self.assertNotIn("Approve the strategy", describe(current))
        facts["evidence"] = {"integration": dict(scope=facts["scope"], check="integration", fresh=True,
                                               result="passed", role="command", record="run-1")}
        verified = compare(context)["stories"][0]
        self.assertEqual(verified["proposal"]["revision"], first["revision"])
        self.assertNotIn("integration", verified["proposal"]["decisions"]["integration"]["missing"])
        self.assertEqual(verified["pending"], row["pending"])
        del facts["decisions"]["integration"]
        self.assertEqual(compare(context)["stories"][0]["pending"]["integration"], ["integration"])
        facts["decisions"]["integration"] = dict(facts["decisions"]["strategy"])
        del facts["evidence"]
        edited = compare(context, {"preferences": {"intelligence": "quality"}})
        one = edited["stories"][0]
        self.assertFalse(edited["ready"])
        self.assertEqual(one["readiness"]["status"], "asks")
        self.assertEqual(one["pending"]["integration"], approvals)
        delta = next(change for change in one["changes"] if change["kind"] == "pendingApprovals")
        self.assertEqual(delta["before"]["integration"], [])
        self.assertEqual(delta["after"]["integration"], approvals)
        self.assertIn("owner again", describe(edited))
        self.assertIn("strategy again", describe(edited))
        self.assertIn("integration again", describe(edited))
        self.assertEqual(compare(context), current)

        # A human sign-off is also bound to the evidence digest, independently of a same-named command.
        facts["limits"]["checks"] = ["human"]
        critical = {"preferences": {"assurance": "critical"}}
        proposal = compare(context, critical)["stories"][0]["proposal"]
        facts["decisions"]["human"] = dict(facts["decisions"]["strategy"], revision=proposal["revision"],
                                          evidenceDigest=proposal["evidenceDigest"])
        signed = compare(context, critical)["stories"][0]
        self.assertNotIn("human", signed["pending"]["integration"])
        self.assertIn("human", signed["proposal"]["decisions"]["integration"]["missing"])
        facts["evidence"] = {"human": dict(scope=facts["scope"], check="human", fresh=True,
                                         result="passed", role="command", record="run-2")}
        renewed = compare(context, critical)["stories"][0]
        self.assertEqual(renewed["proposal"]["revision"], proposal["revision"])
        self.assertNotEqual(renewed["proposal"]["evidenceDigest"], proposal["evidenceDigest"])
        self.assertIn("human", renewed["pending"]["integration"])

    def test_an_explicit_raise_keeps_its_reason_separate_from_the_financial_floor(self):
        shop = self.shop
        shop.register()
        reader = shop.reader()
        with contextlib.chdir(shop.root):
            shop.observe(reader.read_context(shop.plan_path, "codex")["source"])
            context = reader.read_context(shop.plan_path, "codex")
        compare = reader.rehearsal.compare
        edit = {"preferences": {"intelligence": "economy"}}
        base = compare(context, edit)["stories"][1]
        self.assertEqual(base["riskFloor"], "advanced")
        self.assertEqual(base["minimums"]["executor"], "advanced")
        context["observed"]["subjects"]["SHOP-12"]["task"].update(raiseTo="frontier", reason="Independent audit")
        view = compare(context, edit)
        row = view["stories"][1]
        self.assertEqual(row["riskFloor"], "advanced")
        self.assertEqual(row["minimums"]["executor"], "frontier")
        self.assertEqual(row["raiseReason"], "Independent audit")
        chat = reader.rehearsal.describe(view)
        self.assertIn("Financial risk requires at least Advanced", chat)
        self.assertIn("Raised to Frontier", chat)
        self.assertIn("Independent audit", chat)
        context["observed"]["subjects"]["SHOP-12"]["task"]["raiseTo"] = "fast"
        lower = compare(context, edit)
        self.assertEqual(lower["stories"][1]["minimums"]["executor"], "advanced")
        self.assertNotIn("Raised to Fast", reader.rehearsal.describe(lower))
        context["observed"]["subjects"]["SHOP-12"]["task"]["raiseTo"] = "advanced"
        same = compare(context, edit)
        self.assertEqual(same["stories"][1]["minimums"]["executor"], "advanced")
        self.assertIn("Requested minimum Advanced", reader.rehearsal.describe(same))
        self.assertNotIn("Raised to Advanced", reader.rehearsal.describe(same))

    def test_missing_title_and_omitted_rows_hold_the_whole_preview(self):
        shop = self.shop
        shop.plan.write_text(REHEARSAL_PLAN.replace("title: Sell on credit\n", ""))
        shop.register()
        shop.observe(shop.read()["source"])
        no_heading = shop.read("--autonomy", "autonomous")
        self.assertEqual(no_heading["status"], "blocked")
        self.assertIn("headline", no_heading["firstDecision"])
        self.assertFalse(no_heading["ready"])
        self.assertEqual([row["readiness"]["status"] for row in no_heading["stories"][:2]], ["blocked"] * 2)
        self.assertNotIn("Eligible for recheck", shop.read("--autonomy", "autonomous", plain=True))
        for extra in (0, 1):
            headings = "".join(f"\n### SHOP-{n + 20}. Delivery {n}\n\nLane 4, tier 1, not blocked.\n"
                               for n in range(197 + extra))
            approvals = "".join(f"{n+2}. Confirm handoff {n}.\n" for n in range(99 + extra))
            finish = "".join(f"{n+2}. Confirm delivery {n}.\n" for n in range(29 + extra))
            shop.plan.write_text(REHEARSAL_PLAN.replace("## Approval handoffs", headings + "\n## Approval handoffs")
                                 .replace("## Finish line", approvals + "\n## Finish line") + finish)
            commit(shop.root, "Compare plan boundaries")
            shop.observe(shop.read()["source"])
            view = shop.read("--autonomy", "autonomous")
            if not extra:
                self.assertFalse(view["warnings"])
                self.assertIn("SHOP-11", view["ready"])
            else:
                self.assertFalse(view["ready"])
                self.assertEqual(view["status"], "blocked")
                self.assertEqual([row["readiness"]["status"] for row in view["stories"][:2]], ["blocked"] * 2)
                chat = shop.read("--autonomy", "autonomous", plain=True)
                self.assertNotIn("Eligible for recheck", chat)
                self.assertEqual(chat.count("Incomplete comparison"), 1)
                for notice in ("1 story", "1 finish line", "1 approval"):
                    self.assertIn(notice, " ".join(view["warnings"]))
                    self.assertIn(notice, chat)

    def test_finish_names_come_from_the_preview_not_the_text_only_state_seed(self):
        shop = self.shop
        reader = shop.reader()
        build = reader.flow.build_preview
        text = "The balance agrees with the ledger."

        def preview(*args):
            result, seed = build(*args)
            self.assertNotIn("label", seed["finish"][0])
            result["finish"][0]["label"] = name
            return result, seed

        with contextlib.chdir(shop.root), unittest.mock.patch.object(reader.flow, "build_preview", preview):
            for name, expected in (("Ledger verified", "Ledger verified"), ("Balance … ledger", "Balance … ledger"),
                                   (" ", text), (None, text), ("Finish 1", text), ("Finish line 1", text),
                                   ("finish-1", text)):
                with self.subTest(label=name):
                    project = reader.read_project("HEAD", shop.plan_path, None)
                    self.assertEqual(project["finish"], [dict(label=expected, text=text)])

    def test_live_approval_and_finish_fallbacks_respect_setup_scope_and_keep_all_plan_items(self):
        shop = self.shop
        setup = shop.live_setup()
        extra = "".join(f"- Authorize item {i}.\n" for i in range(1, 101))
        finish = "".join(f"- Confirm item {i}.\n" for i in range(1, 31))
        shop.plan.write_text(REHEARSAL_PLAN.replace("## Finish line", extra + "\n## Finish line") + finish)
        setup["finish"] = [dict(id=f"finish-{i}", text=f"Recorded outcome {i}.") for i in range(1, 32)]
        approvals = shop.compare_setup(setup)
        self.assertEqual(approvals["ready"], ["SHOP-11", "SHOP-12"])
        self.assertFalse(approvals["warnings"])
        self.assertEqual(len(approvals["approvals"]), 101)
        self.assertEqual(approvals["approvals"][-1], dict(text="Authorize item 100.", state="waiting"))
        self.assertEqual(approvals["finish"][-1]["text"], "Recorded outcome 31.")
        setup.pop("finish")
        both = shop.compare_setup(setup)
        self.assertEqual(len(both["approvals"]), 101)
        self.assertEqual(both["approvals"][-1], dict(text="Authorize item 100.", state="waiting"))
        self.assertEqual(len(both["finish"]), 31)
        self.assertEqual(both["finish"][-1]["text"], "Confirm item 30.")
        setup["approvals"] = []
        outcomes = shop.compare_setup(setup)
        self.assertFalse(outcomes["warnings"])
        self.assertFalse(outcomes["approvals"])
        self.assertEqual(len(outcomes["finish"]), 31)
        self.assertEqual(outcomes["finish"][-1]["text"], "Confirm item 30.")
        reader = shop.reader()
        sections = reader.flow.plan_sections(shop.plan.read_text())
        all_items = reader.flow.plan_finish_items(sections)
        named = [dict(text=text, label=f"Result {n}") for n, text in enumerate(all_items, 1)]
        with unittest.mock.patch.object(reader.flow, "drafted_finish", create=True, return_value=named) as producer:
            _, recovered = reader.commitments(setup, sections, {"finish": named[:30]})
            producer.assert_called_once_with(all_items)
            self.assertEqual(recovered, named)
        setup.update(finish=[], approvals=[dict(text="Verify the release.", state="waiting", blocking=True)])
        guarded = shop.compare_setup(setup)
        self.assertEqual(guarded["finish"], [])
        self.assertEqual(guarded["approvals"], setup["approvals"])
        self.assertFalse(guarded["ready"])
        self.assertIn("Verify the release.", guarded["firstDecision"])

    def test_only_the_exact_story_heading_in_stories_can_supply_the_lane_and_review(self):
        shop = self.shop
        shop.flow["review"] = {"lenses": {"lens.data": {"short": "data", "charter": "data.md", "default": False}}}
        (shop.config / "run-delivery.json").write_text(json.dumps(shop.flow))
        (shop.root / "data.md").write_text("Review data handling.")
        shop.register()
        before = ("### SHOP-9. Define the interface used by SHOP-11\n\n"
                  "Lane 3, tier 1, not blocked.\n\n")
        plan = REHEARSAL_PLAN.replace("### SHOP-11.", before + "### SHOP-11.")
        plan = plan.replace("## Units and order", "### SHOP-11. Unrelated note\n\n## Units and order")
        for opening, expected in (("No assignment.", None), ("Lane 1, tier 1, not blocked.", "lane-1")):
            shop.plan.write_text(plan.replace("Lane 1, tier 1, not blocked.", opening + " Lenses: `lens.data`."))
            commit(shop.root, "Read only a matching plan section")
            shop.observe(shop.read()["source"])
            view = shop.read("--autonomy", "autonomous")
            rows = {row["subject"]: row for row in view["stories"]}
            self.assertEqual(rows["SHOP-11"]["lane"], expected)
            self.assertEqual(rows["SHOP-11"]["requestedLenses"], ["lens.data"])
            self.assertIn("lens.data", rows["SHOP-11"]["lenses"])
            self.assertNotIn("lens.data", rows["SHOP-9"]["lenses"])
            self.assertEqual("SHOP-11" in view["ready"], expected is not None)

    def test_duplicate_story_definitions_hold_only_the_ambiguous_assignment_in_both_orders(self):
        shop = self.shop
        shop.register()
        original = "### SHOP-11. Add a category filter\n\nLane 1, tier 1, not blocked."
        other = "### SHOP-11. Show matching categories\n\nNo lane yet."
        detailed = (original.replace("not blocked.", "after SHOP-12. Files: `filter/index.py`.") +
                    "\n\nDone when:\n\n- Results match the category.")
        nested = original + "\n\n#### SHOP-11. Related notes"
        for definitions in ((detailed, other), (other, detailed), (detailed, detailed), (original, other, original),
                            (detailed,), (nested,)):
            shop.plan.write_text(REHEARSAL_PLAN.replace(original, "\n\n".join(definitions)))
            commit(shop.root, "Resolve or introduce duplicate definitions")
            shop.observe(shop.read()["source"])
            view = shop.read("--autonomy", "autonomous")
            first = view["stories"][0]
            if len(definitions) > 1:
                self.assertEqual(view["ready"], ["SHOP-12"])
                self.assertIsNone(first["lane"])
                self.assertIn("duplicate", first["readiness"]["reason"])
                for field in ("after", "waits", "files", "criteria"):
                    self.assertEqual(first[field], [], field)
            elif definitions == (detailed,):
                self.assertEqual(view["ready"], ["SHOP-12"])
                self.assertEqual(first["lane"], "lane-1")
                self.assertEqual(first["after"], ["SHOP-12"])
                self.assertEqual(first["waits"], ["Wait for Record credit on a balance."])
                self.assertEqual(first["files"], ["filter/index.py"])
                self.assertEqual([item["text"] for item in first["criteria"]], ["Results match the category."])
            else:
                self.assertEqual(view["ready"], ["SHOP-11", "SHOP-12"])
                self.assertEqual(first["lane"], "lane-1")

    def test_live_setup_and_active_work_survive_an_edit_and_discard(self):
        shop = self.shop
        (shop.config / "deliveries").mkdir()
        (shop.config / "orchestration.json").write_text(json.dumps(
            dict(alwaysRun=[dict(id="smoke")], selection=dict(guards=["registry", "smoke"]))))
        stories = {"SHOP-11": {"title": "Add a category filter", "lane": "lane-1"},
                   "SHOP-12": {"title": "Record credit on a balance", "lane": "lane-2"},
                   "SHOP-13": {"title": "Show the receipt", "lane": "lane-1", "after": ["SHOP-12"]}}
        setup = dict(schemaVersion="delivery-flow-delivery/1", plan=shop.plan_path, delivery="SHOP-10",
                     approvals=[dict(text="Confirm the limit.", state="waiting", blocking=True)],
                     headline="Live credit", stories=stories,
                     finish=[dict(id="finish-1", text="The legacy goal."),
                             dict(id="finish-2", text="A confirmed sale.", label="Payment confirmed")])
        (shop.config / "deliveries/SHOP-10.json").write_text(json.dumps(setup))
        shop.register()
        planned = [dict(subject=key, stage="building" if key == "SHOP-11" else "planned", **value)
                   for key, value in stories.items()]
        # The recorded reassignment supersedes setup.
        planned[1]["lane"] = "lane-3"
        lanes = [dict(id="lane-" + str(n), title="Work", focus="", state="assigned", waitingOn=None,
                      since="2026-10-21T09:00:00Z") for n in (1, 2, 3)]
        seed = dict(meta={"trackerParent": "SHOP-10"}, planned=planned, lanes=lanes,
                    laneOwnership={"lane-1": ["filter", "receipt"], "lane-2": [], "lane-3": ["credit"]})
        sh(sys.executable, "-B", shop.release.generation / "skills/orchestrate-work/scripts/delivery_state.py",
           "--dir", ".orchestration/lanes/SHOP-10/.orchestration/state", "init", "--headline", "Live credit",
           "--seed", json.dumps(seed),
           cwd=shop.root)
        state = shop.root / ".orchestration/lanes/SHOP-10/.orchestration/state/state.json"
        record = json.loads(state.read_bytes())
        record["meta"]["baseHead"] = "a" * 40
        state.write_text(json.dumps(record))
        target = ("--delivery", "SHOP-10")
        baseline = shop.read(plan=target)
        self.assertEqual(baseline["outcome"]["summary"], "Live credit")
        self.assertCountEqual(baseline["guards"], ["registry", "smoke"])
        self.assertEqual(baseline["finish"], [{"label": "The legacy goal.", "text": "The legacy goal."},
                                              {"label": "Payment confirmed", "text": "A confirmed sale."}])
        self.assertEqual(baseline["stories"][1]["lane"], "lane-3")
        shop.observe(baseline["source"])
        initial = shop.read(plan=target)
        edited = shop.read("--intelligence", "quality", plan=target)
        self.assertEqual(edited["stories"][0], initial["stories"][0])
        self.assertEqual(edited["stories"][0]["readiness"]["status"], "active")
        self.assertIsNone(edited["stories"][0]["proposal"])
        self.assertEqual(edited["stories"][1]["proposal"]["roles"][0]["class"], "frontier")
        self.assertEqual(edited["stories"][1]["readiness"]["status"], "blocked")
        self.assertIn("Confirm the limit.", edited["stories"][1]["readiness"]["reason"])
        self.assertEqual(edited["stories"][2]["readiness"]["status"], "waiting")
        self.assertEqual(shop.read(plan=target), initial)
        self.assertEqual(initial["source"]["target"], "a" * 40)
        setup["approvals"][0]["state"] = "done"
        (shop.config / "deliveries/SHOP-10.json").write_text(json.dumps(setup))
        commit(shop.root, "Confirm the limit")
        shop.observe(shop.read(plan=target)["source"])

        def available(slots=2):
            return shop.read("--autonomy", "autonomous", "--concurrency", str(slots), plan=target)

        ready = available()
        self.assertEqual(ready["ready"], ["SHOP-12"])
        self.assertEqual(available(1)["stories"][1]["readiness"]["status"], "waiting")
        raw = json.loads(state.read_bytes())
        for change, status in (({"hold": dict(reason="Paused", since="2026-10-21T09:00:00Z")}, "waiting"),
                               ({"baseHead": "b" * 40}, "unknown")):
            state.write_text(json.dumps(raw | {"meta": raw["meta"] | change}))
            held = available()
            self.assertFalse(held["ready"])
            self.assertEqual(held["stories"][1]["readiness"]["status"], status)
            self.assertEqual(held["stories"][0], ready["stories"][0])
            if "baseHead" in change:
                self.assertFalse(held["stories"][1]["proposal"]["permissions"])
        state.write_text(json.dumps(raw))
        self.assertEqual(available(), ready)
        state.unlink()
        missing = shop.read(plan=target)
        self.assertNotEqual(ready["source"]["identity"], missing["source"]["identity"])
        self.assertFalse(missing["ready"])
        self.assertFalse(missing["stories"][1]["proposal"]["permissions"])

    def test_legacy_assignment_rows_and_stopped_reassignments_follow_the_lead(self):
        shop = self.shop
        shop.plan.write_text(REHEARSAL_PLAN.replace("title: Sell on credit\n", "")
                             .replace("Lane 1, tier 1, not blocked.", "Lane 1, tier 1, not blocked. Files: `filter`."))
        (shop.config / "deliveries").mkdir()
        stories = {"SHOP-11": dict(title="Add a category filter", lane="lane-1", after=["SHOP-12"]),
                   "SHOP-12": dict(title="Record credit on a balance", lane="lane-3")}
        setup = dict(schemaVersion="delivery-flow-delivery/1", plan=shop.plan_path, delivery="SHOP-10",
                     headline="Credit", stories=stories)
        (shop.config / "deliveries/SHOP-10.json").write_text(json.dumps(setup))
        head = shop.register()
        reader = shop.reader()
        lane = lambda n: dict(id=f"lane-{n}", title="Work", focus="", state="assigned", waitingOn=None,
                              since="2026-10-21T09:00:00Z")
        planned = [dict(subject=k, title=s["title"], lane=s["lane"], stage="planned") for k, s in stories.items()]
        folder = shop.root / ".orchestration/lanes/SHOP-10/.orchestration/state"
        state = reader.flow.state_reader(reader.flow.GENERATION / reader.flow.STATE_TOOL)
        record = state.initial_state("Credit")
        record.update(lanes=[lane(1), lane(2), lane(3)], planned=planned)
        record["meta"]["trackerParent"] = "SHOP-10"
        folder.mkdir(parents=True)
        path = folder / "state.json"
        path.write_text(json.dumps(record))

        def read():
            path.write_text(json.dumps(record))
            return shop.read("--autonomy", "autonomous", "--concurrency", "1", plan=("--delivery", "SHOP-10"))

        shop.observe(read()["source"])
        held = read()
        self.assertEqual(held["ready"], ["SHOP-12"])
        self.assertEqual(held["stories"][0]["after"], ["SHOP-12"])
        self.assertIn("filter", held["stories"][0]["files"])
        self.assertEqual(held["stories"][0]["readiness"]["status"], "waiting")
        planned[0].update(after=[], files=[])
        now = read()
        self.assertEqual(now["stories"][0]["files"], [])
        self.assertEqual(now["ready"], ["SHOP-11"])
        record["lanes"].pop(0)
        unassigned = read()
        self.assertEqual(unassigned["ready"], ["SHOP-12"])
        self.assertIn("assign", unassigned["stories"][0]["readiness"]["reason"])
        record["lanes"].insert(0, lane(1))
        self.assertEqual(read(), now)
        saved = stories.pop("SHOP-11")
        unlisted = shop.compare_setup(setup)
        self.assertEqual(unlisted["ready"], ["SHOP-12"])
        self.assertEqual(unlisted["stories"][0]["readiness"]["status"], "unknown")
        self.assertIn("assign", unlisted["stories"][0]["readiness"]["reason"])
        stories["SHOP-11"] = saved
        self.assertEqual(shop.compare_setup(setup)["ready"], ["SHOP-11", "SHOP-12"])
        stopped = planned.pop(0)
        stopped.update(stage="stopped", assignedLane="lane-2", head=head, syncedHead=None, order=0, checks=[],
                       leadInputs=[], reportedRounds=0, runId=None)
        record.update(queue=[stopped], laneOwnership={"lane-1": [], "lane-2": ["filter"], "lane-3": ["credit"]})
        changed = read()
        self.assertEqual(changed["ready"], ["SHOP-12"])
        work = changed["stories"][1]
        self.assertEqual((work["lane"], work["stage"]), ("lane-2", "stopped"))
        self.assertEqual(work["readiness"]["status"], "blocked")
        self.assertIn("stopped", work["readiness"]["reason"].lower())
        self.assertIsNone(work["proposal"])

    def test_declared_review_and_in_app_proofs_are_fixed_separately_from_strategy(self):
        shop = self.shop
        shop.plan.write_text(REHEARSAL_PLAN.replace("Lane 1, tier 1, not blocked.",
                             "Lane 1, tier 1, not blocked. Lenses: `lens.data`."))
        shop.flow.update(inApp=rehearsal_adapter(),
                         review={"lenses": {"lens.data": {"short": "data", "charter": "data.md", "default": False},
                                            "lens.audit": {"short": "audit", "charter": "audit.md"},
                                            "lens.design": {"short": "design", "charter": "design.md", "use": ["plan"]}}})
        for name in ("data", "audit", "design"):
            (shop.root / (name + ".md")).write_text(f"Review {name}.")
        (shop.config / "run-delivery.json").write_text(json.dumps(shop.flow))
        (shop.config / "deliveries").mkdir()
        story = dict(title="Add a category filter", lane="lane-1", lenses=["lens.data"],
                     pinned=["/api/item$", "/api/other$"], evidence="video")
        setup = dict(schemaVersion="delivery-flow-delivery/1", delivery="SHOP-10", plan=shop.plan_path,
                     headline="Delivery", stories={"SHOP-11": story})
        (shop.config / "deliveries/SHOP-10.json").write_text(json.dumps(setup))
        shop.register()
        first, other, _ = shop.read()["stories"]
        self.assertIn("lens.data", first["lenses"])
        self.assertNotIn("lens.data", other["lenses"])
        self.assertNotIn("lens.design", other["lenses"])
        self.assertIn("lens.audit", first["lenses"])
        self.assertIn("lens.audit", other["lenses"])
        target = ("--delivery", "SHOP-10")
        row = shop.read(plan=target)["stories"][0]
        flow = shop.reader().flow
        conf = types.SimpleNamespace(stories=setup["stories"], story_lenses=[*flow.MANDATED_LENSES, "lens.data", "lens.audit"],
                                     on_request={"lens.data"}, in_app=True)
        conf.requirements = lambda key: flow.Config.requirements(conf, key)
        self.assertEqual(row["lenses"], flow.default_lenses(conf, "SHOP-11")[0])
        self.assertEqual(row["proofs"], flow.plan_proofs(conf, "SHOP-11"))
        self.assertEqual([req["mode"] for req in row["inApp"]], [r["mode"] for r in conf.requirements("SHOP-11")])
        self.assertEqual([req.get("request") for req in row["inApp"]], [None, None, 1, 2])
        self.assertTrue(all("request" not in item for item in row["inApp"][:2]))
        chat = shop.read(plan=target, plain=True).lower()
        for word in ("data", "audit", "hold · any arguments", "fail · any arguments",
                     "any · request 1", "any · request 2", "clip"):
            self.assertIn(word, chat)
        for pattern in story["pinned"]:
            self.assertNotIn(pattern, chat)
            self.assertNotIn(pattern, json.dumps(row))
        shop.plan.write_text(shop.plan.read_text().replace("lens.data", "lens.unknown"))
        commit(shop.root, "Unknown requested review")
        shop.observe(shop.read()["source"])
        unresolved = shop.read("--autonomy", "autonomous")
        self.assertNotIn("SHOP-11", unresolved["ready"])
        self.assertIn("review", unresolved["stories"][0]["readiness"]["reason"].lower())

    def test_only_a_committed_regular_charter_can_confirm_a_selected_review(self):
        shop = self.shop
        setup = shop.live_setup()
        shop.flow["review"] = {"lenses": {"lens.data": {"short": "data", "charter": "data.md", "default": False}}}
        setup["stories"]["SHOP-11"]["lenses"] = ["lens.data"]
        shop.plan.write_text(REHEARSAL_PLAN.replace("Lane 1, tier 1, not blocked.",
                                                   "Lane 1, tier 1, not blocked. Lenses: `lens.data`."))
        charter = shop.root / "data.md"
        flow = shop.reader().flow
        for kind in ("missing", "link", "restored"):
            if kind == "link":
                charter.symlink_to(shop.plan)
            if kind == "restored":
                charter.unlink()
                charter.write_text("Review data handling.")
            live = shop.compare_setup(setup)
            if kind == "missing":
                with self.assertRaisesRegex(flow.Stop, "charter"):
                    shop.lead_config(flow)
                charter.write_text("Uncommitted local draft.")
            else:
                self.assertIn("lens.data", shop.lead_config(flow).story_lenses)
            shop.observe(shop.read()["source"])
            planned = shop.read("--autonomy", "autonomous")
            if kind == "missing":
                charter.unlink()
            for view in (live, planned):
                row = view["stories"][0]
                self.assertEqual(row["requestedLenses"], ["lens.data"])
                if kind == "restored":
                    self.assertEqual(view["ready"], ["SHOP-11", "SHOP-12"])
                    self.assertNotIn("reviewProblem", row)
                elif kind == "link":
                    self.assertEqual(view["ready"], ["SHOP-12"])
                    self.assertIn("charter", row["readiness"]["reason"])
                else:
                    self.assertFalse(view["ready"])
                    self.assertEqual(view["status"], "blocked")
                    self.assertIn("charter", view["firstDecision"])
                    self.assertEqual([s["readiness"]["status"] for s in view["stories"][:2]], ["blocked"] * 2)

    def test_a_missing_default_or_unrequested_charter_blocks_setup_but_preserves_active_work(self):
        shop = self.shop
        setup = shop.live_setup()
        flow = shop.reader().flow
        charter = shop.root / "private-review-location.md"
        spec = dict(short="data", charter=charter.name)
        (shop.root / "audit.md").write_text("Review change history.")
        shop.flow["review"] = {"lenses": {"lens.audit": dict(short="audit", charter="audit.md"),
                                          "lens.data": spec}}
        for selection in ("default", "requested-only", "plan-only"):
            if selection == "requested-only":
                spec["default"] = False
            elif selection == "plan-only":
                spec.pop("default")
                spec["use"] = ["plan"]
            denied = shop.compare_setup(setup)
            with self.assertRaisesRegex(flow.Stop, "charter"):
                shop.lead_config(flow)
            self.assertFalse(denied["ready"])
            self.assertEqual(denied["status"], "blocked")
            self.assertIn("charter", denied["firstDecision"])
            self.assertNotIn(charter.name, json.dumps(denied))
            for row in denied["stories"]:
                self.assertEqual(row["requestedLenses"], [])
                self.assertIn("lens.audit", row["lenses"])
                self.assertEqual("lens.data" in row["lenses"], selection == "default")
                self.assertEqual(row["readiness"]["status"], "blocked")
            if selection == "default":
                charter.symlink_to("audit.md")
                linked = shop.compare_setup(setup)
                self.assertIn("lens.data", shop.lead_config(flow).story_lenses)
                self.assertFalse(linked["ready"])
                self.assertNotIn(charter.name, json.dumps(linked))
                for row in linked["stories"]:
                    self.assertEqual(row["requestedLenses"], [])
                    self.assertIn("lens.data", row["lenses"])
                    self.assertEqual(row["readiness"]["status"], "unknown")
                    self.assertIn("charter", row["readiness"]["reason"])
                charter.unlink()
            if selection == "requested-only":
                shop.observe(shop.read()["source"])
                self.assertFalse(shop.read("--autonomy", "autonomous")["ready"])
                path = shop.root / ".orchestration/lanes/SHOP-10/.orchestration/state/state.json"
                original = path.read_bytes()
                record = json.loads(original)
                record["planned"][0]["stage"] = "building"
                path.write_text(json.dumps(record))
                active = shop.read(plan=("--delivery", "SHOP-10"))
                self.assertEqual(active["stories"][0]["readiness"]["status"], "active")
                self.assertIsNone(active["stories"][0]["proposal"])
                self.assertEqual(active["stories"][1]["readiness"]["status"], "blocked")
                path.write_bytes(original)
            charter.write_text("Review the setup.")
            restored = shop.compare_setup(setup)
            self.assertIn("lens.data", shop.lead_config(flow).lenses)
            self.assertEqual(restored["ready"], ["SHOP-11", "SHOP-12"])
            charter.unlink()

    def test_conflicting_in_app_lease_blocks_the_repository_only_when_the_binding_names_leases(self):
        shop = self.shop
        setup = shop.live_setup()
        setup["stories"]["SHOP-11"]["inApp"] = "loaded"
        flow = shop.reader().flow
        adapter = shop.flow["inApp"] = rehearsal_adapter()
        adapter.pop("lease")
        self.assertEqual(shop.compare_setup(setup)["ready"], ["SHOP-11", "SHOP-12"])
        self.assertEqual(shop.lead_config(flow).in_app, adapter)
        leases = [{"id": "other-session"}, {"id": "app-session"}]
        (shop.config / "orchestration.json").write_text(json.dumps({"leases": leases}))
        for which in (None, "wrong-private-lease", "app-session", "other-session"):
            if which:
                adapter["lease"] = which
            result = shop.compare_setup(setup)
            if which in ("app-session", "other-session"):
                self.assertEqual(shop.lead_config(flow).in_app, adapter)
                self.assertEqual(result["ready"], ["SHOP-11", "SHOP-12"])
            else:
                with self.assertRaisesRegex(flow.Stop, "lease"):
                    shop.lead_config(flow)
                self.assertEqual(result["status"], "blocked")
                self.assertFalse(result["ready"])
                self.assertEqual([r["readiness"]["status"] for r in result["stories"]], ["blocked"] * 2)
                self.assertIn("lease", result["firstDecision"])
                self.assertNotIn("wrong-private-lease", json.dumps(result))

    def test_live_checks_observe_disabled_and_unavailable_runners_and_keep_variants_private(self):
        shop = self.shop
        setup = shop.live_setup()
        subject = setup["stories"]["SHOP-11"]
        pattern = "https://example.invalid/private-sentinel"
        rejected = "https://example.invalid/rejected-private-sentinel"
        target = ("--delivery", "SHOP-10")

        def check_privacy(view):
            chat = shop.read(plan=target, plain=True)
            for value in (pattern, rejected, "private-build", "private-serve", "private-check", "private-adapter",
                          "shell-sentinel", "--fail-body", "private-argument", "other-private"):
                self.assertNotIn(value, chat)
                self.assertNotIn(value, json.dumps(view))
            return chat

        subject["pinned"] = [pattern]
        runner = rehearsal_adapter()
        shop.flow["inApp"] = runner
        self.assertEqual(shop.compare_setup(setup)["ready"], ["SHOP-11", "SHOP-12"])
        del shop.flow["inApp"]
        blocked = shop.compare_setup(setup)
        self.assertEqual(blocked["ready"], ["SHOP-12"])
        self.assertIn("in-app", blocked["stories"][0]["readiness"]["reason"])
        self.assertIn("in-app", check_privacy(blocked))
        for disabled in ("none", []):
            subject["inApp"] = disabled
            free = shop.compare_setup(setup)
            self.assertEqual(free["ready"], ["SHOP-11", "SHOP-12"])
            self.assertEqual(free["stories"][0]["inApp"], [])
        shop.flow["inApp"] = runner
        subject["inApp"] = [dict(mode="fail", pattern=rejected, args=["private-argument"])]
        invalid = shop.compare_setup(setup)
        self.assertEqual(invalid["ready"], ["SHOP-12"])
        self.assertIn("in-app", invalid["stories"][0]["readiness"]["reason"])
        self.assertIn("in-app", check_privacy(invalid))
        check = dict(mode="fail", pattern=pattern)
        args = ["--fail-body", "", "shell-sentinel &", "private-argument"]
        subject["inApp"] = [check, dict(check, args=[]), dict(check, args=args), dict(check, args=["other-private"])]
        setup["stories"]["SHOP-12"].update(pinned=[pattern], inApp=[check])
        (shop.config / "deliveries/SHOP-20.json").write_text(json.dumps(setup | {"delivery": "SHOP-20"}))
        restored = shop.compare_setup(setup)
        self.assertEqual(restored["ready"], ["SHOP-11", "SHOP-12"])
        checks = restored["stories"][0]["inApp"]
        self.assertEqual([r["arguments"] for r in checks], ["unrestricted", "none", "specified", "specified"])
        self.assertEqual([r["position"] for r in checks], [1, 2, 3, 4])
        self.assertEqual(len({r["reference"] for r in checks}), 4)
        self.assertNotEqual(checks[0]["reference"], restored["stories"][1]["inApp"][0]["reference"])
        self.assertEqual(shop.read("--intelligence", "quality", plan=target)["stories"][0]["inApp"], checks)
        reader = shop.reader()
        head = restored["source"]["head"]
        with contextlib.chdir(shop.root):
            first, second = [reader.read_project(head, None, key, shop.flow)["rows"]["SHOP-11"]["inApp"]
                             for key in ("SHOP-10", "SHOP-20")]
        self.assertEqual(first, checks)
        for a, b in zip(first, second, strict=True):
            self.assertNotEqual(a["reference"], b["reference"])
            self.assertEqual(a | {"reference": b["reference"]}, b)
        chat = check_privacy(restored)
        for detail in ("request 1", "any arguments", "no arguments", "setup check 3", "setup check 4",
                       "setup check 3 · fail · request 1 · specified arguments"):
            self.assertIn(detail, chat)
        subject["inApp"][-1]["args"] = ["different-private"]
        changed = shop.compare_setup(setup)
        self.assertNotEqual(changed["stories"][0]["inApp"][-1]["reference"], checks[-1]["reference"])

    def test_required_video_and_loaded_checks_hold_only_the_story_missing_adapter_inputs(self):
        shop = self.shop
        setup = shop.live_setup()
        first = setup["stories"]["SHOP-11"]
        first.update(inApp="none", pinned=["private-request"])
        self.assertEqual(shop.compare_setup(setup)["ready"], ["SHOP-11", "SHOP-12"])
        first["evidence"] = "video"
        without_adapter = shop.compare_setup(setup)
        self.assertEqual(without_adapter["ready"], ["SHOP-12"])
        self.assertIn("clip", without_adapter["stories"][0]["proofs"])
        self.assertIn("in-app", without_adapter["stories"][0]["readiness"]["reason"])
        runner = shop.flow["inApp"] = rehearsal_adapter()
        baseline = runner.pop("baseline")
        for declared in (False, True):
            if declared:
                runner["baseline"] = ""
            missing = shop.compare_setup(setup)
            self.assertEqual(missing["ready"], ["SHOP-12"])
            self.assertIn("baseline", missing["stories"][0]["readiness"]["reason"])
        runner["baseline"] = baseline
        self.assertEqual(shop.compare_setup(setup)["ready"], ["SHOP-11", "SHOP-12"])
        del first["evidence"]
        first["inApp"] = "loaded"
        del runner["baseline"]
        self.assertEqual(shop.compare_setup(setup)["ready"], ["SHOP-11", "SHOP-12"])
        for name in ("serve", "check"):
            command = runner.pop(name)
            unavailable = shop.compare_setup(setup)
            self.assertEqual(unavailable["ready"], ["SHOP-12"])
            self.assertIn(name, unavailable["stories"][0]["readiness"]["reason"])
            runner[name] = command
        self.assertEqual(shop.compare_setup(setup)["ready"], ["SHOP-11", "SHOP-12"])

    def test_each_required_in_app_input_is_descriptive_and_independently_restorable(self):
        reader = self.shop.reader()
        subject = "SHOP-11"

        def describe(story, runner):
            rows = {subject: {}}
            reader.fixed_requirements(rows, {subject: story}, {"inApp": runner}, "HEAD", "SHOP-10")
            return rows[subject]

        cases = [("port", value) for value in (0, -1, True, 65536, "4201", 4201.5)]
        invalid_paths = ("", " ", "private-\0", [], None)
        cases.extend((name, value) for name in ("build.artifact", "lock") for value in invalid_paths)
        for command in ("build", "serve", "check"):
            cases.extend((command, value) for value in ({}, [], None))
            cases.extend((command + ".argv", value) for value in
                         ([], [""], [" ", "ok"], ["unsafe", 7], ["unsafe", "ok", "private-\0"], "unsafe"))
        with unittest.mock.patch.object(subprocess, "Popen", side_effect=AssertionError), \
                unittest.mock.patch.object(socket, "socket", side_effect=AssertionError), \
                unittest.mock.patch.object(reader.flow, "load_harness", side_effect=AssertionError), \
                unittest.mock.patch.object(reader.flow, "stamped", side_effect=AssertionError):
            def check_refusal(denied, restored):
                runner = rehearsal_adapter()
                with self.subTest(denied=denied):
                    held = describe(denied, runner)
                    self.assertIn("in-app", held.get("reviewProblem", ""))
                    self.assertNotIn("private-", json.dumps(held))
                    self.assertNotIn("reviewProblem", describe(restored, runner))

            pin = "private-request"
            for required in ("checks", [dict(mode="hold")], [dict(mode="fail")],
                             [dict(mode="loaded"), dict(mode="fail")]):
                check_refusal({"inApp": required}, {"inApp": required, "pinned": [pin]})
            check_refusal({"inApp": [dict(mode="loaded", pattern=pin)], "pinned": [pin]},
                          {"inApp": [dict(mode="loaded")], "pinned": [pin]})
            arguments = [("--private-token", "--private-choice"), ("private-\0", "private-target")]
            for flag in reader.flow.SPEC_FLAGS:
                arguments.extend(((flag, "--choice"), (flag + "=private-target", "private-target")))
            for rejected, permitted in arguments:
                for before in ([], ["--choice"]):
                    for after in ([], ["private-target"]):
                        check_refusal({"inApp": [dict(mode="loaded", args=[*before, rejected, *after])]},
                                      {"inApp": [dict(mode="loaded", args=[*before, permitted, *after])]})
            for story in ({"inApp": "loaded"}, {"inApp": "none", "evidence": "video"}):
                runner = rehearsal_adapter()
                complete = describe(story, runner)
                self.assertNotIn("reviewProblem", complete)
                for port in (1, 65535):
                    self.assertEqual(describe(story, runner | {"port": port}), complete)
                for value in invalid_paths:
                    result = describe(story, runner | {"baseline": value})
                    self.assertEqual("reviewProblem" in result, "evidence" in story)
                    self.assertNotIn("private-", json.dumps(result))
                for field, broken in cases:
                    with self.subTest(story=story, field=field, broken=broken):
                        parent, _, name = field.rpartition(".")
                        collection = runner[parent] if parent else runner
                        value = collection.pop(name)
                        try:
                            for case in ("missing", "invalid"):
                                if case == "invalid":
                                    collection[name] = broken
                                held = describe(story, runner)
                                self.assertIn("in-app", held.get("reviewProblem", ""))
                                self.assertNotIn("private-", json.dumps(held))
                        finally:
                            collection[name] = value
                        self.assertEqual(describe(story, runner), complete)

    def test_the_installed_setup_finds_its_record_and_refuses_ambiguity_and_redirects(self):
        release = self.shop.release
        fx = Fixture(release.generation, release.receipt)
        self.addCleanup(fx.close)
        (fx.main / "docs/plan.md").write_text(REHEARSAL_PLAN)
        commit(fx.main, "Credit plan")
        fx.env["RUN_DELIVERY_LOCAL"] = "1"
        code, message = fx.flow("lead-setup", "SHOP-10", "--plan", "docs/plan.md", "--base", "feature/FX-1",
                                "--no-authority", cwd=fx.main)
        self.assertEqual(code, 0, message)
        commit(fx.main, "Credit setup")
        code, message = fx.flow("--delivery", "SHOP-10", "lead-init", cwd=fx.main)
        self.assertEqual(code, 0, message)
        lead = fx.main / "lanes/SHOP-10/.orchestration/state"
        apart = fx.main / ".orchestration/deliveries/SHOP-10/.orchestration/state"
        self.assertTrue((lead / "state.json").is_file())
        self.assertFalse((fx.main / "lanes/SHOP-10/.git").exists())
        self.shop.root = fx.main
        target = ("--delivery", "SHOP-10")
        known = self.shop.read(plan=target)
        self.assertEqual([row["stage"] for row in known["stories"]], ["planned"] * 3)
        self.assertFalse(known["warnings"])
        shutil.copytree(lead, apart)
        ambiguous = self.shop.read(plan=target)
        self.assertTrue(ambiguous["warnings"])
        self.assertTrue(all(row["stage"] == "unknown" for row in ambiguous["stories"]))
        shutil.rmtree(lead)
        self.assertEqual(self.shop.read(plan=target), known)
        lead.symlink_to(apart)
        self.assertTrue(self.shop.read(plan=target)["warnings"])
        lead.unlink()
        self.shop.env["DELIVERY_STATE"] = str(apart)
        self.assertTrue(self.shop.read(plan=target)["warnings"])

    def test_chat_names_each_changed_check_and_missing_authority_without_repeating_the_rules(self):
        shop = self.shop
        shop.register()
        shop.observe(shop.read()["source"])
        chat = shop.read("--assurance", "thorough", plain=True)
        self.assertEqual(chat.count("No extra assignment approval."), 1)
        self.assertNotIn("runs within the grant", chat)
        self.assertNotIn("Selected consultations", chat)
        self.assertIn("Approval needed", chat)
        self.assertIn("Reviewer availability unverified", chat)
        segments = re.split(r"\nLane [12] · ", chat)
        self.assertEqual(len(segments), 4)
        self.assertEqual(chat.count("independent review of the highest-risk change"), 1)
        self.assertIn("Added — independent review", segments[0])
        self.assertEqual(chat.count("Approve the strategy"), 1)
        for part in segments[1:]:
            self.assertIn("Still required — tests", part)
        self.assertIn("Authority unverified.", segments[-1])
        self.assertNotIn("smoke", segments[-1])
        self.assertIn("smoke", segments[1])

    def test_only_fresh_independent_evidence_for_the_actual_route_and_operator_counts(self):
        shop = self.shop
        shop.register()
        source = shop.read()["source"]
        snapshot = shop.observe(source)
        proof = dict(recipient="maintainer", route=source["route"], record="receipt", independent=True,
                     observedAt=int(time.time()), result="reached", exitCode=0)
        for delta in ({"recipient": "other"}, {"recipient": None}, {"route": "other"},
                      {"observedAt": 1}, {"independent": False}, {"record": ""}, {"result": "sent"},
                      {"observedAt": int(time.time()) + 300},
                      {"observedAt": int(time.time()) - 60, "expiresAt": int(time.time()) - 1}):
            with self.subTest(delta=delta):
                shop.save(snapshot | {"notification": proof | delta})
                notice = shop.read()["notifications"]
                self.assertFalse(notice["verified"])
                self.assertEqual(notice["status"], "unverified")
                self.assertIn("monitor", notice["guidance"])
        shop.save(snapshot | {"actor": "outside", "notification": proof | {"recipient": "outside"}})
        outsider = shop.read()["notifications"]
        self.assertEqual(outsider["status"], "unverified")
        self.assertIn("monitor", outsider["guidance"])
        for state in ("failed", "no-listener", "reached"):
            shop.save(snapshot | {"notification": proof | {"result": state}})
            notice = shop.read()["notifications"]
            self.assertEqual(notice["verified"], state == "reached")
            self.assertEqual(notice["status"], "verified" if state == "reached" else state)
        del shop.flow["messaging"]
        (shop.config / "run-delivery.json").write_text(json.dumps(shop.flow))
        commit(shop.root, "No messaging adapter")
        disconnected = shop.read()
        self.assertEqual(disconnected["notifications"]["status"], "absent")
        snapshot = shop.observe(disconnected["source"])
        shop.save(snapshot | {"leadWake": True})
        self.assertEqual(shop.read()["notifications"]["status"], "lead-only")

    def test_zero_measurement_is_distinct_from_unavailable_and_an_incomplete_estimate(self):
        shop = self.shop
        shop.register()
        snapshot = shop.observe(shop.read()["source"])
        snapshot["meter"] = {"value": 0, "unit": "USD", "coverage": "partial"}
        shop.save(snapshot)
        basis = shop.read()
        self.assertEqual(basis["cost"]["meter"], {"status": "measured", **snapshot["meter"]})
        estimate = dict(source="approved rate sheet", range=[0, 2], coverage="executor only", unit="USD")
        snapshot["estimate"] = dict(estimate, revision=basis["revision"])
        shop.save(snapshot)
        self.assertEqual(shop.read()["cost"]["estimate"], estimate)
        self.assertIsNone(shop.read("--intelligence", "quality")["cost"]["estimate"])
        for bounds in ([2, 1], [-1, 2]):
            shop.save(snapshot | {"estimate": snapshot["estimate"] | {"range": bounds}})
            result = shop.read()["cost"]
            self.assertIsNone(result["estimate"])
            self.assertEqual(result["missing"], ["range"])
        for key in ("source", "range", "coverage"):
            shop.save(snapshot | {"estimate": {k: v for k, v in snapshot["estimate"].items() if k != key}})
            result = shop.read()["cost"]
            self.assertIsNone(result["estimate"])
            self.assertEqual(result["missing"], [key])
        shop.save(snapshot | {"meter": "unavailable"})
        self.assertEqual(shop.read()["cost"]["meter"], {"status": "unavailable"})

    def test_every_edit_is_pure_and_holds_the_same_scope(self):
        shop = self.shop
        shop.register()
        reader = shop.reader()
        with contextlib.chdir(shop.root):
            shop.observe(reader.read_context(shop.plan_path, "codex")["source"])
            before = files_of(shop.root)
            with unittest.mock.patch.object(reader.flow, "draft_delivery", side_effect=AssertionError), \
                    unittest.mock.patch.object(reader.flow, "setup_tracker_snapshot", side_effect=AssertionError), \
                    unittest.mock.patch.object(reader.model, "pin", side_effect=AssertionError), \
                    unittest.mock.patch.object(reader.model, "assignment", side_effect=AssertionError), \
                    unittest.mock.patch.object(socket, "create_connection", side_effect=AssertionError):
                source = reader.read_context(shop.plan_path, "codex")
                initial = json.dumps(source)
                with unittest.mock.patch.object(subprocess, "Popen", side_effect=AssertionError):
                    for axis, choices in reader.strategy.AXES.items():
                        for choice in choices:
                            with self.subTest(axis=axis, choice=choice):
                                edit = {"preferences": {axis: choice}}
                                view = reader.rehearsal.compare(source, edit)
                                for story in view["stories"][:2]:
                                    self.assertEqual(story["proposal"]["choices"][axis],
                                                     {"value": choice, "source": "delivery"})
                                    self.assertEqual(story["proposal"]["scope"], story["before"]["scope"])
                                    self.assertIn(axis, [change["kind"] for change in story["changes"]])
                                    facts = source["observed"]["subjects"][story["subject"]]
                                    self.assertEqual(story["capacity"], facts["capacity"])
                                    self.assertEqual(story["capabilities"][0]["capabilities"], ["read", "tools", "write"])
                                    changes = {item["kind"]: (item["before"], item["after"]) for item in story["changes"]}
                                    old, new = story["before"], story["proposal"]
                                    for kind in ("roles", "checks"):
                                        if old[kind] != new[kind]:
                                            self.assertEqual(changes[kind], (old[kind], new[kind]))
                                    for key, prior in old["decisions"].items():
                                        wanted = new["decisions"][key]["approvals"]
                                        if prior["approvals"] != wanted:
                                            self.assertEqual(changes[key], (prior["approvals"], wanted))
                                if choice == "quality":
                                    first = view["stories"][0]
                                    self.assertEqual(view["firstDecision"], first["title"] + " — Approve the strategy.")
                                    self.assertEqual([first[k]["roles"][0]["class"] for k in ("before", "proposal")],
                                                     ["standard", "frontier"])
                                elif choice == "critical":
                                    first = view["stories"][0]
                                    self.assertEqual(first["asks"]["integration"], ["strategy", "integration", "human"])
                                    self.assertEqual([c["name"] for c in first["proposal"]["checks"]],
                                                     ["tests", "smoke", "independent", "adversarial"])
                                stale = reader.rehearsal.compare(source, edit, expected="older")
                                self.assertEqual((stale["status"], stale["ready"]), ("stale", []))
                    auto = {"preferences": {"autonomy": "autonomous"}}
                    active = reader.rehearsal.compare(source, auto, expected=source["sourceRevision"])
                    self.assertEqual(active["ready"], ["SHOP-11", "SHOP-12"])
                    self.assertFalse(active["stale"])
                    expired = reader.rehearsal.compare(source, auto, expected="older")
                    self.assertFalse(expired["ready"])
                    for row in active["stories"][:2]:
                        self.assertEqual(row["readiness"]["status"], "eligible")
                    for row in expired["stories"][:2]:
                        self.assertEqual(row["readiness"]["status"], "stale")
                    for change, status in (({"available": []}, "unavailable"), ({"capabilities": []}, "blocked")):
                        denied = json.loads(initial)
                        for facts in denied["observed"]["subjects"].values():
                            facts["live"][0].update(change)
                        prior = reader.rehearsal.compare(denied, auto)
                        self.assertEqual(prior["stories"][0]["readiness"]["status"], status)
                        self.assertFalse(prior["ready"])
                        self.assertFalse(reader.rehearsal.compare(denied, auto, expected="older")["ready"])
                        self.assertFalse(reader.rehearsal.compare(denied, {"preferences": {"intelligence": "quality"}})["ready"])
                        self.assertEqual(reader.rehearsal.compare(denied, auto), prior)
                    for injected in ("policy", "grant", "actor", "observed", "delivery", "facts", "decisions"):
                        with self.assertRaises(ValueError):
                            reader.rehearsal.compare(source, {injected: "data"})
                self.assertEqual(json.dumps(source), initial)
                self.assertEqual(files_of(shop.root), before)

    def test_capability_denials_and_missing_evidence_remain_distinct(self):
        shop = self.shop
        shop.register()
        reader = shop.reader()
        with contextlib.chdir(shop.root):
            shop.observe(reader.read_context(shop.plan_path, "codex")["source"])
            source = reader.read_context(shop.plan_path, "codex")

        def row(context):
            return reader.rehearsal.compare(context, {"preferences": {"autonomy": "autonomous"}})["stories"][0]

        self.assertEqual(row(source)["readiness"]["status"], "eligible")
        request = dict(text="Sign off.", state="waiting", blocking=True)
        self.assertEqual(row(source | {"approvals": [request]})["readiness"]["status"], "blocked")
        self.assertEqual(row(source | {"approvals": [request | {"state": "done"}]})["readiness"]["status"], "eligible")
        for mode in ("off", "observe"):
            context = source | {"policy": source["policy"] | {"mode": mode}}
            inherited = reader.rehearsal.compare(context)
            self.assertEqual(inherited["advice"], "unsupported")
            self.assertEqual(inherited["stories"][0]["proposal"]["execution"], "inherited")
            self.assertEqual("model" in inherited["stories"][0]["proposal"]["roles"][0], mode == "observe")
        for delta, reason in (({"installation": "missing"}, "Install"), ({"signIn": "required"}, "Sign in")):
            self.assertIn(reason, row(source | delta)["readiness"]["reason"])
        original = json.dumps(source)
        context = json.loads(original)
        facts = context["observed"]["subjects"]["SHOP-11"]
        facts["grant"]["permissions"].remove("assign")
        self.assertEqual(row(context)["readiness"]["status"], "blocked")
        del facts["grant"]
        self.assertEqual(row(context)["readiness"]["status"], "unknown")
        extra = json.loads(original)
        extra["stories"][0]["addedRisks"] = ["financial"]
        protected = row(extra)
        self.assertEqual(protected["minimums"]["executor"], "advanced")
        self.assertFalse(protected["proposal"]["permissions"])
        self.assertFalse(protected["proposal"]["decisions"]["assignment"]["eligible"])
        limited = reader.rehearsal.compare(source, {"preferences": {"autonomy": "autonomous", "concurrency": 1}})
        self.assertEqual(limited["ready"], ["SHOP-11"])
        self.assertEqual(limited["stories"][1]["readiness"]["status"], "waiting")
        for change, status in (({"available": []}, "unavailable"), ({"capabilities": []}, "blocked"),
                               ({"role": "planner"}, "unknown"), ({"fresh": False}, "unknown"),
                               ({"host": "claude-code"}, "unknown"), ({"surface": "other"}, "unknown")):
            context = json.loads(original)
            context["observed"]["subjects"]["SHOP-11"]["live"][0].update(change)
            self.assertEqual(row(context)["readiness"]["status"], status, change)
        for result in ("partial", "timeout", "unavailable", "refused", "rate-limited", "passed"):
            facts = source["observed"]["subjects"]["SHOP-11"]
            facts["evidence"] = {"tests": dict(scope=facts["scope"], check="tests", fresh=True,
                                               role="command", record="run", result=result)}
            record = row(source)
            self.assertEqual(record["coverage"]["checks"][0]["status"], result)
            self.assertEqual(record["coverage"]["status"], "incomplete")  # smoke is missing
            self.assertIn("smoke", record["proposal"]["decisions"]["integration"]["missing"])
        facts["evidence"]["smoke"] = facts["evidence"]["tests"] | {"check": "smoke", "record": "smoke-run"}
        self.assertEqual(row(source)["coverage"]["status"], "complete")
        facts["evidence"]["smoke"]["result"] = "partial"
        self.assertEqual(row(source)["coverage"]["status"], "incomplete")
        facts["evidence"]["smoke"]["result"] = "passed"
        self.assertEqual(row(source)["coverage"]["status"], "complete")
        source["stories"][0]["addedRisks"] = ["financial"]
        fresh = row(source)["coverage"]
        self.assertEqual(fresh["status"], "incomplete")
        self.assertEqual([c["status"] for c in fresh["checks"]], ["missing", "missing"])

    def test_a_table_only_lane_does_not_qualify_an_assignment_and_no_installation_is_distinct(self):
        shop = self.shop
        shop.plan.write_text(REHEARSAL_PLAN.replace("Lane 1, tier 1, not blocked.", "No lane sentence."))
        shop.register()
        shop.observe(shop.read()["source"])
        one, two, _ = shop.read("--autonomy", "autonomous")["stories"]
        self.assertIsNone(one["lane"])
        self.assertIn("confirm the lane", one["readiness"]["reason"])
        self.assertEqual(two["readiness"]["status"], "eligible")
        (shop.root / ".agent-skills/active.json").unlink()
        view = shop.read("--autonomy", "autonomous")
        self.assertEqual(view["installation"], "missing")
        self.assertFalse(view["ready"])


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class PairedPresentationTests(unittest.TestCase):
    def test_only_the_foreground_owner_of_the_same_terminal_can_confirm_a_request(self):
        dashboard = RehearsalCheckout(self).reader().preview_dashboard
        stdin = types.SimpleNamespace(isatty=lambda: True, fileno=lambda: 4)
        stdout = types.SimpleNamespace(isatty=lambda: True, fileno=lambda: 5)
        streams = types.SimpleNamespace(stdin=stdin, stdout=stdout)
        names = {4: "operator", 5: "operator"}
        device = types.SimpleNamespace(st_uid=21)
        group = 12
        terminal = types.SimpleNamespace(name="posix", ttyname=names.__getitem__, tcgetpgrp=lambda fd: group,
                                         getpgrp=lambda: 12, fstat=lambda fd: device, geteuid=lambda: 21)
        patch = unittest.mock.patch
        with patch.object(dashboard, "sys", streams), patch.object(dashboard, "os", terminal):
            self.assertTrue(dashboard.terminal())
            names[5] = "elsewhere"
            self.assertFalse(dashboard.terminal())
            names[5] = "operator"
            group = 13
            self.assertFalse(dashboard.terminal())
            group = 12
            device.st_uid = 22
            self.assertFalse(dashboard.terminal())
            device.st_uid = 21
            self.assertTrue(dashboard.terminal())

            def confirm(*, lose_foreground):
                def answer(_):
                    nonlocal group
                    if lose_foreground:
                        group = 13
                    return next(commands)

                commands = iter(("allow FACE-0001", "quit"))
                with (patch.object(dashboard, "Dashboard") as server, patch("builtins.input", answer),
                      patch("builtins.print")):
                    panel = server.return_value.__enter__.return_value
                    panel.source = dict(record=None, delivery="Credit", host="codex")
                    self.assertEqual(dashboard.serve(None, None, {}), 0)
                    panel.revoke.assert_called_once()
                    return panel.authorize

            confirm(lose_foreground=False).assert_called_once_with("FACE-0001")
            confirm(lose_foreground=True).assert_not_called()

    def test_only_the_configured_lead_can_use_a_separate_install_of_the_same_generation(self):
        shop = RehearsalCheckout(self)
        setup = shop.live_setup()
        (shop.config / "deliveries/SHOP-10.json").write_text(json.dumps(setup))
        commit(shop.root, "Live lead setup")
        lead = shop.root / ".orchestration/lanes/SHOP-10"
        saved = shop.home / "saved"
        lead.rename(saved)
        base = "preview/credit"
        sh("git", "worktree", "add", "-q", "-b", base, lead, "HEAD", cwd=shop.root)
        (saved / ".orchestration").rename(lead / ".orchestration")
        shutil.copytree(shop.root / ".agent-skills", lead / ".agent-skills", symlinks=True)
        # Worktree preparation installs the same bytes independently at each root.
        primary = shop.root / ".agent-skills/current"
        generation = primary.parent / "generations" / shop.release.generation.name
        shutil.copytree(primary, generation, symlinks=True)
        primary.unlink()
        primary.symlink_to(generation)
        reader = shop.reader()
        argv = ["--delivery", "SHOP-10", "--host", "codex", "--dashboard"]
        args, _ = reader.arguments(argv)
        registration = types.SimpleNamespace(root=lead, base_branch=base, delivery="SHOP-10",
                                             state=lead / ".orchestration/state")
        with contextlib.chdir(lead):
            with self.assertRaisesRegex(ValueError, "dashboard"):
                reader.dashboard_context(args)
            reader.flow.register_delivery(registration, None)
            self.assertEqual(reader.dashboard_context(args)["source"]["record"], "SHOP-10")
            # Use the actual installed entry point. Only replace the last interactive server step.
            with unittest.mock.patch.object(reader.preview_dashboard, "serve", return_value=0) as serve:
                self.assertEqual(reader.main(argv), 0)
                serve.assert_called_once()
                read = serve.call_args.args[0]
            self.assertEqual(read()["source"]["record"], "SHOP-10")
            with self.assertRaisesRegex(ValueError, "record"):
                reader.dashboard_context(types.SimpleNamespace(delivery="SHOP-20"))
            with self.assertRaisesRegex(ValueError, "dashboard"):
                reader.dashboard_context(types.SimpleNamespace(delivery=None))
            receipt = primary.parent / "active.json"
            receipt.write_text('{"generation": "different"}')
            with self.assertRaisesRegex(ValueError, "installation"):
                read()
            shutil.copy2(shop.release.receipt, receipt)
            asset = generation / "skills/delivery-views/assets/preview.js"
            original = asset.read_bytes()
            asset.write_bytes(original + b"// changed")
            with self.assertRaisesRegex(ValueError, "installation"):
                read()
            asset.write_bytes(original)
            self.assertEqual(read()["source"]["record"], "SHOP-10")
            for field, wrong in (("base_branch", "lane/credit"), ("state", shop.root), ("root", shop.root)):
                reader.flow.register_delivery(types.SimpleNamespace(**(vars(registration) | {field: wrong})), None)
                with self.assertRaisesRegex(ValueError, "dashboard"):
                    read()
                reader.flow.register_delivery(registration, None)
            self.assertEqual(read()["source"]["record"], "SHOP-10")
        lane = lead.with_name("SHOP-11")
        sh("git", "worktree", "add", "-q", "-b", "lane/credit", lane, "HEAD", cwd=shop.root)
        shutil.copytree(lead / ".agent-skills", lane / ".agent-skills", symlinks=True)
        with contextlib.chdir(lane):
            with self.assertRaisesRegex(ValueError, "record"):
                reader.dashboard_context(args)
            with self.assertRaisesRegex(ValueError, "dashboard"):
                reader.dashboard_context(types.SimpleNamespace(delivery="SHOP-11"))
        self.assertFalse(shop.marker.exists())

    def test_an_extra_review_and_its_own_class_are_visible_even_with_the_same_executor(self):
        shop = RehearsalCheckout(self)
        shop.register()
        reader = shop.reader()
        engine = reader.rehearsal
        snapshot = shop.observe(shop.read()["source"])
        live = snapshot["subjects"]["SHOP-11"]["live"]
        live.append(dict(live[0], role="reviewer"))
        live[0]["ceiling"] = "standard"
        shop.save(snapshot)
        with contextlib.chdir(shop.root):
            context = reader.read_context(shop.plan_path, "codex")
        context["stories"] = context["stories"][:1]
        context["stories"][0]["lenses"] = [*context["lenses"], "lens.audit", "lens.data"]
        edit = {"preferences": {"intelligence": "quality"}}
        policy = context["policy"]

        def check_reviews(result):
            display = engine.presentation(result)
            self.assertEqual(display["stories"][0]["reviews"], ["audit", "data"])
            self.assertIn("Additional reviews — audit, data.", engine.describe(result))
            return display["effects"].get("intelligence")

        for mode, expected in (
            ("select", "Reasoning changes for 1 task."),
            ("observe", "Recommended reasoning changes for 1 task. The usual model settings still apply."),
        ):
            context["policy"] = dict(policy, mode=mode)
            original = engine.compare(context)
            check_reviews(original)
            view = engine.compare(context, edit)
            row = view["stories"][0]
            self.assertEqual({item["role"]: item["class"] for item in row["before"]["roles"]},
                             {"executor": "standard", "reviewer": "advanced"})
            self.assertEqual({item["role"]: item["class"] for item in row["proposal"]["roles"]},
                             {"executor": "standard", "reviewer": "frontier"})
            self.assertEqual(check_reviews(view), expected)
            self.assertEqual(engine.compare(context, {}), original)
        context["policy"] = reader.model.OFF
        self.assertEqual(check_reviews(engine.compare(context, edit)),
                         "Model selection is off. The usual model settings still apply.")

        context["policy"] = dict(policy, mode="select")
        context["observed"]["subjects"]["SHOP-11"]["live"][0]["ceiling"] = "frontier"
        both = engine.compare(context, edit)
        row = both["stories"][0]
        self.assertEqual({item["role"]: item["class"] for item in row["before"]["roles"]},
                         {"executor": "standard", "reviewer": "advanced"})
        self.assertEqual({item["role"]: item["class"] for item in row["proposal"]["roles"]},
                         {"executor": "frontier", "reviewer": "frontier"})
        self.assertEqual(check_reviews(both), "Reasoning changes for 1 task.")

        context["observed"] = {}
        missing = engine.compare(context, edit)
        self.assertFalse(missing["stories"][0]["proposal"]["roles"])
        self.assertEqual(check_reviews(missing), "Some reasoning levels are unverified.")
        self.assertFalse(shop.marker.exists())

    def test_review_scope_decisions_cost_and_dependency_names_are_shared_only_where_equivalent(self):
        shop = RehearsalCheckout(self)
        shop.register()
        engine = shop.reader().rehearsal
        shop.observe(shop.read()["source"])
        with contextlib.chdir(shop.root):
            context = shop.reader().read_context(shop.plan_path, "codex")
        edit = {"preferences": {"autonomy": "supervised", "assurance": "thorough", "intelligence": "economy"}}
        view = engine.compare(context, edit)
        present = engine.presentation(view)
        self.assertEqual(present["first"], "Approve the strategy first.")
        self.assertEqual(engine.describe(view).count("Approve the strategy"), 1)
        self.assertIn("3 assignments", present["effects"]["autonomy"])
        self.assertIn("at least Advanced", present["effects"]["intelligence"])
        self.assertIn("independent review", present["checks"][0])
        self.assertIn("Wait for “Record credit on a balance”.", engine.describe(view))
        self.assertIn("Cost unknown", engine.describe(view))
        for change in ("source", "target", "actor", "evidence", "dismissal"):
            with self.subTest(change=change):
                altered = json.loads(json.dumps(view))
                row = altered["stories"][0]
                if change == "source":
                    row["proposal"]["checks"][-1]["sources"].append("host")
                elif change == "target":
                    row["proposal"]["scope"]["target"] = "other"
                elif change == "actor":
                    row["proposal"]["checks"][-1]["role"] = "operator"
                elif change == "evidence":
                    row["coverage"]["checks"][-1]["status"] = "refused"
                else:
                    row["proposal"]["checks"][-1]["satisfied"] = True
                words = engine.presentation(altered)
                self.assertFalse(words["checks"])
                self.assertIn("independent review", " ".join(words["stories"][1]["checks"]))
        view["stories"][0]["pending"]["acceptance"].remove("strategy")
        words = engine.presentation(view)
        self.assertFalse(words["rules"])
        self.assertIn("Strategy approved", words["stories"][0]["rules"])
        self.assertIn("Approve the strategy", words["stories"][1]["rules"])
        context["stories"][2]["waits"] = ["Waits for SHOP-12 to land."]
        chat = engine.describe(engine.compare(context))
        self.assertIn("Waits for “Record credit on a balance” to land.", chat)
        self.assertNotIn("SHOP-12", chat)

    def test_dashboard_requires_the_trusted_installation_and_direct_session(self):
        shop = RehearsalCheckout(self)
        shop.register()
        reader = shop.reader()
        args, _ = reader.arguments(["--plan", shop.plan_path, "--host", "codex", "--dashboard"])
        with contextlib.chdir(shop.root):
            self.assertEqual(reader.dashboard_context(args)["source"]["plan"], shop.plan_path)
            with unittest.mock.patch.object(reader.preview_dashboard.sys.stdin, "isatty", return_value=False):
                with self.assertRaisesRegex(ValueError, "terminal"):
                    reader.preview_dashboard.serve(lambda: reader.dashboard_context(args), reader.rehearsal, {})
            receipt = shop.root / ".agent-skills/active.json"
            saved = receipt.read_bytes()
            try:
                for damaged in (None, b'{"generation": "different"}'):
                    if damaged is None:
                        receipt.unlink()
                    else:
                        receipt.write_bytes(damaged)
                    with self.assertRaisesRegex(ValueError, "installation"):
                        reader.dashboard_context(args)
            finally:
                receipt.write_bytes(saved)
            self.assertEqual(reader.dashboard_context(args)["source"]["plan"], shop.plan_path)
        self.assertFalse(shop.marker.exists())


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class RehearsalInputsTests(unittest.TestCase):
    """Characterize the two installed readers independently, before combining their results."""

    def test_plan_order_and_each_independent_host_decision(self):
        release = installed_release()
        fx = Fixture(release.generation, release.receipt)
        self.addCleanup(fx.close)
        (fx.main / ".agents/delivery-views.json").write_text(json.dumps(HOSTED))
        (fx.main / "docs/plan.md").write_text(REHEARSAL_PLAN)
        case = rehearsal_vectors()
        for name, key in (("model-policy", "model"), ("delivery-strategy", "strategy")):
            (fx.main / f".agents/{name}.json").write_text(json.dumps(case[key]))
        commit(fx.main, "Credit plan and privately registered rules")
        code, message = fx.flow("plan-view", "--plan", "docs/plan.md", cwd=fx.main)
        self.assertEqual(code, 0, message)
        state = json.loads((folder(fx, "customer-credit") / "state.json").read_bytes())
        self.assertEqual([(row["subject"], row["lane"], row.get("after", [])) for row in state["planned"]],
                         [("SHOP-11", "lane-1", []), ("SHOP-12", "lane-2", []), ("SHOP-13", "lane-1", ["SHOP-12"])])
        registration = fx.main / ".git/model-selection"
        registration.mkdir(mode=0o700)
        head = sh("git", "rev-parse", "HEAD", cwd=fx.main).stdout.strip()
        (registration / "source.json").write_text(json.dumps({"commit": head}))
        private = fx.main / ".git/delivery-strategy"
        private.mkdir(mode=0o700)
        for projection, host in ((".agents", "codex"), (".claude", "claude-code")):
            script = release.install / projection / "skills/compound-delivery-kernel/scripts/delivery_strategy.py"
            for name, expected in case["installed"].items():
                with self.subTest(host=host, subject=name):
                    request = case[name]["request"] | {"preferences": expected["preferences"]}
                    facts = case[name]["facts"]
                    facts["live"][0]["host"] = host
                    path = private / (request["delivery"] + ".json")
                    path.write_text(json.dumps(facts))
                    path.chmod(0o600)
                    result = json.loads(sh(sys.executable, "-I", "-B", script, cwd=fx.main,
                                           input=json.dumps(request)).stdout)
                    self.assertEqual(result["source"]["commit"], head)
                    self.assertEqual(result["choices"], expected["choices"])
                    self.assertEqual({c["name"]: c["role"] for c in result["checks"]}, expected["checks"])
                    self.assertEqual(result["roles"][0]["floor"], "advanced" if name == "credit" else "standard")
                    for key in ("approvals", "eligible"):
                        self.assertEqual({k: v[key] for k, v in result["decisions"].items()}, expected[key])


class ArchiveLocatorTests(unittest.TestCase):
    """`archive_locator`: the private map from a closed card's locator to its archive folder, in-process, with its state
    home in a temporary folder."""

    def setUp(self) -> None:
        self.flow = HostedMemberTests.load()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        patcher = unittest.mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.tmp / "state")})
        patcher.start()
        self.addCleanup(patcher.stop)

    def mapped(self) -> dict:
        return json.loads((self.tmp / "state/agent-skills/archive-locators.json").read_text())

    def test_concurrent_closes_each_keep_their_mapping(self) -> None:
        """Twelve archives closed across four threads, each held after choosing its locator until the others have
        chosen theirs or a moment passes: every locator is in the map, naming its own folder."""
        folders = [self.tmp / "archive" / f"PH-{n}" for n in range(12)]
        meet, now = threading.Barrier(4), self.flow.now

        def held():
            with contextlib.suppress(threading.BrokenBarrierError):
                meet.wait(timeout=0.2)
            return now()

        got: dict[Path, str | None] = {}

        def close(mine: list[Path]) -> None:
            for folder in mine:
                got[folder] = self.flow.archive_locator(folder.name, folder)
        with unittest.mock.patch.object(self.flow, "now", held):
            threads = [threading.Thread(target=close, args=(folders[n::4],)) for n in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        mapped = self.mapped()
        self.assertEqual(len(set(got.values())), 12)
        self.assertEqual({got[folder]: mapped[got[folder]]["path"] for folder in folders},
                         {got[folder]: str(folder) for folder in folders})
        # A second close of one archive names it by the same locator, and records nothing new.
        self.assertEqual(self.flow.archive_locator("PH-0", folders[0]), got[folders[0]])
        self.assertEqual(len(self.mapped()), 12)

    def test_a_map_that_cant_be_written_or_read_gives_no_locator_and_is_left_alone(self) -> None:
        (self.tmp / "state").write_text("a file, not a folder\n")
        with unittest.mock.patch("sys.stderr", io.StringIO()) as said:
            self.assertIsNone(self.flow.archive_locator("PH-1", self.tmp / "archive/PH-1"))
        self.assertIn("PH-1's archive locator wasn't recorded", said.getvalue())
        self.assertNotIn(str(self.tmp), said.getvalue())
        # A map that isn't one is never replaced by a map of one.
        (self.tmp / "state").unlink()
        where = self.tmp / "state/agent-skills/archive-locators.json"
        where.parent.mkdir(parents=True)
        for corrupt in ("not json\n", "[]\n"):
            where.write_text(corrupt)
            with unittest.mock.patch("sys.stderr", io.StringIO()):
                self.assertIsNone(self.flow.archive_locator("PH-1", self.tmp / "archive/PH-1"))
            self.assertEqual(where.read_text(), corrupt)

    def test_with_no_state_home_set_the_map_is_under_home(self) -> None:
        with unittest.mock.patch.dict(os.environ, {"HOME": str(self.tmp / "home")}):
            os.environ.pop("XDG_STATE_HOME")
            locator = self.flow.archive_locator("PH-1", self.tmp / "archive/PH-1")
        mapped = json.loads((self.tmp / "home/.local/state/agent-skills/archive-locators.json").read_text())
        self.assertEqual(mapped[locator]["path"], str(self.tmp / "archive/PH-1"))

    def test_a_close_whose_map_cant_be_written_gives_a_valid_card_with_no_archive(self) -> None:
        record = self.tmp / "record"
        record.mkdir()
        (record / "state.json").write_text(json.dumps({"finish": [{"id": "a", "met": True}]}))
        (record / "journal.jsonl").write_text(json.dumps({"kind": "delivery.closed", "at": "2026-12-01T00:00:00Z"}))
        (self.tmp / "state").write_text("a file, not a folder\n")
        c = types.SimpleNamespace(delivery="PH-1", plan=Path("docs/plans/hub/PH-1.md"), root=self.tmp, main=self.tmp,
                                  state=record, release=ROOT, flow_raw={})
        with unittest.mock.patch.object(self.flow, "program_record", return_value=None), \
                unittest.mock.patch.object(self.flow, "program_archive", return_value=record), \
                unittest.mock.patch.object(self.flow, "card_program", return_value=None), \
                unittest.mock.patch("sys.stderr", io.StringIO()):
            card = self.flow.member_card(c)
        self.assertEqual((card["phase"], "archive" in card), ("closed", False))
        self.assertEqual(self.flow.program_model(c).validate_card(card), card)

    def test_a_closed_card_pushed_with_no_archive_is_pushed_again_once_it_has_one(self) -> None:
        c = types.SimpleNamespace(delivery="PH-1", plan=Path("docs/plans/hub/PH-1.md"), flow_log=self.tmp)
        closed = {"key": "PH-1", "phase": "closed", "page": None, "program": None, "at": "2026-12-03T12:00:00Z"}
        (self.tmp / "PH-1.card.json").write_text(json.dumps(closed))
        pushed = []
        with unittest.mock.patch.object(self.flow, "cards_wanted", lambda c, plan: True), \
                unittest.mock.patch.object(self.flow, "publish_card",
                                           lambda c, card, kept: pushed.append(card) or "member card: closed"):
            with unittest.mock.patch.object(self.flow, "member_card", return_value=closed):
                self.assertEqual(self.flow.card_step(c), "card unchanged")
            located = {**closed, "archive": {"locator": "0f1e2d3c4b5a6978"}}
            with unittest.mock.patch.object(self.flow, "member_card", return_value=located):
                self.assertEqual(self.flow.card_step(c), "member card: closed")
        self.assertEqual(pushed, [located])


if __name__ == "__main__":
    unittest.main()
