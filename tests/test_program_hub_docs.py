"""The program hub's documentation: plan-work's program format, run-delivery's Program hubs, delivery-views' program
hub and the Quiet Signal note. Each pin is a phrase read from the whitespace-normalized file. The numbers and the order
of states are read from the code, so the guides can't drift from it unnoticed."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills/delivery-views/scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
import program_state  # noqa: E402

PLAN_WORK = ROOT / "skills/plan-work/SKILL.md"
RUN_DELIVERY = ROOT / "skills/run-delivery/SKILL.md"
DELIVERY_VIEWS = ROOT / "skills/delivery-views/SKILL.md"
QUIET_SIGNAL = ROOT / "skills/delivery-views/references/quiet-signal.md"
PROGRAM_JS = ROOT / "skills/delivery-views/assets/program.js"
LINE_MAP_CSS = ROOT / "skills/delivery-views/assets/line-map.css"


def normal(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


def poll_seconds() -> int:
    """The local hub page's re-read interval, from program.js."""
    found = re.search(r"setInterval\(reread, (\d+)\)", PROGRAM_JS.read_text(encoding="utf-8"))
    assert found, "program.js re-reads its page on an interval"
    milliseconds = int(found.group(1))
    assert milliseconds % 1000 == 0
    return milliseconds // 1000


def section(path: Path, heading: str) -> str:
    """A `## ` section's text, normalized, up to the next heading of level 2 or above."""
    text = path.read_text(encoding="utf-8")
    start = text.index(f"\n{heading}\n")
    rest = text[start + len(heading) + 2:]
    end = re.search(r"^#{1,2} ", rest, re.M)
    return " ".join((rest[:end.start()] if end else rest).split())


class ProgramHubDocsTests(unittest.TestCase):
    maxDiff = None

    def assertPinned(self, path: Path, *phrases: str) -> None:
        text = normal(path)
        for phrase in phrases:
            with self.subTest(file=path.name, phrase=phrase[:60]):
                self.assertIn(" ".join(phrase.split()), text)

    def test_plan_work_documents_the_program_format(self) -> None:
        self.assertPinned(
            PLAN_WORK,
            "## Plan Format for a Program",
            "A plan is a program plan when it has a `## Epics` section holding a table with the columns `#`, `Epic`, "
            "`Scope` and `Depends on`, and optionally `Cut from` and `Group`",
            "A delivery is a member when the table names its key and its link names a plan file in the program "
            "plan's own folder, not a subfolder or another folder.",
            "by its key, else, while it is being planned, by the plan path its key's forge link names, so link the "
            "plan's file, not a folder or a tracker page.",
            "A keyed member found nowhere is Proposed and marked `unfound`, with why: what the hub looked for and "
            "where. It means not seen yet, never not a member.",
            "An epic that delivers from another repository names it in parentheses after its title, as `Title "
            "(repository)`",
            "An epic from another repository is a member when its row names the repository.",
            "A keyed row whose plan sits elsewhere and that names no repository is no member",
            "with no `Group` column, or every cell empty, the list is flat in plan order. The hub never makes up a "
            "group.",
            "When a line's integration branch shares no work with the branch its `Cut from` names, the hub warns and "
            "still draws the line as written. When `Cut from` names no line's branch, the line's own, or a cycle, the "
            "hub warns and draws the line from the default branch.",
            "A key that two program plans in one folder both name belongs to neither, and a build of either plan is "
            "refused, naming both.",
            "When a plan follows a design input, such as a canvas, a mock or a style sheet, write the decisions it "
            "settles into the plan itself: its palette, where each colour is used, and its type",
            "A program plan's Finish line names its integration base as ready for release. Only a `ready` reading of "
            "`program-ready --plan <program plan>` that isn't stale meets it",
            "Nothing else reads a program's finish line.",
        )

    def test_run_delivery_documents_program_view_and_its_decisions(self) -> None:
        self.assertPinned(
            RUN_DELIVERY,
            "## Program hubs",
            "| Any | `program-view --plan P` |",
            # The program session's wait, its wakes and its notifier.
            "| Any | `program-wait --plan P [--follow] [--poll S] [--timeout S]` |",
            "It wakes once for each item of the hub's attention it hasn't seen, by token `row@kind@since@level`: an "
            "operator's item, a lead's item overdue at the operator's level, and each line's `listener`, `page`, "
            "`unfound` and `unlisted` marks.",
            "| Any | `program-members --plan P` |",
            # The program's readiness for release (decision 18).
            "| Any | `program-ready --plan P [--base B]` |",
            "`--base` defaults to the one integration branch every member that names one shares, and is refused, "
            "naming them, when they differ.",
            "any other conflict, or a member's own plan the base amended with its own `lead-plan` commit, lists its "
            "files and ends the run there.",
            "The hub's \"Ready for release\" line reads `ready`, `failing` with each conflict, build and the suite that "
            "failed, `stale` once either remote head moves past the one checked, or `unchecked`.",
            "writes nothing in the hub's folder and publishes nothing.",
            "It holds no lease and no delivery's stop. A host that can't keep a background command running runs it "
            "without `--follow`, as it does `lead-wait`.",
            "| Any | `program-wake --plan P` |",
            "A viewer deployed before the `page` mark refuses a hub cut that carries one, so redeploy the hosted viewer "
            "before applying a release that marks pages.",
            "Refuses a plan with no Epics table, a key two program plans name, and a plan that would replace the hub "
            "of another program plan in a folder of the same name.",
            # Members are read from this machine only (decision 234).
            "The hub reads members only from this machine's records and archives, so a member led from another "
            "machine shows only once its record or archive reaches this checkout.",
            # A member whose folder can no longer be read keeps its built line.
            "A member whose record or archive folder can no longer be read, or is gone, keeps the line the hub last "
            "built from it: a closed line stays as it closed, with no marks, and any other line keeps its state with "
            "the `stale` mark. With no earlier build, its line shows what its plan says, with the `stale` mark; it "
            "never reads as a delivery under way.",
            # A member from another repository, from its hosted page.
            "A page that can't be read is said as a warning, never failing the command, and the line keeps the copy "
            "from its last read, or stays plan-side without one.",
            # The local page's poll (decision 141).
            f"The page asks again every {poll_seconds()} seconds, and the server answers 304 while `program.json`, "
            "every member's record and the minute stand still.",
            # Which workflow commands publish the hub.
            "`program-view` on the program plan; - `plan-view` on the program plan or on a member's plan; - "
            "`lead-init` and `lead-close` of any member; - each pass of a member's own hosted watcher",
            # A watcher running at release apply, and a failing republish (decision 292).
            "a watcher already running when a release holding the hub is applied publishes the hub only once it "
            "restarts.",
            "A republish that fails is tried again on each hub pass.",
            "Any run-delivery command run in the repository brings back a registered hub whose watcher died, unless "
            "its program is Complete.",
            # An older viewer (decision 200).
            "A viewer deployed before the program type refuses a hub cut with `unsupported_renderer`, so redeploy the "
            "hosted viewer before applying a release that publishes hubs.",
        )

    def test_the_binding_documents_the_program_notifier_and_its_digest(self) -> None:
        self.assertPinned(
            ROOT / "skills/run-delivery/references/config.md",
            '"program": { // optional: the program session\'s wait (program-wait)',
            # The comment runs over lines that each start with //, so each fragment is one line of it.
            "with a `program-digest/1` document on standard input, under 30 s:",
            "key, what, since, waitingOn, token, entry?}]}, waitingOn `lead` or",
            "`operator`. token is the wake key only, `row@kind@since@level`, as",
            "program-wait compares: it says this line's attention changed, and",
            "two items can share one. entry, on an item from a journal entry, is",
            "that entry's id in the member's record: with the key, a question's",
            "identity, which an escalation leaves as it was. Its",
            "exit and last line of output go into the wake; a failure is said,",
            "never retried, and the item comes again only if its level changes.")
        self.assertPinned(
            ROOT / "skills/run-delivery/references/config.md",
            '"builds": [ // optional: what program-ready builds at the merged tree, in order,',
            '{ "id": "web", "argv": ["npm", "run", "build"], "cwd": "web", "timeoutSeconds": 900 }')

    def test_delivery_views_documents_the_readiness_line(self) -> None:
        self.assertPinned(
            DELIVERY_VIEWS,
            "The program holds `ready`: whether its integration base is ready for release, as run-delivery's "
            "`program-ready` last found it in the hub folder's `ready.json`.",
            "The page draws it as one line that reads \"Ready for release\" in full in every state, with each failing "
            "item under it; a bare \"Ready\" on the page always means a reviewed plan.")

    def test_delivery_views_documents_named_waits_release_waits_and_follow_ups(self) -> None:
        self.assertPinned(
            DELIVERY_VIEWS,
            "a standing named wait (`lead-wait-on`'s `wait.named` that no `wait.cleared` answers), from its entry's "
            "time.",
            "A named wait's `namedWait` item is never a need: the line waits on its party, so it reads Waiting on "
            "Finance, not Needs you, and a candidate a standing merge wait holds isn't Merging.",
            "A closed line keeps the parties its standing release waits name as `waitingOn` while it reads Closed, "
            "Ended or In QA, and on the attention list's waiting rows, and drops them once it reads On main.",
            "A closed member's line names its follow-up as `followUp`, `{key, merged, total, state}`",
            "\"Closed · waiting on Finance\"",
            "(\"follow-up PH-9: 1 of 2 merged\", with \", stopped\" once one stopped)")
        self.assertPinned(
            ROOT / "skills/plan-work/SKILL.md",
            "A member's named waits (`lead-wait-on`) show on the hub under their party, not as the operator's own "
            "needs. A closed member keeps its release waits on its line until it reads On main")

    def test_delivery_views_documents_the_hub_page(self) -> None:
        quiet_hours, stale_seconds = program_state.QUIET_SECONDS // 3600, program_state.STALE_SECONDS
        self.assertEqual(stale_seconds, 3600, "the guide says 'over an hour'; reword it with the threshold")
        self.assertPinned(
            DELIVERY_VIEWS,
            "## The program hub",
            f"The page asks again every {poll_seconds()} seconds, and the server answers 304 while `program.json`, "
            "every member's record and the minute stand still.",
            "The hub reads a member, first match wins, from its live record, its archive, its card, its plan preview, "
            "then its plan.",
            "A planning card is plan-side, Planning, and links its preview; a card that closed outranks a record that "
            "hasn't.",
            "from the first card naming a delivery page the link moves by itself",
            "**unfound:** a keyed member the hub looked for and hasn't seen yet, on a Proposed line, with `why`",
            f"**quiet:** no journal entry for {quiet_hours} hours, and the line waits on nobody.",
            "**stale:** the hub's copy is over an hour behind: a live record whose list wasn't rewritten for over an "
            "hour, or a hosted copy last read over an hour ago. A member whose folder can no longer be read keeps the line "
            "last built from it, stale unless it closed; one never built is plan-side and stale.",
            "**listener:** the lead isn't listening: its not-listening item is on the line's list.",
            "A running line also carries health marks, which never change its state or reach the attention list",
            "A closed line is final: it needs nothing, waits on nobody and carries no mark but `page`, while its final "
            "cut isn't published. Its open ship pull request is the one thing it still adds, as a need to merge it.",
            "Only an item addressed to the operator (`who: operator`) is a line's need, and a lead's item the "
            "supervisor marked overdue at the operator's level, worded \"The lead hasn't acted on this since {since}: "
            "{headline}\", since only the operator can move a lead who isn't acting. Any other item for the lead or a "
            "lane, or one with no `who`, is not.",
            "**page:** its hosted page has fallen behind, with `why`, worded \"page out of date since 14:02\".",
            "while its status says `current`, `pending` or `retrying` and its watcher no longer runs (`owner_gone`)",
            "It keeps its items: they are true locally whatever its page says.",
            "A member from another repository is behind once its page's viewer hasn't confirmed the cut the hub read "
            "for over an hour (`unconfirmed`); then none of its copy's items are listed, and its state is read without "
            "them.",
            "A page the hub couldn't read is marked with why, a status or a fixed phrase, and what the line stands on: "
            "`unread-card: answered 403`, since its card was written, or `unread-copy: …`, since the copy was last "
            "confirmed.",
            "The hub never infers a wait.",
            "A Ready, Planning or Proposed line is dashed, and so is any line whose integration branch doesn't exist "
            "yet.",
            # An open local page's crumb.
            "so a reloaded page shows the current crumb. A page already open keeps the crumb it loaded with until it "
            "is reloaded.",
            # An archived member's steps (decision 328).
            "An archived member's hosted steps and members are those of its one republish",
            # Redeploy the viewer first.
            "refuses the renderer with `unsupported_renderer`, so redeploy the viewer before any publisher at this "
            "release sends a hub",
            "Anyone with the hub's link can open the hosted page of every member it links to",
            "The Lines list has a row per line in plan order, under a quiet label for each group the program plan "
            "declares, in the order it first names them, with how many of its lines have closed; with no groups "
            "declared the list is flat.",
            "two or more closed lines fold into one row after the others (\"4 closed · 1, 4, 5, 7\"), whose show button "
            "lists them; one closed line stays a line.",
            "The attention list holds every decision only the operator makes, first, then one row per party lines wait "
            "on, longest wait first: at most five, then \"N more people\", which shows the rest",
            "Clicking a row brings its lines forward on the map and in the list and fades the rest, opening a fold that "
            "holds one of them; clicking it again clears that.",
            "The page draws no headline.",
            "The whole row opens the delivery's live view, its plan preview, or the hosted page of a member from "
            "another repository.",
            "`--program <program.json>` reads a program hub's `delivery-program/1` in place of a record. It needs no "
            "`--binding`, and it refuses `--state-dir` and `--ship-key`.",
        )

    def test_the_attention_list_s_numbers_are_the_page_s(self) -> None:
        found = re.search(r"var PEOPLE = (\d+), CHIPS = (\d+);", PROGRAM_JS.read_text(encoding="utf-8"))
        self.assertIsNotNone(found, "program.js names how many parties and line chips an attention list shows")
        self.assertEqual((int(found.group(1)), int(found.group(2))), (5, 3),
                         "the guide says five parties and three chips; reword it with the numbers")
        self.assertPinned(DELIVERY_VIEWS, "longest wait first: at most five, then \"N more people\"",
                          "then up to three of its lines as numbered chips in their colours and \"+N\"")

    def test_the_line_states_are_listed_in_the_state_sheets_order(self) -> None:
        text = DELIVERY_VIEWS.read_text(encoding="utf-8")
        table = text[text.index("\n| State | When |\n"):].split("\n\n", 1)[0].splitlines()[3:]
        listed = [row.split("|")[1].strip() for row in table]
        self.assertEqual(listed, list(program_state.STATES))
        self.assertNotIn("Running", listed)
        hub = section(DELIVERY_VIEWS, "## The program hub")
        said = "The program's state is the first that holds: " + ", ".join(
            f"{state} ({why})" for state, why in zip(program_state.PROGRAM_STATES[:4], (
                "a line needs you", "a line is running", "a line is Closed or In QA",
                "no lines, or a line not started"))) + f", then {program_state.PROGRAM_STATES[4]}."
        self.assertIn(said, hub)

    def test_quiet_signal_documents_marks_colour_and_motion(self) -> None:
        beat = re.search(r"--beat: ([0-9.]+s);", LINE_MAP_CSS.read_text(encoding="utf-8")).group(1)
        self.assertPinned(
            QUIET_SIGNAL,
            "- Work floats on sheets over the ground. - A mark's shape is its state. - Success is ink. Colour is "
            "spent only on trouble.",
            "These two are the only colours that mean something is wrong or waiting.",
            "| Ring with a halo | Running |",
            "| Filled circle | Closed, In QA or On main |",
            "| Dashed ring | Planning or Proposed |",
            "Each line that has started is drawn in its row's lane hue, `--l1` to `--l6`, and its stories are thick "
            "ticks across it in that hue: solid once merged, at 40% while handed off, and short in `--edge` while "
            "still to come.",
            "| Dashed ring in `--edge` | Planning, Ready or Proposed |",
            "A Proposed, Planning or Ready line is drawn dashed in `--edge`, never a lane hue; a started line with no "
            "integration branch yet is dashed in its own hue.",
            "The hub's heading is the program's name in `--display` at weight 400, 44px, line-height 1.1 and "
            "letter-spacing -0.01em.",
            "| Ring, in `--wait` | Waiting on someone |",
            "gets a line's hue only through its style object (`style.setProperty`), never a `style` attribute.",
            "A closed line runs on as a thin stroke in its hue into its QA station or into main: solid once merged, "
            "dotted while its ship pull request is open.",
            "The map fills its holder from its viewBox, never narrower than the boards' 1080 units, so its stations stay "
            "in view.",
            "A running line's mark sits between the stories that have landed and those to come",
            f"There is one tempo, `--beat` ({beat}).",
            "Motion marks only what is happening now. Everything rests under `prefers-reduced-motion: reduce`.",
        )
        self.assertIn("`references/quiet-signal.md`", normal(DELIVERY_VIEWS))


if __name__ == "__main__":
    unittest.main()
