"""The co-lead runtime on a shared record: which machine runs what, the lead commands' scopes, the handovers of
delivery and of a lane, the tracker and hosted publishers across seats, and the sync loop's timing.

The tables are the skill page's "Which machine runs what": every supervisor pass step has a row, and so does every
machine-local name the lead's commands and the tracker publisher read, and a step or name planted without one turns
each table's test red. The shared cases use the partitions tests' fixture, two clones of one bare remote; each machine
keeps its own record, tracker ledger and hosted sidecars, and the two share only a fake tracker and a fake hosted
origin, in this process. A peer is observed by reading its files, never by running a command there that could ingest.
"""

from __future__ import annotations

import ast
import contextlib
import importlib.util
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from tests import test_collab_partitions as partitions
from tests import test_collab_colead as colead
from tests.test_collab_colead import lane_row, planned
from tests.test_delivery_views_hosted import CFG as VIEWS, FakeAPI, VALID, hosted, views_common

state_tool, collab, KEY, REMOTE = partitions.state_tool, partitions.collab, partitions.KEY, partitions.REMOTE
ROOT = partitions.PRODUCT_ROOT
RUN_DELIVERY = ROOT / "skills/run-delivery/scripts/run_delivery.py"
PUBLISHER = ROOT / "skills/run-delivery/scripts/tracker_publisher.py"
HOSTED = ROOT / "skills/delivery-views/scripts/hosted.py"
SKILL_PAGE = ROOT / "skills/orchestrate-work/SKILL.md"
HEAD = "4e66a0571b2c3d4e5f60718293a4b5c6d7e8f901"


def load(path: Path, name: str):
    previous, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module
    finally:
        sys.dont_write_bytecode = previous


rd = load(RUN_DELIVERY, "run_delivery_for_colead_runtime")
tp = rd.tracker_publisher


# -- the tables ------------------------------------------------------------------------------------------------------

def page_table(heading: str) -> list[tuple[list[str], str]]:
    """The skill page's table under "Which machine runs what" whose header starts `heading`: each row's names, in
    backticks, and its rule."""
    text = SKILL_PAGE.read_text(encoding="utf-8")
    section = text.split("### Which machine runs what", 1)[1]
    lines = section.splitlines()
    start = next(number for number, line in enumerate(lines) if line.startswith(f"| {heading} |"))
    rows = []
    for line in lines[start + 2:]:
        if not line.startswith("|"):
            break
        first, rule = line.strip("|").split("|", 1)
        rows.append((re.findall(r"`([^`]+)`", first), rule.strip()))
    return rows


RULE_WORDS = {"delivery": "holds `delivery`", "queue": "holds `queue`", "lane": "the lanes its seat holds"}


def table_steps() -> dict[str, str]:
    """The step table's rule for each step, in SHARED_STEPS's words."""
    rules = {}
    for names, words in page_table("Step"):
        rule = next((rule for rule, said in RULE_WORDS.items() if said in words), "every")
        rules.update({name: rule for name in names})
    return rules


def pass_steps(source: str) -> list[str]:
    """The steps `Supervisor.one_pass` runs, as its source names them: each of its `steps` tuple's names, and each pass
    entry the close-out after them sets from a call of its own."""
    tree = ast.parse(source)
    supervisor = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Supervisor")
    method = next(node for node in supervisor.body if isinstance(node, ast.FunctionDef) and node.name == "one_pass")
    names: list[str] = []

    def own(node: ast.AST):
        # The method's own statements: a step defined inside it is reached through the steps tuple.
        for child in ast.iter_child_nodes(node):
            if not isinstance(child, (ast.FunctionDef, ast.Lambda)):
                yield child
                yield from own(child)

    for node in own(method):
        if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "steps"
                                                for target in node.targets) and isinstance(node.value, ast.Tuple):
            names += [item.elts[0].value for item in node.value.elts
                      if isinstance(item, ast.Tuple) and isinstance(item.elts[0], ast.Constant)]
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name) \
                and node.value.func.id != "now":
            targets = [element for target in node.targets
                       for element in (target.elts if isinstance(target, ast.Tuple) else [target])]
            names += [target.slice.value for target in targets if isinstance(target, ast.Subscript)
                      and isinstance(target.value, ast.Name) and target.value.id == "entry"
                      and isinstance(target.slice, ast.Constant)]
    return list(dict.fromkeys(names))


# Each reader of a machine-local name, and which of its arguments names it.
READERS = {"read_log": 0, "append_log": 0, "flow_log": 0, "plan_flow_log": 1, "lead_file": 1, "read_flow": 2,
           "append_flow": 2}
# What the readers themselves are built from: a reader's body passes its own parameter on.
BUILDERS = set(READERS) | {"flow_file"}
# The modules whose attributes name files: their module-level string constants.
NAMING_MODULES = {"tracker_publisher": PUBLISHER, "hosted": HOSTED,
                  "delivery_state": ROOT / "skills/orchestrate-work/scripts/delivery_state.py"}


def string_constants(tree: ast.Module) -> dict[str, str]:
    """A module's string constants by name, one assignment or a tuple of them."""
    found = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            pairs = zip(target.elts, node.value.elts) if isinstance(target, ast.Tuple) and isinstance(
                node.value, ast.Tuple) else [(target, node.value)]
            for name, value in pairs:
                if isinstance(name, ast.Name) and isinstance(value, ast.Constant) and isinstance(value.value, str):
                    found[name.id] = value.value
    return found


def machine_names(sources: dict[str, str], others: dict[str, str] | None = None) -> dict[str, list[str]]:
    """Every machine-local name the sources read, each with where: a name passed to a reader, a module constant passed
    to one, an inline path from `c.flow_log`, `c.state` or `c.state.parent` with a literal, f-string or constant name,
    and another module's attribute resolved to its value. An f-string's parts are kept as `{...}` patterns, and a flow
    log's path is named by its log, without the delivery key before it or `.jsonl` after it."""
    others = others if others is not None else {name: path.read_text(encoding="utf-8")
                                                for name, path in NAMING_MODULES.items()}
    attributes = {}
    for text in others.values():
        attributes.update(string_constants(ast.parse(text)))
    found: dict[str, list[str]] = {}
    for where, source in sources.items():
        tree = ast.parse(source)
        own = string_constants(tree)
        loops: dict[int, dict[str, list[ast.AST]]] = {}

        def resolve(node: ast.AST, scope: dict[str, list[ast.AST]]) -> list[str]:
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                return [node.value]
            if isinstance(node, ast.JoinedStr):
                # A part naming a constant is its value; any other part is a pattern's placeholder.
                return ["".join(part.value if isinstance(part, ast.Constant) else (resolve(part.value, scope) or [
                    "{" + ast.unparse(part.value) + "}"])[0] for part in node.values)]
            if isinstance(node, ast.Name) and node.id in scope:
                return [name for value in scope[node.id] for name in resolve(value, {})]
            if isinstance(node, ast.Name) and node.id in own:
                return [own[node.id]]
            if isinstance(node, ast.Attribute) and node.attr in attributes:
                return [attributes[node.attr]]
            return []

        def visit(node: ast.AST, scope: dict[str, list[ast.AST]], inside: str | None) -> None:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                inside = node.name
            if isinstance(node, (ast.For, ast.comprehension)) and isinstance(node.target, ast.Name) \
                    and isinstance(node.iter, (ast.Tuple, ast.List)):
                scope = {**scope, node.target.id: list(node.iter.elts)}
            if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
                for generator in node.generators:
                    visit(generator, scope, inside)
                    if isinstance(generator.target, ast.Name) and isinstance(generator.iter, (ast.Tuple, ast.List)):
                        scope = {**scope, generator.target.id: list(generator.iter.elts)}
            if isinstance(node, ast.Call) and inside not in BUILDERS:
                function = node.func.id if isinstance(node.func, ast.Name) else \
                    node.func.attr if isinstance(node.func, ast.Attribute) else None
                if function in READERS:
                    index = READERS[function]
                    argument = node.args[index] if len(node.args) > index else next(
                        (keyword.value for keyword in node.keywords if keyword.arg == "name"), None)
                    for name in resolve(argument, scope) if argument is not None else []:
                        found.setdefault(name, []).append(f"{where}:{node.lineno}")
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div) and inside not in BUILDERS:
                left = ast.unparse(node.left)
                if re.search(r"(^|\.)(flow_log|state|state\.parent)$", left):
                    for name in resolve(node.right, scope):
                        if left.endswith("flow_log"):
                            name = re.sub(r"\.jsonl$", "", re.sub(r"^\{[^}]*\}\.", "", name))
                        found.setdefault(name, []).append(f"{where}:{node.lineno}")
            for child in ast.iter_child_nodes(node):
                if not isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)) or \
                        not isinstance(child, ast.comprehension):
                    visit(child, scope, inside)

        visit(tree, {}, None)
    return found


def table_names() -> set[str]:
    return {name for names, _ in page_table("Input") for name in names}


def pattern(name: str) -> str:
    """A name with each placeholder as `{}`, so `supervisor.{name}.log` matches whatever names its part."""
    return re.sub(r"\{[^}]*\}", "{}", name)


def unlisted(found: dict[str, list[str]]) -> dict[str, list[str]]:
    listed = {pattern(name) for name in table_names()}
    return {name: where for name, where in found.items() if pattern(name) not in listed}


def corpus_sources() -> dict[str, str]:
    return {path.name: path.read_text(encoding="utf-8") for path in (RUN_DELIVERY, PUBLISHER)}


class StepTableTests(unittest.TestCase):
    def test_every_pass_step_has_the_rule_the_table_gives_it_and_the_table_names_no_other(self) -> None:
        steps = pass_steps(RUN_DELIVERY.read_text(encoding="utf-8"))
        self.assertIn("reconcile", steps)
        self.assertIn("closeOut", steps)
        table = table_steps()
        self.assertEqual(sorted(set(steps) - set(table)), [])
        self.assertEqual(sorted(set(table) - set(steps)), [])
        self.assertEqual({step: rd.SHARED_STEPS[step] for step in steps}, {step: table[step] for step in steps})

    def test_a_step_planted_in_the_pass_or_its_close_out_without_a_row_fails(self) -> None:
        source = RUN_DELIVERY.read_text(encoding="utf-8")
        planted = source.replace('("card", lambda: card_step(c)))',
                                 '("card", lambda: card_step(c)), ("planted", lambda: "x"))', 1)
        self.assertNotEqual(planted, source)
        self.assertEqual(sorted(set(pass_steps(planted)) - set(table_steps())), ["planted"])
        closing = source.replace('entry["closeOut"], closed = close_out(c, self.flapping(), self.once)',
                                 'entry["closeOut"], closed = close_out(c, self.flapping(), self.once)\n'
                                 '                entry["plantedClose"] = render_views(c)', 1)
        self.assertNotEqual(closing, source)
        self.assertEqual(sorted(set(pass_steps(closing)) - set(table_steps())), ["plantedClose"])


class InputTableTests(unittest.TestCase):
    def test_every_machine_local_name_the_commands_and_the_tracker_publisher_read_has_a_row(self) -> None:
        found = machine_names(corpus_sources())
        # Each kind of reader is found at all: a flow log, a lead file, an inline record file, a hosted sidecar.
        for name in ("acceptance", "supervisor.{name}.log", "state.json", "hosted-identity.json", "tracker-marks",
                     "queue.lock", "live.json"):
            self.assertIn(name, {pattern(found_name).replace("{}", "{name}") if "{" in found_name else found_name
                                 for found_name in found} | set(found), name)
        self.assertEqual(unlisted(found), {})

    def test_a_name_planted_through_each_reader_path_fails(self) -> None:
        planted = '''
PLANTED_CONSTANT = "planted-constant"

def plants(c, module, part):
    read_log("planted-read-log", c.delivery)
    append_log("planted-append-log", c.delivery, {})
    flow_log("planted-flow-log", c.delivery)
    plan_flow_log(c, "planted-plan-flow-log", c.delivery)
    lead_file(c, "planted-lead-file")
    tracker_publisher.read_flow(c.flow_log, c.delivery, "planted-read-flow")
    tracker_publisher.append_flow(c.flow_log, c.delivery, "planted-append-flow", {})
    read_log(PLANTED_CONSTANT, c.delivery)
    (c.flow_log / f"{c.delivery}.planted-inline-flow.jsonl").exists()
    (c.state / "planted-inline-state").exists()
    (c.state / f"planted-{part}.json").exists()
    (c.state.parent / "planted-inline-parent").exists()
    (c.state / module.PLANTED_SIDECAR).exists()
    for name in ("planted-looped",):
        (c.state / name).exists()
'''
        sources = corpus_sources()
        sources["run_delivery.py"] += planted
        others = {name: path.read_text(encoding="utf-8") for name, path in NAMING_MODULES.items()}
        others["hosted"] += '\nPLANTED_SIDECAR = "planted-sidecar.json"\n'
        found = unlisted(machine_names(sources, others))
        self.assertEqual(sorted(found), sorted([
            "planted-read-log", "planted-append-log", "planted-flow-log", "planted-plan-flow-log", "planted-lead-file",
            "planted-read-flow", "planted-append-flow", "planted-constant", "planted-inline-flow",
            "planted-inline-state", "planted-{part}.json", "planted-inline-parent", "planted-sidecar.json",
            "planted-looped"]))
        # And the tracker publisher's own readers are read as well.
        publisher = corpus_sources()
        publisher["tracker_publisher.py"] += '\n\ndef plant(flow_log, delivery):\n    read_flow(flow_log, delivery, "planted-publisher")\n'
        self.assertEqual(sorted(unlisted(machine_names(publisher))), ["planted-publisher"])


# -- two seats -------------------------------------------------------------------------------------------------------

class Sentinel(Exception):
    """A command got past its scope check: the step after it raised this instead of running."""


class FakeTracker:
    """One tracker both machines post to, in this process: each ticket's markers and every comment posted."""

    limits: dict[str, int] = {}

    def __init__(self) -> None:
        self.marks: dict[str, set[str]] = {}
        self.posted: list[tuple[str, str]] = []

    def markers(self, ticket: str) -> set[str]:
        return set(self.marks.get(ticket, set()))

    def status(self, ticket: str) -> dict:
        return {}

    def call(self, operation: str, *args: str) -> dict:
        ticket, stamp = args[args.index("--ticket") + 1], args[args.index("--marker") + 1]
        self.marks.setdefault(ticket, set()).add(stamp)
        self.posted.append((ticket, stamp))
        return {}


class CoLeadFixture(partitions.SharedFixture):
    """a opens the record and admits b; b holds lane-1, and a keeps lane-2, the queue and delivery."""

    def setUp(self) -> None:
        super().setUp()
        self.first = self.open()
        self.second = self.join(self.b)
        self.a.patch({"lanes": [lane_row("lane-1"), lane_row("lane-2")],
                      "planned": [planned("APP-1", "lane-1"), planned("APP-2", "lane-2")]})
        self.give("lane:lane-1", self.b)
        # Neither machine runs a hosted publisher process here: what each command asks of one is recorded.
        self.hosted_calls: list[tuple[str, str]] = []
        self.hosted_options: list[dict] = []

        def hosted_call(c, operation, folder, key, **options) -> dict:
            self.hosted_calls.append((operation, str(folder)))
            self.hosted_options.append(options)
            return {"state": "disabled"}
        patcher = mock.patch.object(rd, "hosted_call", side_effect=hosted_call)
        patcher.start()
        self.addCleanup(patcher.stop)

    def config(self, machine, **extra) -> types.SimpleNamespace:
        """The few settings the runtime reads, for ``machine``'s record."""
        lanes = {"APP-1": "lane-1", "APP-2": "lane-2"}
        return types.SimpleNamespace(**{
            "state": machine.directory, "root": machine.repo, "main": machine.repo, "release": ROOT, "remote": REMOTE,
            "base_branch": "main", "delivery": KEY, "flow_raw": {}, "flow_log": machine.repo / "flow-log",
            "shelf": types.SimpleNamespace(json=lambda name: {"state": {}} if "delivery-views" not in name else None),
            "lane_checkout": lambda key: machine.repo / "lanes" / key,
            "stories": {key: {"lane": lane} for key, lane in lanes.items()},
            "lane_of": lambda key, state=None: lanes[key], "require": lambda key: key, "no_deferrals": True,
            "work": Path("work"), **extra})

    def labels(self) -> tuple[str, str]:
        seats = state_tool.derived_seats(self.a.journal())
        return seats[self.first]["label"], seats[self.second]["label"]


def accept(args) -> None:
    """lead-accept's acceptance, past the record's lock, as lead-accept runs it."""
    rd.accept_story(rd.cfg(), args)


class LeadCommandScopeTests(CoLeadFixture):
    """lead-assign, lead-own and lead-add-lane need delivery, and lead-accept the story's lane: refused elsewhere
    before anything is written, naming the holder."""

    def run_command(self, machine, command, args, after: str) -> str | None:
        """Run ``command`` on ``machine``; the refusal's words, or None once it passed its scope check and reached
        ``after``, which stops it there."""
        c = self.config(machine)
        before = machine.surfaces(self.remote)
        with mock.patch.object(rd, "cfg", return_value=c), mock.patch.object(rd, "require_lead_checkout"), \
                mock.patch.object(rd, after, side_effect=Sentinel):
            try:
                command(args)
            except rd.Stop as refused:
                self.assertEqual(machine.surfaces(self.remote), before)
                return str(refused)
            except Sentinel:
                return None
        self.fail(f"{command.__name__} neither refused nor reached {after}")

    def test_b_assigning_a_lane_owning_files_or_adding_a_lane_while_a_holds_delivery_is_refused_naming_a(self) -> None:
        first_label, _ = self.labels()
        cases = ((rd.lead_assign, types.SimpleNamespace(keys=["APP-1"], lane="lane-1", title="Lane 1", force=False,
                                                        own_co_changed=False, note=None, grant=[]), "plan_problems"),
                 (rd.lead_own, types.SimpleNamespace(), "ownership_lock"),
                 (rd.lead_add_lane, types.SimpleNamespace(lane="lane-3", grant=[]), "ownership_lock"))
        for command, args, after in cases:
            with self.subTest(command.__name__):
                said = self.run_command(self.b, command, args, after)
                self.assertIsNotNone(said)
                self.assertTrue(said.startswith("scope.not_held: only the holder of delivery, seat "
                                                f"{self.first} ({first_label})"), said)
                # The holder's own command gets past the check.
                self.assertIsNone(self.run_command(self.a, command, args, after))

    def accept_args(self, key: str) -> types.SimpleNamespace:
        return types.SimpleNamespace(requeue=None, key=key, checks=None, full_suite=False, reuse=None, why=None,
                                     take=None)

    def no_change(self) -> None:
        """Each lane's story waits for its no-change hand-off to be accepted, as each lane's own write leaves it."""
        for machine, key in ((self.b, "APP-1"), (self.a, "APP-2")):
            entries = machine.state()["planned"]
            machine.patch({"planned": [{**entry, "noChange": {"baseHead": HEAD, "evidence": "Nothing to change.",
                                                    "handedAt": "2026-11-24T00:00:00Z"}}
                                       if entry["subject"] == key else entry for entry in entries]})
            machine.push()
        self.exchange(self.a, self.b)

    def test_b_accepting_its_own_lanes_queued_hand_off_passes_and_as_lane_is_refused_on_b(self) -> None:
        # Each lane's story handed off with a change and queued, as the lead accepts most hand-offs.
        def doc(machine) -> dict:
            state = machine.state()
            queued = [{"subject": key, "lane": lane, "stage": "queued", "pending": True, "head": HEAD}
                      for key, lane in (("APP-1", "lane-1"), ("APP-2", "lane-2"))]
            return {"state": {**state, "queue": queued, "planned": []}, "journal": machine.journal()}
        with mock.patch.object(rd, "pr_review_config", return_value={}):
            for machine, own, other, holder in ((self.b, "APP-1", "APP-2", self.first),
                                                (self.a, "APP-2", "APP-1", self.second)):
                with self.subTest(seat=machine.repo.name), \
                        mock.patch.object(rd, "load_state", side_effect=lambda: doc(machine)), \
                        mock.patch.object(rd._validator(ROOT), "handed_item", lambda state, journal, key: None), \
                        mock.patch.object(rd, "lead_selects", return_value=True):
                    # Past the check, the acceptance reads what the lane handed: stopped there.
                    self.assertIsNone(self.run_command(machine, accept, self.accept_args(own), "handed_additions"))
                    said = self.run_command(machine, accept, self.accept_args(other), "handed_additions")
                    self.assertTrue(said.startswith(f"scope.not_held: only the holder of lane:"), said)
                    self.assertIn(f"seat {holder}", said)

    def test_b_accepting_its_own_lanes_hand_off_passes_and_as_lane_is_refused_on_b(self) -> None:
        self.no_change()
        doc = lambda machine: {"state": machine.state(), "journal": machine.journal()}
        with mock.patch.object(rd, "pr_review_config", return_value={}):
            with mock.patch.object(rd, "load_state", side_effect=lambda: doc(self.b)):
                self.assertIsNone(self.run_command(self.b, accept, self.accept_args("APP-1"),
                                                   "accept_no_change"))
                said = self.run_command(self.b, accept, self.accept_args("APP-2"), "accept_no_change")
            self.assertTrue(said.startswith(f"scope.not_held: only the holder of lane:lane-2, seat {self.first}"), said)
            with mock.patch.object(rd, "load_state", side_effect=lambda: doc(self.a)):
                said = self.run_command(self.a, accept, self.accept_args("APP-1"), "accept_no_change")
                self.assertTrue(said.startswith(f"scope.not_held: only the holder of lane:lane-1, seat {self.second}"))
                self.assertIsNone(self.run_command(self.a, accept, self.accept_args("APP-2"),
                                                   "accept_no_change"))

    def test_the_assignment_message_names_the_seat_the_lane_reports_to(self) -> None:
        first_label, second_label = self.labels()
        self.assertIn(f"You report to {second_label} (seat {self.second}), which holds lane-1",
                      rd.lane_seat_words(self.config(self.a), "lane-1"))
        self.assertIn(f"You report to {first_label} (seat {self.first}), which holds lane-2",
                      rd.lane_seat_words(self.config(self.b), "lane-2"))
        unshared = Path(tempfile.mkdtemp(prefix="unshared-"))
        self.addCleanup(shutil.rmtree, unshared, True)
        state_tool.init(unshared, "Unshared")
        self.assertIsNone(rd.lane_seat_words(types.SimpleNamespace(state=unshared), "lane-1"))


    def test_lead_assign_prints_the_seat_line_in_its_assignment_message_between_the_brief_and_the_stories(self) -> None:
        _, second_label = self.labels()
        c = self.config(self.a, record_state=lambda: {}, issue_url="https://tracker/{key}", label=lambda key: key,
                        lane_brief=Path("brief.md"))
        c.stories = {"APP-1": {"lane": "lane-1", "title": "First"}}
        args = types.SimpleNamespace(keys=["APP-1"], lane="lane-1", title="Lane 1", force=False, own_co_changed=False,
                                     note=None, grant=[])
        out = io.StringIO()
        with mock.patch.object(rd, "cfg", return_value=c), mock.patch.object(rd, "require_lead_checkout"), \
                mock.patch.object(rd, "plan_problems", return_value=[]), \
                mock.patch.object(rd, "story_readiness", return_value=("ready", "")), \
                mock.patch.object(rd, "register_stories"), mock.patch.object(rd, "patch_from"), \
                mock.patch.object(rd, "rebuild_plan"), mock.patch.object(rd, "tracked_at_base", return_value=set()), \
                mock.patch.object(rd, "story_named_files", return_value=[]), \
                mock.patch.object(rd, "co_change_warning", return_value=None), \
                mock.patch.object(rd, "outside_lane", return_value=[]), mock.patch.object(rd, "print_peer_claims"), \
                mock.patch.object(rd, "state_tool"), contextlib.redirect_stdout(out):
            rd.lead_assign(args)
        printed = out.getvalue()
        line = f"You report to {second_label} (seat {self.second}), which holds lane-1"
        self.assertIn(line, printed)
        self.assertLess(printed.index("Read the lane brief first"), printed.index(line))
        self.assertLess(printed.index(line), printed.index("Your stories, in order"))


class ShareRunningTests(CoLeadFixture):
    """lead-share on a's running record, set up unshared, then b joins it by its commands as it would a record opened
    shared (decision 13)."""

    def setUp(self) -> None:
        partitions.SharedFixture.setUp(self)
        directory = self.a.directory
        state_tool.init(directory, "Running")
        state_tool.append_journal(directory, kind="record.started", data={"base": self.base})
        state_tool.patch(directory, writer="lead", version=state_tool.read_state(directory)["version"],
                         changes={"lanes": [lane_row("lane-1"), lane_row("lane-2")],
                                  "planned": [planned("APP-1", "lane-1"), planned("APP-2", "lane-2")]})
        for machine in (self.a, self.b):
            (machine.repo / "flow-log").mkdir()

    def command(self, machine, command, args: types.SimpleNamespace, **extra) -> str:
        """``command`` on ``machine``, as its checkout's lead runs it: what it printed."""
        c = self.config(machine, release_override=None, **extra)
        out = io.StringIO()
        with mock.patch.object(rd, "cfg", return_value=c), mock.patch.object(rd, "require_lead_checkout"), \
                mock.patch.object(rd, "collab_config", return_value=(c, KEY, machine.directory)), \
                contextlib.redirect_stdout(out):
            command(args)
        return out.getvalue()

    def test_a_shared_running_record_is_joined_and_admitted_and_its_holder_gives_the_joiner_a_lane(self) -> None:
        said = self.command(self.a, rd.lead_share, types.SimpleNamespace(label=None))
        first = self.a.seat()
        self.assertIn(f"shared {KEY} as seat {first}", said)
        self.assertIn(f"collab join --key {KEY}", said)
        # With no supervisor running, nothing is asked of one.
        self.assertIn("supervisor: not running", said)
        self.assertFalse((self.a.repo / "flow-log" / f"{KEY}.{rd.SUPERVISOR_RESTART}").exists())
        # Sharing again passes the state tool's refusal on, naming the record.
        with self.assertRaises(rd.Stop) as refused:
            self.command(self.a, rd.lead_share, types.SimpleNamespace(label=None))
        self.assertTrue(str(refused.exception).startswith("collab.record_shared: "), refused.exception)
        self.assertIn(KEY, str(refused.exception))
        # collab join on b builds the record from a's pushed partition and asks for a seat.
        c = self.config(self.b, release_override=None)
        out = io.StringIO()
        with mock.patch.object(rd, "Config", return_value=c), mock.patch.object(rd, "repo", return_value=self.b.repo), \
                mock.patch.object(rd, "collab_folder", return_value=self.b.directory), \
                mock.patch.object(rd, "supervisor_off", return_value=True), mock.patch.object(rd, "register_delivery"), \
                mock.patch.object(rd, "catch_up", return_value=([], None)), contextlib.redirect_stdout(out):
            rd.collab_join(types.SimpleNamespace(key=KEY, label=None))
        second = self.b.seat()
        self.assertIn(f"collab admit --seat {second} --key {KEY}", out.getvalue())
        self.assertEqual([(entry["origin"], entry["kind"]) for entry in self.b.journal()[:len(self.a.journal())]],
                         [(entry["origin"], entry["kind"]) for entry in self.a.journal()])
        self.b.push()
        self.a.take()
        said = self.command(self.a, rd.collab_scope, types.SimpleNamespace(collab_action="admit", seat=second,
                                                                           no_approver=False))
        self.assertTrue(said.startswith("seat.admitted (entry "), said)
        said = self.command(self.a, rd.collab_scope, types.SimpleNamespace(collab_action="give", scope="lane:lane-2",
                                                                           to=second, wait=5.0))
        self.assertTrue(said.startswith("scope.transferred (entry "), said)
        self.a.push()
        self.b.take()
        journal = self.b.journal()
        self.assertTrue(state_tool.derived_seats(journal)[second]["admitted"])
        self.assertEqual(state_tool.holder(journal, "lane:lane-2"), second)
        self.assertEqual(state_tool.holder(journal, "delivery"), first)
        self.assertEqual([item["subject"] for item in self.b.state()["planned"]], ["APP-1", "APP-2"])

    def test_lead_share_refuses_a_checkout_with_no_remote_and_asks_a_running_supervisor_to_restart_after_the_push(
            self) -> None:
        before = partitions.files(self.a.directory)
        with self.assertRaises(rd.Stop) as refused:
            self.command(self.a, rd.lead_share, types.SimpleNamespace(label=None), remote="nowhere")
        self.assertTrue(str(refused.exception).startswith("collab.remote_missing: "), refused.exception)
        self.assertEqual(partitions.files(self.a.directory), before)
        self.assertIsNone(self.a.seat())
        tool = rd._validator(ROOT)
        link, steps = tool._collab(), []
        pushed = link.push
        link.push = lambda directory, *, remote: steps.append("push") or pushed(directory, remote=remote)
        held = (True, {"pid": 4242})
        with mock.patch.object(tool, "_collab", return_value=link), \
                mock.patch.object(rd, "read_lock", side_effect=lambda path: steps.append("restart") or held):
            said = self.command(self.a, rd.lead_share, types.SimpleNamespace(label="Ama"))
        self.assertEqual(steps, ["push", "restart"])
        request = self.a.repo / "flow-log" / f"{KEY}.{rd.SUPERVISOR_RESTART}"
        self.assertEqual(json.loads(request.read_text())["why"], "lead-share")
        self.assertIn("asked the supervisor (pid 4242) to restart its children", said)
        self.assertEqual(self.a.state()["meta"]["collab"]["seats"][self.a.seat()]["label"], "Ama")

    def test_a_push_that_fails_after_the_share_is_said_and_leaves_the_record_shared(self) -> None:
        tool = rd._validator(ROOT)
        link = tool._collab()

        def refused(directory, *, remote):
            raise tool.StateError("collab.git_failed", "git push failed: the remote hung up")
        link.push = refused
        with mock.patch.object(tool, "_collab", return_value=link):
            said = self.command(self.a, rd.lead_share, types.SimpleNamespace(label=None))
        self.assertIn("its partition isn't pushed yet (git push failed: the remote hung up); the sync loop pushes it",
                      said)
        self.assertEqual(self.a.state()["meta"]["collab"]["key"], KEY)


class PassFixture(CoLeadFixture):
    """A supervisor on either seat, and one pass of it with its steps recorded; ``PLANNING`` says which phase."""

    PLANNING = False

    def supervisor(self, machine) -> "rd.Supervisor":
        supervisor = rd.Supervisor(self.config(machine), once=True)
        supervisor.write_lock = lambda: None
        return supervisor

    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.object(rd, "planning_phase", return_value=self.PLANNING)
        patcher.start()
        self.addCleanup(patcher.stop)

    def one_pass(self, machine, real: tuple[str, ...] = (), **extra) -> tuple[list[str], dict]:
        """One supervisor pass on ``machine``, every step but those named ``real`` recorded instead of run: the steps
        it ran, and its entry."""
        ran: list[str] = []
        record = lambda name, value=None: (lambda *args, **kwargs: ran.append(name) or value)
        c = self.config(machine, load_delivery=lambda key: None, **extra)
        supervisor = rd.Supervisor(c, once=True)
        doc = {"state": machine.state(), "journal": machine.journal()}
        logged: list[dict] = []
        patches = [mock.patch.object(rd, name, record(step, value)) for name, step, value in (
            ("reconcile_once", "reconcile", []), ("settle_landings", "regions", ""), ("cleanup_merged", "cleanup", []),
            ("post_merge_step", "fullHealth", ""), ("journal_lens_returns", "lenses", []),
            ("journal_finish_met", "finish", []), ("deferral_breaches", "deferrals", []),
            ("write_peer_waits", "peerWaits", ""), ("write_lane_changes", "laneChanges", ""),
            ("backfill_assignments", "starts", []),
            ("copy_latest", "latest", ""), ("write_needs", "needs", None), ("close_out", "closeOut", ([], False)),
            ("write_friction_stub", "friction", ""), ("auto_grant_step", "grants", ""),
            ("planning_plan_step", "planView", ""), ("inputs_step", "inputs", "")) if step not in real]
        patches += [mock.patch.object(rd, "render_views", lambda c, only=None: ran.append(
                        "publish" if only == "publishers" else "render") or ""),
                    mock.patch.object(rd, "needs_you", return_value=[]), mock.patch.object(rd, "close_holds",
                                                                                         return_value=[]),
                    mock.patch.object(rd, "load_state", return_value=doc),
                    mock.patch.object(rd, "read_log", return_value=[]),
                    mock.patch.object(rd, "append_log", lambda name, key, entry: logged.append(entry)),
                    mock.patch.object(rd.Supervisor, "peer_merges", lambda this, entry: ran.append("peers") or ""),
                    mock.patch.object(rd.Supervisor, "blockers", lambda this: ran.append("blockers") or ""),
                    mock.patch.object(rd.Supervisor, "lose", lambda this: False)]
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            supervisor.one_pass(1)
        return ran, logged[-1]


class SupervisorRoleTests(PassFixture):
    """Each seat's supervisor serves the sync loop, the queue only where it holds it, and runs each pass step by the
    step table. These records are shared deliveries, past planning."""


    def test_every_seat_serves_the_sync_loop_and_only_the_queue_holder_serves_the_queue(self) -> None:
        self.assertEqual(self.supervisor(self.a).wanted_children(), ["collab", "serve"])
        self.assertEqual(self.supervisor(self.b).wanted_children(), ["collab"])
        self.give("queue", self.b)
        self.assertEqual(self.supervisor(self.a).wanted_children(), ["collab"])
        self.assertEqual(self.supervisor(self.b).wanted_children(), ["collab", "serve"])
        # The pass after b ingests the transfer starts its queue.
        started = []
        supervisor = self.supervisor(self.b)
        supervisor.children = {"collab": mock.Mock(poll=lambda: None)}
        with mock.patch.object(rd.Supervisor, "start", lambda this, name: started.append(name)):
            supervisor.align_children()
        self.assertEqual(started, ["serve"])

    def test_a_queue_child_that_exits_once_the_queue_is_handed_on_is_dropped_never_restarted_and_no_blocker(self) -> None:
        exited = mock.Mock(poll=lambda: 1)
        restarted: list[str] = []
        with mock.patch.object(rd.Supervisor, "start", lambda this, name: restarted.append(name)):
            # While a holds the queue, its exited serve is restarted, as before.
            supervisor = self.supervisor(self.a)
            supervisor.children = {"serve": exited}
            supervisor.keep_alive()
            self.assertEqual(restarted, ["serve"])
            restarted.clear()
            self.give("queue", self.b)
            supervisor = self.supervisor(self.a)
            supervisor.children = {"serve": exited, "collab": mock.Mock(poll=lambda: None)}
            for _ in range(rd.CHILD_FLAPS + 2):
                supervisor.keep_alive()
        self.assertEqual(restarted, [])
        self.assertEqual(list(supervisor.children), ["collab"])

    def test_the_restart_lead_share_asks_for_stops_each_child_once_and_the_pass_starts_the_wanted_ones(self) -> None:
        supervisor = self.supervisor(self.a)
        serve = mock.Mock(poll=lambda: None)
        supervisor.children = {"serve": serve}
        request = rd.lead_file(supervisor.c, rd.SUPERVISOR_RESTART)
        request.parent.mkdir(exist_ok=True)
        started: list[str] = []
        with mock.patch.object(rd.Supervisor, "write_lock"), \
                mock.patch.object(rd.Supervisor, "start", lambda this, name: started.append(name)):
            supervisor.restart_if_asked()
            self.assertEqual(supervisor.children, {"serve": serve})
            request.write_text("{}\n")
            supervisor.restart_if_asked()
            supervisor.align_children()
            supervisor.restart_if_asked()
        serve.terminate.assert_called_once_with()
        self.assertFalse(request.exists())
        self.assertEqual(started, ["collab", "serve"])
        self.assertEqual(supervisor.flapping(), ())

    def run_loop(self, machine, during) -> tuple[list[int], list[tuple[int, str]], list[int]]:
        """``machine``'s supervisor run loop for three passes, ``during(number)`` called in each: the passes, each child
        started with the number of passes run before it, and the passes after which its children were stopped."""
        c = self.config(machine)
        c.flow_log.mkdir(parents=True, exist_ok=True)
        supervisor = rd.Supervisor(c, once=False)
        started: list[tuple[int, str]] = []
        passes: list[int] = []
        stopped: list[int] = []

        def one_pass(this, number: int) -> bool:
            passes.append(number)
            during(number)
            if number == 3:
                rd.lead_file(c, "supervisor.stop").write_text("{}")
            return False

        def start(this, name: str) -> None:
            started.append((len(passes), name))
            this.children[name] = mock.Mock(poll=lambda: None)
        noop = lambda *args, **kwargs: None
        patches = [mock.patch.object(rd.Supervisor, name, value) for name, value in (
            ("one_pass", one_pass), ("start", start), ("write_lock", noop), ("keep_awake", noop),
            ("start_live", noop), ("stop_children", lambda this: stopped.append(len(passes))),
            ("lose", lambda this: False))]
        patches += [mock.patch.object(rd, name, value) for name, value in (
            ("supervisor_lock_path", lambda c: c.flow_log / "supervisor.lock"), ("require_no_base_move", noop),
            ("register_delivery", noop), ("start_hosted", noop), ("write_supervisor_status", noop),
            ("clear_suite_checkouts", lambda c: ([], None)), ("read_log", lambda *args: []),
            ("supervisor_pass_seconds", lambda c: 0), ("write_needs", noop), ("render_views", noop),
            ("copy_latest", noop))]
        patches.append(mock.patch.object(rd.signal, "signal", noop))
        with contextlib.ExitStack() as stack, contextlib.redirect_stdout(io.StringIO()):
            for patch in patches:
                stack.enter_context(patch)
            supervisor.run()
        return passes, started, stopped

    def test_the_run_loop_starts_the_queue_on_the_pass_after_the_seat_ingests_the_queue(self) -> None:
        passes, started, _ = self.run_loop(self.b, lambda number: number == 1 and self.give("queue", self.b))
        # The sync loop starts with the supervisor; the queue, given during pass 1, on the loop's turn before pass 2.
        self.assertEqual(passes, [1, 2, 3])
        self.assertEqual(started, [(0, "collab"), (1, "serve")])

    def test_the_run_loop_restarts_every_child_once_on_the_turn_after_lead_share_asks(self) -> None:
        request = rd.lead_file(self.config(self.a), rd.SUPERVISOR_RESTART)
        passes, started, stopped = self.run_loop(self.a, lambda number: number == 1 and request.write_text("{}\n"))
        self.assertEqual(passes, [1, 2, 3])
        # Stopped once before pass 2, and stopped again only as the supervisor ends.
        self.assertEqual(stopped, [1, 3])
        self.assertEqual(started, [(0, "collab"), (0, "serve"), (1, "collab"), (1, "serve")])
        self.assertFalse(request.exists())

    def test_each_pass_step_runs_on_the_machine_the_table_names(self) -> None:
        everywhere = ["inputs", "cleanup", "lenses", "deferrals", "peerWaits", "laneChanges", "blockers", "needs",
                      "render", "latest"]
        ran, entry = self.one_pass(self.a)
        # With nothing holding it, a's close cleans up once more before it closes, and draws the views after.
        self.assertEqual(sorted(ran), sorted(["reconcile", "regions", "fullHealth", "peers", "grants", "finish", "starts",
                                              "publish", "cleanup", "closeOut", "render", *everywhere]))
        ran, entry = self.one_pass(self.b)
        self.assertEqual(sorted(ran), sorted(everywhere))
        self.assertEqual((entry["starts"], entry["publish"]), ("held by another seat: delivery",) * 2)
        self.assertEqual(entry["close"], "closed by the delivery holder's machine")
        # Given the queue, b runs full health; a, keeping delivery, no longer does.
        self.give("queue", self.b)
        self.assertIn("fullHealth", self.one_pass(self.b)[0])
        self.assertNotIn("fullHealth", self.one_pass(self.a)[0])

    def test_the_first_pass_of_the_seat_given_delivery_takes_what_was_carried_and_runs_its_steps(self) -> None:
        rd.give_delivery(self.config(self.a), KEY, self.a.directory, self.second, 1.0)
        self.a.push()
        self.b.take()
        ran, entry = self.one_pass(self.b)
        self.assertTrue(entry["delivery"].startswith(f"took delivery from seat {self.first}"), entry)
        self.assertTrue(collab.delivery_taken(self.b.directory))
        self.assertIn("publish", ran)
        self.assertIn(("start", str(self.b.directory)), self.hosted_calls)
        # Taken once: the next pass takes nothing.
        ran, entry = self.one_pass(self.b)
        self.assertNotIn("delivery", entry)
        self.assertNotIn("publish", self.one_pass(self.a)[0])

    def test_cleanup_lens_returns_and_deferrals_take_only_the_stories_of_the_lanes_this_seat_holds_and_skip_the_integration_review(
            self) -> None:
        doc = lambda machine: {"state": {**machine.state(), "queue": [
            {"subject": "APP-1", "lane": "lane-1", "stage": "merged"},
            {"subject": "APP-2", "lane": "lane-2", "stage": "merged"}], "planned": [
            {"subject": "APP-3", "lane": "lane-1", "stage": "settled"},
            {"subject": "APP-4", "lane": "lane-2", "stage": "settled"}]},
            # The integration review's rounds run under the delivery's key, which is no lane's story.
            "journal": [{"kind": "review.started", "subject": key} for key in ("APP-1", "APP-2", KEY)]}
        for machine, mine, settled in ((self.a, "APP-2", "APP-4"), (self.b, "APP-1", "APP-3")):
            with self.subTest(seat=machine.repo.name):
                c = self.config(machine)
                c.stories.update({"APP-3": {"lane": "lane-1"}, "APP-4": {"lane": "lane-2"}})
                cleaned, read, breached = [], [], []
                (machine.repo / "lanes" / "APP-1" / "work/review/APP-1").mkdir(parents=True, exist_ok=True)
                (machine.repo / "lanes" / "APP-2" / "work/review/APP-2").mkdir(parents=True, exist_ok=True)
                with mock.patch.object(rd, "lane_moved_off", return_value=True), \
                        mock.patch.object(rd, "unaccepted_merge", return_value=False), \
                        mock.patch.object(rd, "clean_story", lambda key: cleaned.append(key) or ("removed", True, [])), \
                        mock.patch.object(rd, "load_state", return_value=doc(machine)), \
                        mock.patch.object(rd, "journal_returns", lambda key, folder, d: read.append(key) or []), \
                        mock.patch.object(rd, "deferred_findings", return_value=[
                            {"story": key, "finding": "f-1", "title": "Later"} for key in ("APP-1", "APP-2")]), \
                        mock.patch.object(rd, "breach_of", return_value=False), \
                        mock.patch.object(rd, "state_tool", lambda *args: "deferral.breached" in args and breached.append(
                            args[args.index("--subject") + 1])):
                    rd.cleanup_merged(c, doc(machine))
                    rd.journal_lens_returns(c)
                    rd.deferral_breaches(c, doc(machine))
                self.assertEqual((cleaned, read, breached), ([mine, settled], [mine], [mine]))


class PlanningPassTests(PassFixture):
    """On a planning record the delivery holder's pass answers section requests and rebuilds the plan when an ingested
    endorsement changes it; every seat draws its own views."""

    PLANNING = True
    SECTION = "plan:## Decisions"

    def test_the_planning_pass_runs_grants_and_the_plan_on_the_delivery_holder_only(self) -> None:
        self.assertEqual(sorted(self.one_pass(self.a)[0]),
                         sorted(["inputs", "grants", "planView", "needs", "render", "latest"]))
        ran, entry = self.one_pass(self.b)
        self.assertEqual(sorted(ran), ["inputs", "latest", "needs", "render"])
        self.assertEqual((entry["grants"], entry["planView"]), ("held by another seat: delivery",) * 2)

    def test_bs_section_request_is_granted_within_one_pass_of_a_with_auto_grant_on_and_kept_with_it_off(self) -> None:
        collab.request_scope(self.b.directory, self.SECTION, "I'm writing the decisions.")
        self.exchange(self.b, self.a)
        ran, entry = self.one_pass(self.a, real=("grants",), flow_raw={"collab": {"autoGrant": False}})
        self.assertEqual(entry["grants"], "none asked")
        self.assertFalse(state_tool.holds(self.a.journal(), self.second, self.SECTION))
        ran, entry = self.one_pass(self.a, real=("grants",), flow_raw={"collab": {"autoGrant": True}})
        self.assertEqual(entry["grants"], "gave 1 plan section(s)")
        self.exchange(self.a, self.b)
        self.assertTrue(state_tool.holds(self.b.journal(), self.second, self.SECTION))
        # Answered once: the next pass gives nothing.
        self.assertEqual(self.one_pass(self.a, real=("grants",), flow_raw={"collab": {"autoGrant": True}})[1]["grants"],
                         "none asked")

    def test_an_endorsement_ingested_from_b_rebuilds_as_plan_on_the_next_pass_and_a_current_plan_is_left(self) -> None:
        commit = HEAD
        self.a.patch({"meta": {"planFile": "docs/plan.md"}})
        rebuilt: list[tuple] = []
        c = self.config(self.a)

        def shown() -> None:
            journal = self.a.journal()
            seats = state_tool.derived_seats(journal)
            (self.a.directory / rd.PLAN_FILE).write_text(json.dumps({"preview": {
                "endorsements": rd.planning_endorsements(journal, seats),
                "approval": rd.plan_sync.preview_approval(journal, seats, commit)}}))
        with mock.patch.object(rd, "plan_at_head", return_value=("text", commit, "2026-11-25T00:00:00Z")), \
                mock.patch.object(rd, "rebuild_planning_plan",
                                  lambda c, plan, key, folder: rebuilt.append((plan, key, folder)) or "plan (preview)"):
            shown()
            self.assertEqual(rd.planning_plan_step(c), "current")
            self.assertEqual(rebuilt, [])
            state_tool.append_journal(self.b.directory, kind="plan.endorsed", data={"commit": commit})
            self.exchange(self.b, self.a)
            self.assertEqual(rd.planning_plan_step(c), "plan (preview)")
            self.assertEqual(rebuilt, [(Path("docs/plan.md"), KEY, self.a.directory)])


class CarriedInputsTests(CoLeadFixture):
    """Each carried flow log reaches the peer with its key and ordering rule (D21); an unshared record writes none."""

    def on(self, machine):
        """Run what follows as ``machine``'s commands: the global config is its own."""
        return mock.patch.object(rd, "cfg", return_value=self.config(machine))

    def carry(self) -> None:
        """Each machine's pass keeps what it carries, the partitions cross, and each takes its peer's in."""
        for machine in (self.a, self.b):
            rd.inputs_step(self.config(machine))
        self.exchange(self.a, self.b)
        for machine in (self.a, self.b):
            rd.inputs_step(self.config(machine))

    def test_each_carried_log_arrives_on_the_peer_with_its_key_and_order(self) -> None:
        decision = state_tool.append_journal(self.a.directory, kind="decision.recorded", subject="APP-1",
                                             data={"text": "X", "why": "A fixture."})
        with self.on(self.b):
            rd.append_log("acceptance", "APP-1", {"head": "h1", "ready": False, "blocked": {}})
            rd.append_log("acceptance", "APP-1", {"head": "h1", "ready": True, "blocked": {}})
            rd.append_log("app-checks", "APP-1", {"name": "one", "mode": "hold", "pass": True, "head": "h1"})
            rd.append_log("app-checks", "APP-1", {"name": "two", "mode": "hold", "pass": False, "head": "h1"})
            rd.append_log("app-checks", "APP-1", {"name": "one", "mode": "hold", "pass": True, "head": "h1"})
            rd.append_log("videos", "APP-1", {"name": "hold", "head": "h1", "digest": "d1"})
            rd.append_log("videos", "APP-1", {"name": "hold", "head": "h1", "digest": "d2"})
        with self.on(self.a):
            rd.append_log("resolutions", KEY, {"journal": decision["id"], "why": "Answered."})
            rd.append_log("full-health", KEY, {"head": "h1", "result": "failed"})
            rd.append_log("full-health", KEY, {"head": "h1", "rerun": True})
            tp.mark(self.a.repo / "flow-log", KEY, decision["id"], None,
                    rd.carried_stamp(self.config(self.a), tp.MARKS, KEY))
        self.carry()
        with self.on(self.a):
            self.assertEqual([(entry["ready"], entry["by"]) for entry in rd.read_log("acceptance", "APP-1")],
                             [(True, self.second)])
            self.assertEqual([(entry["name"], entry["pass"]) for entry in rd.read_log("app-checks", "APP-1")],
                             [("one", True), ("two", False), ("one", True)])
            self.assertEqual([entry["digest"] for entry in rd.read_log("videos", "APP-1")], ["d2"])
        with self.on(self.b):
            local = next(entry["id"] for entry in self.b.journal() if entry["kind"] == "decision.recorded")
            self.assertEqual([entry["journal"] for entry in rd.read_log("resolutions", KEY)], [local])
            self.assertEqual([entry for entry in rd.read_log("full-health", KEY) if "result" in entry][0]["result"],
                             "failed")
            self.assertEqual([entry for entry in rd.read_log("full-health", KEY) if "rerun" in entry], [])
            self.assertEqual([entry["journal"] for entry in tp.read_flow(self.b.repo / "flow-log", KEY, tp.MARKS)],
                             [local])
        # What each machine wrote itself is read alone where only it is wanted, as its partition carries it.
        self.assertEqual(tp.read_flow(self.a.repo / "flow-log", "APP-1", "acceptance", peers=False), [])
        partition, _ = collab.build_partition(self.b.directory)
        self.assertEqual(sorted(partition["carried"]["inputs"]["logs"]), ["acceptance", "app-checks", "videos"])

    def test_a_start_names_the_assignment_it_follows_and_the_publisher_matches_it_by_that(self) -> None:
        assigned = state_tool.append_journal(self.a.directory, kind="lane.assigned", lane="lane-1", subject="APP-1",
                                             data={"title": "First"})
        self.exchange(self.a, self.b)
        local = next(entry["id"] for entry in self.b.journal() if entry["kind"] == "lane.assigned")
        c = self.config(self.b)
        tp.record_lane_start(c.flow_log, KEY, "APP-1", "lane-1", local, rd.carried_stamp(c, tp.LANE_STARTS, "APP-1"))
        self.carry()
        starts = tp.read_flow(self.a.repo / "flow-log", KEY, tp.LANE_STARTS)
        self.assertEqual([(start["subject"], start["assigned"]) for start in starts], [("APP-1", assigned["id"])])

    def test_bs_start_follows_the_carried_assignment_and_as_publisher_matches_it_by_that(self) -> None:
        first = state_tool.append_journal(self.a.directory, kind="lane.assigned", lane="lane-1", subject="APP-1",
                                          data={"title": "First"})
        self.exchange(self.a, self.b)
        c = self.config(self.b)
        # b's clock is behind a's: its start reads as before the assignment, and still follows it.
        with mock.patch.object(tp, "now", return_value="2000-01-01T00:00:00.000000Z"):
            rd.record_start(c, "APP-1", "lane-1", self.b.journal())
        self.assertEqual(len(rd.recorded_starts(c, "APP-1", self.b.journal())), 1)
        self.carry()
        decide = lambda entry: tp.Publisher({"state": self.a.state(), "journal": self.a.journal()}, self.a.directory,
                                            {"mode": "publisher", "problems": [], "transitions": {}}, FakeTracker(),
                                            KEY, self.a.repo / "flow-log").start_decision(entry)
        self.assertIsNone(decide(first))
        # Reassigned before any start of the new assignment: the old start counts for neither.
        again = state_tool.append_journal(self.a.directory, kind="lane.assigned", lane="lane-1", subject="APP-1",
                                          data={"title": "Again"})
        self.carry()
        self.assertEqual(rd.recorded_starts(c, "APP-1", self.b.journal()), [])
        self.assertEqual(decide(again), "wait")
        self.assertIsNone(decide(first))
        later = state_tool.append_journal(self.a.directory, kind="lane.assigned", lane="lane-1", subject="APP-1",
                                          data={"title": "Third"})
        self.assertEqual(decide(again), "reassigned before it started")

    def test_a_non_holder_shows_the_holders_carried_plan_and_builds_none_of_its_own(self) -> None:
        plan = {"schemaVersion": "delivery-plan/1", "updated": "2026-11-25T00:00:00Z", "built": "by a"}
        (self.a.directory / rd.PLAN_FILE).write_text(json.dumps(plan))
        self.carry()
        self.assertEqual(json.loads((self.b.directory / rd.PLAN_FILE).read_text()), plan)
        with self.on(self.b):
            self.assertIsNone(rd.rebuild_plan(self.config(self.b)))
        self.assertEqual(json.loads((self.b.directory / rd.PLAN_FILE).read_text()), plan)

    def test_a_change_to_the_carried_inputs_moves_the_sync_loops_push_mark_and_the_same_inputs_dont(self) -> None:
        before = collab._changes_mark(self.b.directory)
        self.assertTrue(collab.keep_inputs(self.b.directory, {"logs": {}, "checkoutsLeft": ["APP-1"]}))
        moved = collab._changes_mark(self.b.directory)
        self.assertNotEqual(moved, before)
        self.assertFalse(collab.keep_inputs(self.b.directory, {"logs": {}, "checkoutsLeft": ["APP-1"]}))
        self.assertEqual(collab._changes_mark(self.b.directory), moved)

    def test_an_unshared_record_stamps_nothing_and_carries_nothing(self) -> None:
        unshared = Path(tempfile.mkdtemp(prefix="unshared-"))
        self.addCleanup(shutil.rmtree, unshared, True)
        state_tool.init(unshared / "record", "Unshared")
        c = types.SimpleNamespace(state=unshared / "record", release=ROOT, flow_log=unshared / "flow-log",
                                  delivery=KEY, stories={})
        self.assertEqual(rd.inputs_step(c), "unshared")
        with mock.patch.object(rd, "cfg", return_value=c):
            rd.append_log("acceptance", "APP-1", {"head": "h1"})
            self.assertEqual([sorted(entry) for entry in rd.read_log("acceptance", "APP-1")], [["at", "head"]])
        self.assertFalse((c.state / collab.CARRIED_FILE).exists())
        self.assertEqual(sorted(path.name for path in c.flow_log.iterdir()), [f"APP-1.acceptance.jsonl"])


class AcrossSeatsFixture(CoLeadFixture):
    """Commands and pass steps run as either machine, with what each carries crossing between them."""

    def on(self, machine, **extra):
        """Run what follows as ``machine``'s commands: the global config, record and checkout are its own."""
        c = self.config(machine, **extra)
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(rd, "cfg", return_value=c))
        stack.enter_context(mock.patch.object(rd, "repo", return_value=machine.repo))
        stack.enter_context(mock.patch.object(rd, "load_state",
                                              lambda: {"state": machine.state(), "journal": machine.journal()}))
        stack.enter_context(mock.patch.object(rd, "state_tool", lambda *args, **kwargs: self.journalled(machine, args)))
        return stack

    def journalled(self, machine, args: tuple) -> None:
        """The state tool's `journal` on ``machine``'s record, as a command runs it."""
        self.assertEqual(args[0], "journal", args)
        value = lambda flag: args[args.index(flag) + 1] if flag in args else None
        state_tool.append_journal(machine.directory, kind=value("--kind"), subject=value("--subject"),
                                  lane=value("--lane"), data=json.loads(value("--data") or "{}"))

    def carry(self) -> None:
        """Each machine's pass keeps what it carries, the partitions cross, and each takes its peer's in."""
        for machine in (self.a, self.b):
            rd.inputs_step(self.config(machine))
        self.exchange(self.a, self.b)
        for machine in (self.a, self.b):
            rd.inputs_step(self.config(machine))

    def merged(self, key: str, lane: str) -> None:
        """``key`` handed off on b, which holds ``lane``, and merged by a's queue, on both machines."""
        state_tool.handoff(self.b.directory, lane=lane, subject=key, head=HEAD, change_request="cr-1")
        self.exchange(self.b, self.a)
        state_tool.patch(self.a.directory, writer="runner", version=self.a.state()["version"],
                         selector=f"queue[subject={key}]", changes={"stage": "merged"})
        self.exchange(self.a, self.b)


class CloseAcrossSeatsTests(AcrossSeatsFixture):
    """The close waits for each peer's cleanup; peers count the delivery closed only once its holder archived it."""

    def holds(self, machine) -> list[str]:
        with self.on(machine), mock.patch.object(rd, "open_work", return_value=[]), \
                mock.patch.object(rd, "decision_owed", return_value=False):
            return rd.close_holds(self.config(machine), {"state": machine.state(), "journal": machine.journal()}, [])

    def archive(self, machine, closed: dict) -> None:
        """The holder's close archived: closed.json names its closing entry, as the close-out writes it."""
        c = self.config(machine)
        c.flow_log.mkdir(parents=True, exist_ok=True)
        rd.lead_file(c, "closed.json").write_text(json.dumps({"archive": str(machine.repo / "archive"),
                                                              "entry": closed["id"], "by": "lead-close"}))

    def test_the_close_waits_for_bs_checkout_and_b_counts_it_closed_only_after_as_archive(self) -> None:
        self.merged("APP-1", "lane-1")
        self.exchange(self.a, self.b)
        checkout = self.config(self.b).lane_checkout("APP-1")
        checkout.mkdir(parents=True)
        self.carry()
        self.assertIn("not cleaned up: APP-1", self.holds(self.a))
        shutil.rmtree(checkout)
        self.carry()
        self.assertNotIn("not cleaned up: APP-1", self.holds(self.a))
        closed = state_tool.append_journal(self.a.directory, kind="delivery.closed", data={})
        self.carry()
        # Between the close and its archive the close goes on on a, and neither machine counts it closed.
        self.assertFalse(rd.closed_by_holder(self.config(self.b)))
        registry = types.SimpleNamespace(state_of=lambda key, d: self.b.directory, release=ROOT)
        self.assertFalse(rd.Config.closed_here(registry, KEY, {}))
        self.archive(self.a, closed)
        self.carry()
        self.assertTrue(rd.closed_by_holder(self.config(self.b)))
        self.assertFalse(rd.closed_by_holder(self.config(self.a)))
        # The registry of b's machine counts the delivery closed too, with no closed.json of its own.
        self.assertTrue(rd.Config.closed_here(registry, KEY, {}))

    def test_a_close_reopened_before_its_archive_stays_open_on_both_machines(self) -> None:
        closed = state_tool.append_journal(self.a.directory, kind="delivery.closed", data={})
        state_tool.append_journal(self.a.directory, kind="lane.assigned", lane="lane-2", subject="APP-2",
                                  data={"title": "Again"})
        self.archive(self.a, closed)
        self.carry()
        self.assertFalse(rd.closed_by_holder(self.config(self.b)))

    def quiet_pass(self, machine, **patches):
        """``machine``'s supervisor pass with every step but the close stubbed, and its close-out by ``patches``."""
        stack = contextlib.ExitStack()
        stack.enter_context(self.on(machine))
        for name, value in {"planning_phase": False, "needs_you": [], "write_needs": None, "render_views": "",
                            "copy_latest": None, "append_log": None, "read_log": [], "cleanup_merged": [],
                            "journal_lens_returns": [], "deferral_breaches": [], "write_peer_waits": None,
                            "write_lane_changes": None, "reconcile_once": [], "settle_landings": "",
                            "post_merge_step": "", "journal_finish_met": [], "auto_grant_step": "",
                            "take_delivery": None, **patches}.items():
            stack.enter_context(mock.patch.object(rd, name, value if callable(value) else mock.Mock(return_value=value)))
        stack.enter_context(mock.patch.object(rd.Supervisor, "blockers", lambda this: ""))
        stack.enter_context(mock.patch.object(rd.Supervisor, "peer_merges", lambda this, entry: ""))
        stack.enter_context(mock.patch.object(rd.Supervisor, "lose", lambda this: False))
        return stack

    def test_the_holders_closing_pass_pushes_the_archived_close_and_b_counts_it_closed(self) -> None:
        closed = state_tool.append_journal(self.a.directory, kind="delivery.closed", data={})
        self.exchange(self.a, self.b)
        supervisor = rd.Supervisor(self.config(self.a, load_delivery=lambda key: None), once=True)
        with self.quiet_pass(self.a, close_holds=[], close_out=lambda c, flapping, once: (
                self.archive(self.a, closed), ([], True))[1]):
            self.assertTrue(supervisor.one_pass(1))
        # No pass runs on a after its close: what it pushed as it closed is all b has.
        self.b.take()
        self.assertTrue(rd.closed_by_holder(self.config(self.b)))

    def test_lead_close_on_the_holder_pushes_the_archived_close_and_b_counts_it_closed(self) -> None:
        state_tool.append_journal(self.a.directory, kind="delivery.closed", data={})
        self.exchange(self.a, self.b)
        extra = {"binding_path": self.a.repo / ".agents/orchestration.json"}
        (self.a.repo / "archive").mkdir(exist_ok=True)  # closed.json is written at the archive's top too
        # What lead-close does after the views' second render isn't this test's: it stops there.
        with self.on(self.a, **extra), mock.patch.object(rd, "git", return_value=""), \
                mock.patch.object(rd, "decision_owed", return_value=False), \
                mock.patch.object(rd, "ask_supervisor_to_stop", return_value=""), \
                mock.patch.object(rd, "stop_full_health_run", return_value=None), \
                mock.patch.object(rd, "delivery_posture", return_value={"posture": "gate"}), \
                mock.patch.object(rd, "note_posture"), mock.patch.object(rd, "plan_lock", lambda c: contextlib.nullcontext()), \
                mock.patch.object(rd, "clean_story", return_value=("nothing", [], [])), \
                mock.patch.object(rd, "tracker_left", return_value=None), \
                mock.patch.object(rd, "archive_delivery", return_value=(self.a.repo / "archive", [])), \
                mock.patch.object(rd, "finish_close", return_value=[]), \
                mock.patch.object(rd, "closed_full_health", return_value={}), \
                mock.patch.object(rd, "recorded_live", side_effect=Sentinel), self.assertRaises(Sentinel):
            rd.lead_close(types.SimpleNamespace(without_compounding=None))
        self.b.take()
        self.assertTrue(rd.closed_by_holder(self.config(self.b)))

    def test_bs_supervisor_stops_once_as_archive_is_carried(self) -> None:
        closed = state_tool.append_journal(self.a.directory, kind="delivery.closed", data={})
        self.archive(self.a, closed)
        self.carry()
        supervisor = rd.Supervisor(self.config(self.b, load_delivery=lambda key: None), once=True)
        with self.on(self.b), mock.patch.object(rd, "planning_phase", return_value=False), \
                mock.patch.object(rd, "needs_you", return_value=[]), mock.patch.object(rd, "write_needs"), \
                mock.patch.object(rd, "render_views", return_value=""), mock.patch.object(rd, "copy_latest"), \
                mock.patch.object(rd, "append_log"), mock.patch.object(rd, "read_log", return_value=[]), \
                mock.patch.object(rd.Supervisor, "blockers", lambda this: ""), \
                mock.patch.object(rd.Supervisor, "lose", lambda this: False), \
                mock.patch.object(rd, "cleanup_merged", return_value=[]), \
                mock.patch.object(rd, "journal_lens_returns", return_value=[]), \
                mock.patch.object(rd, "deferral_breaches", return_value=[]), \
                mock.patch.object(rd, "write_peer_waits"), mock.patch.object(rd, "write_lane_changes"):
            self.assertTrue(supervisor.one_pass(1))


class FullHealthAcrossSeatsTests(AcrossSeatsFixture):
    """Full health runs once a head, on the queue holder's machine; a rerun is asked for from any seat by the copied
    `at`; posture notes dedupe by the journal whichever seat wrote them."""

    HEAD = "1" * 40

    def setUp(self) -> None:
        super().setUp()
        self.give("queue", self.b)

    def step(self, machine) -> tuple[bool, str]:
        c = self.config(machine, shelf=types.SimpleNamespace(json=lambda name: {"fullHealth": ["true"]}),
                        remote="origin", base_branch="main")
        with self.on(machine), mock.patch.object(rd, "delivery_posture", return_value={"posture": "gate"}), \
                mock.patch.object(rd, "note_posture"), mock.patch.object(rd, "declared_words", return_value=""), \
                mock.patch.object(rd, "full_health_running", return_value=None), mock.patch.object(rd, "git"), \
                mock.patch.object(rd, "base_head", return_value=self.HEAD), \
                mock.patch.object(rd, "launch_full_health", side_effect=AssertionError("launched")):
            return rd.full_health_step(c)

    def test_the_delivery_holder_launches_nothing_and_takes_the_queue_holders_result(self) -> None:
        self.assertEqual(self.step(self.a), (False, f"fullHealth: waiting for seat {self.second}, which holds the "
                                                    f"queue, to run it at {self.HEAD[:10]}"))
        with self.on(self.b):
            rd.append_log("full-health", KEY, {"head": self.HEAD, "result": "passed"})
        self.carry()
        self.assertEqual(self.step(self.a), (True, f"fullHealth passed at {self.HEAD[:10]}"))

    def test_a_rerun_asked_for_off_the_queue_holder_names_the_failed_results_at(self) -> None:
        with self.on(self.b):
            rd.append_log("full-health", KEY, {"head": self.HEAD, "result": "failed"})
        self.carry()
        with self.on(self.a):
            last, rerun = rd.full_health_results(self.config(self.a), self.HEAD)
        self.assertEqual((last["result"], rerun), ("failed", False))
        # a, not holding the queue, asks for it through the command.
        with self.on(self.a), mock.patch.object(rd, "git"), mock.patch.object(rd, "base_head", return_value=self.HEAD), \
                mock.patch.object(rd, "delivery_posture", return_value={"posture": "gate"}), \
                mock.patch.object(rd, "base_breaks_standing", return_value=[]), contextlib.redirect_stdout(io.StringIO()):
            rd.lead_resolve(types.SimpleNamespace(id="full-health", why="Flaky host."))
        asked = [entry for entry in self.a.journal() if entry["kind"] == "fullhealth.rerun"]
        self.assertEqual([entry["data"]["at"] for entry in asked], [last["at"]])
        self.assertEqual([entry for entry in tp.read_flow(self.a.repo / "flow-log", KEY, "full-health", peers=False)
                          if entry.get("rerun")], [])
        self.carry()
        with self.on(self.b):
            self.assertEqual(rd.full_health_results(self.config(self.b), self.HEAD)[1], True)
            rd.append_log("full-health", KEY, {"head": self.HEAD, "result": "passed"})
            # The rerun named the failed result: the later one stands on its own.
            self.assertEqual(rd.full_health_results(self.config(self.b), self.HEAD), (mock.ANY, False))

    def test_the_queue_holder_runs_a_delivery_that_merged_nothing_once_every_finish_line_is_met(self) -> None:
        c = self.config(self.b, shelf=types.SimpleNamespace(json=lambda name: {"fullHealth": ["true"]}),
                        remote="origin", base_branch="main")
        launched = []
        for lines, met, said in (([{"id": "L1"}], [], "fullHealth: nothing merged yet"),
                                 ([{"id": "L1"}], ["L1"], "launched"), ([], [], "launched")):
            doc = {"state": {**self.b.state(), "finish": lines},
                   "journal": [{"kind": "finish.met", "data": {"finish": line}} for line in met]}
            with self.on(self.b), mock.patch.object(rd, "load_state", return_value=doc), \
                    mock.patch.object(rd, "delivery_posture", return_value={"posture": "gate"}), \
                    mock.patch.object(rd, "note_posture"), mock.patch.object(rd, "declared_words", return_value=""), \
                    mock.patch.object(rd, "reap_full_health_starts"), mock.patch.object(rd, "git"), \
                    mock.patch.object(rd, "full_health_running", return_value=None), \
                    mock.patch.object(rd, "base_head", return_value=self.HEAD), \
                    mock.patch.object(rd, "launch_full_health", lambda *args: launched.append(args) or "launched"):
                self.assertEqual(rd.post_merge_step(c), said)
        self.assertEqual(len(launched), 2)

    def test_both_seats_lists_stamp_a_draft_as_the_queue_holders_and_only_its_holder_reads_you(self) -> None:
        state_tool.handoff(self.b.directory, lane="lane-1", subject="APP-1", head=HEAD, change_request="cr-1")
        self.exchange(self.b, self.a)
        listed = {}
        for machine in (self.a, self.b):
            c = self.config(machine, forge={"mergeNeedsReady": True})
            with self.on(machine), mock.patch.multiple(
                    rd, tracker_conf=lambda c: {}, base_head=lambda c: None, full_health_running=lambda c: None,
                    read_log=lambda *a, **k: [], lead_listener=lambda *a, **k: {"pid": 1}, authority=lambda: {},
                    decision_owed=lambda c, doc: False, lane_change_needs=lambda c, state: []), \
                    mock.patch.object(tp, "needs_you", lambda *a, **k: []):
                [listed[machine.seat()]] = [item for item in rd.needs_you(c, {"state": machine.state(),
                                                                             "journal": machine.journal()})
                                            if item["kind"] == "drafts"]
        self.assertEqual({seat: (item["scope"], item["seat"]) for seat, item in listed.items()},
                         {self.first: ("queue", self.second), self.second: ("queue", self.second)})
        label_b = self.labels()[1]
        self.assertEqual((listed[self.second]["said"]["who"], listed[self.first]["said"]["who"]), ("You", label_b))
        self.assertEqual({item["saidAll"]["who"] for item in listed.values()}, {label_b})

    def test_a_posture_note_one_seat_journalled_is_not_journalled_again_by_the_other(self) -> None:
        facts = {"from": "gate", "to": "focused", "source": "AGENTS.md", "why": "A declared posture."}
        with self.on(self.a):
            rd.journal_posture(self.config(self.a), "posture.changed", facts)
            rd.journal_posture(self.config(self.a), "fullhealth.skipped",
                               {"head": self.HEAD, "posture": "focused", "source": "AGENTS.md", "why": "Declared."})
        self.exchange(self.a, self.b)
        with self.on(self.b):
            rd.journal_posture(self.config(self.b), "posture.changed", {**facts, "why": "Seen again."})
            rd.journal_posture(self.config(self.b), "fullhealth.skipped",
                               {"head": self.HEAD, "posture": "focused", "source": "AGENTS.md", "why": "Again."})
            rd.journal_posture(self.config(self.b), "posture.changed", {**facts, "from": "focused", "to": "gate"})
            rd.journal_posture(self.config(self.b), "fullhealth.skipped",
                               {"head": "2" * 40, "posture": "focused", "source": "AGENTS.md", "why": "A new head."})
        kinds = [entry["kind"] for entry in self.b.journal() if entry["kind"] in ("posture.changed", "fullhealth.skipped")]
        self.assertEqual(kinds, ["posture.changed", "fullhealth.skipped", "posture.changed", "fullhealth.skipped"])


class BlockerAcrossSeatsTests(AcrossSeatsFixture):
    """A blocker resolved on one seat leaves every seat's "Needs you": the resolution travels in the carried
    resolutions log, by the blocker's origin, whichever seat recorded or resolved it."""

    def blockers(self, machine) -> list[str]:
        """The blocker items ``machine``'s pass lists, by their text, with nothing outside the record answering."""
        with self.on(machine), mock.patch.multiple(
                rd, tracker_conf=lambda c: {}, base_head=lambda c: None, full_health_running=lambda c: None,
                lead_listener=lambda *a, **k: {"pid": 1}, decision_owed=lambda c, doc: False,
                lane_change_needs=lambda c, state: []), mock.patch.object(tp, "needs_you", lambda *a, **k: []):
            listed = rd.needs_you(self.config(machine, forge={}), {"state": machine.state(), "journal": machine.journal()})
        return [item["text"] for item in listed if item["kind"] == "blocker"]

    def resolve(self, machine, text: str) -> None:
        """``machine``'s lead resolves the blocker it reads with ``text``, as lead-resolve does."""
        [entry] = [e for e in machine.journal() if e["kind"] == "blocker.recorded" and e["data"]["text"] == text]
        with self.on(machine), contextlib.redirect_stdout(io.StringIO()):
            rd.lead_resolve(types.SimpleNamespace(id=str(entry["id"]), why="Fixed upstream."))

    def test_a_blocker_resolved_on_either_seat_is_gone_from_both_lists(self) -> None:
        for recorder, resolver in ((self.a, self.a), (self.a, self.b), (self.b, self.b), (self.b, self.a)):
            text = f"blocked, recorded on {recorder.repo.name}, resolved on {resolver.repo.name}"
            state_tool.append_journal(recorder.directory, kind="blocker.recorded", data={"text": text})
            self.carry()
            # Both seats list it before it is resolved.
            self.assertEqual([any(text in said for said in self.blockers(m)) for m in (self.a, self.b)], [True, True],
                             text)
            self.resolve(resolver, text)
            self.carry()
            self.assertEqual([any(text in said for said in self.blockers(m)) for m in (self.a, self.b)], [False, False],
                             text)
class ListenerAcrossSeatsTests(AcrossSeatsFixture):
    """With no lead-wait running, a seat's "The lead isn't listening" item names only the lanes it holds, and the
    pieces in the queue on them: another seat's lanes are that seat's lead's to hear."""

    def listening(self, machine, lanes: dict[str, str], queue: list[dict] = ()) -> list[str]:
        """The listener item's text in ``machine``'s pass, with the lanes in the states given and no lead-wait."""
        state = machine.state()
        state["lanes"] = [{**row, "state": lanes.get(row["id"], "idle")} for row in state["lanes"]]
        state["queue"] = [*state["queue"], *queue]
        with self.on(machine), mock.patch.multiple(
                rd, tracker_conf=lambda c: {}, base_head=lambda c: None, full_health_running=lambda c: None,
                lead_listener=lambda *a, **k: None, decision_owed=lambda c, doc: False, read_log=lambda *a, **k: [],
                lane_change_needs=lambda c, state: []), mock.patch.object(tp, "needs_you", lambda *a, **k: []):
            listed = rd.needs_you(self.config(machine, forge={}), {"state": state, "journal": machine.journal()})
        return [item["text"] for item in listed if item["kind"] == "listener"]

    def test_a_seat_with_no_lead_wait_names_only_its_own_lanes(self) -> None:
        # a holds lane 2, b holds lane 1.
        self.assertEqual(self.listening(self.b, {"lane-2": "working"}), [])
        self.assertEqual(self.listening(self.b, {"lane-1": "working", "lane-2": "working"}),
                         ["Lane 1 can't reach the lead. A hand-off or question from it will wait unseen until the lead "
                          "is watching again."])
        self.assertEqual(self.listening(self.a, {"lane-1": "working", "lane-2": "working"}),
                         ["Lane 2 can't reach the lead. A hand-off or question from it will wait unseen until the lead "
                          "is watching again."])
        # A piece in the queue is its lane's seat's to hear.
        piece = {"order": 1, "subject": "APP-2", "title": "Two", "lane": "lane-2", "stage": "queued", "head": HEAD,
                 "syncedHead": None, "leadInputs": [], "reportedRounds": 1, "runId": None, "checks": []}
        self.assertEqual(self.listening(self.b, {}, [piece]), [])
        self.assertEqual(len(self.listening(self.a, {}, [piece])), 1)
        # A piece on no lane is the queue holder's, a here.
        self.assertEqual([len(self.listening(m, {}, [{**piece, "lane": None}])) for m in (self.a, self.b)], [1, 0])


class SeatNeedsTests(AcrossSeatsFixture):
    """What only a shared record can need: a peer's updates held, a peer on another release, this checkout's seat split,
    a seat asking to join, and a scope asked for. Each is a "Needs you" item whose call is the seat that can act."""

    def needs(self, machine, **collab) -> dict[str, dict]:
        """``machine``'s pass's items of the shared kinds, by kind, its record's local collab member changed by
        ``collab`` as ingest would leave it, with nothing outside the record answering."""
        state = machine.state()
        state["meta"]["collab"] = {**state["meta"]["collab"], **collab}
        with self.on(machine), mock.patch.multiple(
                rd, tracker_conf=lambda c: {}, base_head=lambda c: None, full_health_running=lambda c: None,
                lead_listener=lambda *a, **k: {"pid": 1}, decision_owed=lambda c, doc: False, read_log=lambda *a, **k: [],
                lane_change_needs=lambda c, state: []), mock.patch.object(tp, "needs_you", lambda *a, **k: []):
            listed = rd.needs_you(self.config(machine, forge={}), {"state": state, "journal": machine.journal()})
        shared = [item for item in listed
                  if item["kind"] in ("peerHeld", "generationDiffers", "seatSplit", "seatRequest", "scopeRequest")]
        # Each is listed once, and none holds the close: each is the record's word, not a finish line.
        self.assertEqual(len({item["kind"] for item in shared}), len(shared), [item["kind"] for item in shared])
        self.assertEqual([item["kind"] for item in shared if item["holding"]], [])
        return {item["kind"]: item for item in shared}

    def test_a_peer_held_for_its_updates_or_its_release_is_named_on_the_machine_that_reads_it(self) -> None:
        label_a, label_b = self.labels()
        self.assertEqual(self.needs(self.a), {})
        peer = lambda reason: {self.second: {"through": 3, "fetchedAt": "2026-11-26T00:00:00Z", "heldReason": reason}}
        held = self.needs(self.a, peers=peer("slice_invalid"))
        self.assertEqual(list(held), ["peerHeld"])
        self.assertEqual((held["peerHeld"]["said"]["headline"], held["peerHeld"]["scope"], held["peerHeld"]["seat"]),
                         (f"{label_b}'s updates are held", f"seat:{self.first}", self.first))
        self.assertFalse(held["peerHeld"]["holding"])
        older = self.needs(self.a, peers=peer("generation_differs"))
        self.assertEqual(list(older), ["generationDiffers"])
        self.assertEqual((older["generationDiffers"]["said"]["headline"], older["generationDiffers"]["scope"]),
                         (f"{label_b} writes with another release", f"seat:{self.first}"))
        self.assertIn("lead-upgrade-writer", older["generationDiffers"]["text"])
        # A peer read again is held no more.
        self.assertEqual(self.needs(self.a, peers=peer(None)), {})

    def test_a_split_seat_is_named_on_its_own_machine(self) -> None:
        split = self.needs(self.b, heldReason="seat_split")
        self.assertEqual(list(split), ["seatSplit"])
        self.assertEqual((split["seatSplit"]["said"]["headline"], split["seatSplit"]["scope"], split["seatSplit"]["seat"]),
                         ("This checkout's seat split", f"seat:{self.second}", self.second))

    def test_a_seat_asking_to_join_is_the_delivery_holders_call_until_it_is_admitted(self) -> None:
        label_a = self.labels()[0]
        third = self.join(self.c, admit=False)
        label_c = state_tool.derived_seats(self.a.journal())[third]["label"]
        asked = self.needs(self.a)
        self.assertEqual(list(asked), ["seatRequest"])
        self.assertEqual((asked["seatRequest"]["said"]["headline"], asked["seatRequest"]["scope"],
                          asked["seatRequest"]["seat"], asked["seatRequest"]["said"]["who"]),
                         (f"{label_c} asks to join", "delivery", self.first, "The lead"))
        self.exchange(self.a, self.b)
        self.assertEqual(self.needs(self.b)["seatRequest"]["said"]["who"], f"{label_a}'s lead")
        collab.admit_seat(self.a.directory, third)
        self.assertEqual(self.needs(self.a), {})

    def test_a_scope_asked_for_is_its_holders_call_until_it_is_given_or_kept(self) -> None:
        label_a, label_b = self.labels()
        collab.request_scope(self.b.directory, "queue", "I'll run the queue tonight.")
        self.exchange(self.b, self.a)
        for machine, who in ((self.a, "The lead"), (self.b, f"{label_a}'s lead")):
            asked = self.needs(machine)["scopeRequest"]
            self.assertEqual((asked["said"]["headline"], asked["said"]["why"], asked["scope"], asked["seat"],
                              asked["said"]["who"]),
                             (f"{label_b} asks for queue", "I'll run the queue tonight.", "queue", self.first, who))
        request = next(entry for entry in self.a.journal() if entry["kind"] == "scope.requested")
        collab.decline_request(self.a.directory, request["id"])
        self.assertEqual(self.needs(self.a), {})


class EvidenceAcrossSeatsTests(AcrossSeatsFixture):
    """D22: only the delivery holder records and publishes evidence, from the carried app-checks log in lane-tenure
    order, on the merged base; lane clips never count; taking delivery sets the earlier page aside."""

    SPEC = lambda self, name: {"path": f"/{name}", "holds": ["api"], "fails": [], "clicks": []}

    def check(self, machine, name: str, passed: bool = True, passthrough: list | None = None,
              head: str | None = "h1", mode: str = "hold") -> None:
        with self.on(machine):
            rd.append_log("app-checks", "APP-1", {"name": name, "mode": mode, "pass": passed, "head": head,
                                                  "specValue": self.SPEC(name), "passthrough": passthrough or []})

    def chosen(self, machine, mode: str = "hold") -> str | None:
        with self.on(machine):
            found = rd.carried_check("APP-1", mode)
        return found["spec"]["path"] if found else None

    def test_the_holder_records_a_peer_lanes_story_from_its_carried_log_in_tenure_order_whatever_the_clocks(self) -> None:
        self.check(self.b, "s1")
        self.check(self.b, "s2", passed=False)
        self.check(self.b, "f1", mode="fail")
        self.check(self.b, "s3", passthrough=["--flag"])
        self.check(self.b, "base", head=None)
        self.carry()
        self.assertEqual((self.chosen(self.a), self.chosen(self.a, "fail")), ("/s1", "/f1"))
        self.check(self.b, "s4")
        self.carry()
        self.assertEqual(self.chosen(self.a), "/s4")
        # The lane moves to a, whose clock is behind b's: its later tenure's hold still wins.
        collab.give_scope(self.b.directory, "lane:lane-1", self.first)
        self.exchange(self.b, self.a)
        with mock.patch.object(rd, "now", return_value="2000-01-01T00:00:00.000000Z"):
            self.check(self.a, "sa")
        self.carry()
        self.assertEqual(self.chosen(self.a), "/sa")
        self.assertEqual(self.chosen(self.b), "/sa")

    def test_the_holders_lead_evidence_record_records_the_carried_specs(self) -> None:
        self.check(self.b, "s1")
        self.check(self.b, "s4")
        self.check(self.b, "f1", mode="fail")
        self.carry()
        recorded = []
        extra = {"label": lambda key: key, "stories": {"APP-1": {"lane": "lane-1", "title": "First"},
                                                       "APP-2": {"lane": "lane-2", "title": "Second"}}}
        with self.on(self.a, **extra), mock.patch.object(rd, "stamped", return_value={"head": "h9"}), \
                mock.patch.object(rd, "review_dir", lambda key: self.a.repo / "work/review" / key), \
                mock.patch.object(rd, "app_video", lambda ns: recorded.append((ns.mode, ns.path))), \
                contextlib.redirect_stdout(io.StringIO()):
            rd.lead_evidence(types.SimpleNamespace(action="record", keys=["APP-1"], after_build=str(self.a.repo)))
        self.assertEqual(recorded, [("hold", "/s4"), ("fail", "/f1")])

    def test_a_lane_that_returns_keeps_the_hold_written_while_it_was_away(self) -> None:
        collab.give_scope(self.b.directory, "lane:lane-1", self.first)
        self.exchange(self.b, self.a)
        self.check(self.a, "sa")
        collab.give_scope(self.a.directory, "lane:lane-1", self.second)
        self.exchange(self.a, self.b)
        with mock.patch.object(rd, "now", return_value="2000-01-01T00:00:00.000000Z"):
            self.check(self.b, "sb")
        self.carry()
        collab.give_scope(self.b.directory, "lane:lane-1", self.first)
        self.exchange(self.b, self.a)
        self.carry()
        self.assertEqual(self.chosen(self.a), "/sb")

    def surfaces(self, machine, out: Path) -> dict:
        folder = machine.directory.parent
        return {**machine.surfaces(self.remote), **(partitions.files(folder) if folder.exists() else {}),
                **(partitions.files(out) if out.exists() else {}),
                **(partitions.files(machine.repo / "work") if (machine.repo / "work").exists() else {})}

    def test_every_lead_evidence_write_on_b_is_refused_and_changes_nothing(self) -> None:
        out = self.b.repo / "evidence-out"
        out.mkdir()
        (out / "index.html").write_text("<p>kept</p>")
        (self.b.directory.parent / rd.EVIDENCE_NOTES).write_text(json.dumps({"title": "b's"}))
        (self.b.repo / "work/review/APP-1/videos").mkdir(parents=True)
        for action in ("record", "page", "published"):
            with self.subTest(action=action):
                args = types.SimpleNamespace(action=action, keys=["APP-1"], after_build=str(self.b.repo), url="u",
                                             out=str(out), title="Mine", intro=None, note=[])
                before = self.surfaces(self.b, out)
                with self.on(self.b), self.assertRaises(rd.Stop) as refused:
                    rd.lead_evidence(args)
                self.assertTrue(str(refused.exception).startswith("scope.not_held: only the holder of delivery"),
                                refused.exception)
                self.assertEqual(self.surfaces(self.b, out), before)

    def test_only_the_merged_base_counts_never_a_lane_checkout_or_its_kept_copy(self) -> None:
        with self.on(self.a), mock.patch.object(rd, "evidence_dir", return_value=self.a.repo / "kept/APP-1"):
            self.assertEqual(rd.story_folders("APP-1"), [self.a.repo / "work" / "review" / "APP-1"])

    def test_taking_delivery_sets_the_takers_old_page_aside_and_keeps_the_givers_words(self) -> None:
        (self.a.directory.parent / rd.EVIDENCE_NOTES).write_text(json.dumps({"title": "a's", "intro": None,
                                                                            "notes": {}}))
        (self.b.directory.parent / rd.EVIDENCE_PAGE).write_text(json.dumps({"url": "old", "clips": {}}))
        (self.b.directory.parent / rd.EVIDENCE_NOTES).write_text(json.dumps({"title": "b's"}))
        old = self.b.repo / "work/review/APP-1/videos"
        old.mkdir(parents=True)
        stub = rd.friction_stub_path(self.config(self.a))
        stub.parent.mkdir(parents=True, exist_ok=True)
        stub.write_text("# Friction\n\na's notes.\n")
        rd.give_delivery(self.config(self.a), KEY, self.a.directory, self.second, 1.0)
        self.a.push()
        self.b.take()
        rd.take_delivery(self.config(self.b))
        self.assertFalse((self.b.directory.parent / rd.EVIDENCE_PAGE).exists())
        self.assertFalse(old.exists())
        self.assertEqual(json.loads((self.b.directory.parent / rd.EVIDENCE_NOTES).read_text())["title"], "a's")
        self.assertEqual(rd.friction_stub_path(self.config(self.b)).read_text(), "# Friction\n\na's notes.\n")

    def test_bs_deferrals_are_journalled_once_and_the_holders_follow_ups_read_them(self) -> None:
        self.merged("APP-1", "lane-1")
        self.exchange(self.a, self.b)
        finding = {"story": "APP-1", "finding": "f-1", "title": "Later"}
        cleaned = []
        for _ in range(2):
            # b's cleanup journals the deferral before the checkout goes, once however many passes run.
            with self.on(self.b), mock.patch.object(rd, "deferred_findings", return_value=[finding]), \
                    mock.patch.object(rd, "lane_moved_off", return_value=True), \
                    mock.patch.object(rd, "unaccepted_merge", return_value=False), \
                    mock.patch.object(rd, "clean_story", lambda key: cleaned.append(
                        [e["kind"] for e in self.b.journal()].count("deferral.held")) or ("removed", True, [])):
                rd.cleanup_merged(self.config(self.b), {"state": self.b.state(), "journal": self.b.journal()})
        self.assertEqual(cleaned, [1, 1])
        # lead-cleanup by hand journals them first too, once.
        with self.on(self.b), mock.patch.object(rd, "deferred_findings", return_value=[
                    finding, {**finding, "finding": "f-2", "title": "Also later"}]), \
                mock.patch.object(rd, "unaccepted_merge", return_value=False), \
                mock.patch.object(rd, "clean_story", lambda key: cleaned.append(
                    [e["kind"] for e in self.b.journal()].count("deferral.held")) or ("nothing", [], [])), \
                contextlib.redirect_stdout(io.StringIO()):
            rd.lead_cleanup(types.SimpleNamespace(keys=["APP-1"]))
        self.assertEqual(cleaned, [1, 1, 2])
        rd_finding = [e for e in self.b.journal() if e["kind"] == "deferral.held"]
        self.assertEqual([e["data"]["finding"] for e in rd_finding], ["f-1", "f-2"])
        finding2 = {**finding, "finding": "f-2", "title": "Also later"}
        self.exchange(self.b, self.a)
        self.assertEqual(rd.held_deferrals(self.a.journal()), [finding, finding2])

        @contextlib.contextmanager
        def marked(c, followup=None):
            yield []
        # a's machine has no rounds of b's lane: its follow-ups come from the journal.
        with self.on(self.a, no_deferrals=False), mock.patch.object(rd, "deferred_findings", return_value=[]), \
                mock.patch.object(rd, "marked_decision", marked), mock.patch.object(rd, "journal_id", return_value=0), \
                mock.patch.object(rd, "patch_from"), mock.patch.object(rd, "render_views"), \
                mock.patch.object(rd.gaps, "gaps", return_value=[]), \
                mock.patch.object(rd, "tracker_conf", return_value={"mode": "manual"}):
            rd.followups_step(self.config(self.a, no_deferrals=False),
                              {"state": self.a.state(), "journal": self.a.journal()})
        self.assertEqual([e["data"]["followup"] for e in self.a.journal() if e["kind"] == "followup.filed"],
                         ["APP-1-f-1", "APP-1-f-2"])

    def test_a_shared_records_round_notes_are_read_from_the_lane_checkout(self) -> None:
        folder = self.config(self.a).lane_checkout("APP-1") / "work/review/APP-1"
        folder.mkdir(parents=True)
        (folder / "round-1.json").write_text(json.dumps({"entries": []}))
        out = io.StringIO()
        with self.on(self.a), mock.patch.object(rd, "evidence_dir", return_value=self.a.repo / "kept/APP-1"), \
                mock.patch.object(rd, "evidence_notes", return_value=[("lens.x", "A note.")]), \
                contextlib.redirect_stdout(out):
            rd.print_evidence_notes("APP-1", 1)
        self.assertIn("lens.x: A note.", out.getvalue())


class PublisherFixture(CoLeadFixture):
    """Both machines' publishers, and a fake tracker and hosted origin they share."""

    CONF = {"mode": "publisher", "problems": [], "transitions": {}}

    def setUp(self) -> None:
        super().setUp()
        self.tracker = FakeTracker()
        self.api = FakeAPI()
        self.hosted = views_common.validate_config(VIEWS)["hosted"]

    def publish(self, machine) -> None:
        """The tracker publisher's run on ``machine``, as the render wrapper starts it after a write there."""
        doc = json.dumps({"state": machine.state(), "journal": machine.journal()}).encode("utf-8")
        with mock.patch.object(tp, "settings", return_value=self.CONF), \
                mock.patch.object(tp, "Adapter", lambda conf, root: self.tracker), \
                mock.patch.object(sys, "stdin", types.SimpleNamespace(buffer=io.BytesIO(doc))):
            self.assertEqual(tp.main(["--state-dir", str(machine.directory), "--delivery", KEY,
                                      "--repo", str(machine.repo)]), 0)

    def decide(self, machine, text: str) -> dict:
        return state_tool.append_journal(machine.directory, kind="decision.recorded", subject="APP-1",
                                         data={"text": text, "why": "A fixture."})

    def stamp(self, machine, entry: dict) -> str:
        origin = next(found["origin"] for found in machine.journal() if found["id"] == entry["id"])
        init = tp.init_id(machine.journal())
        return tp.marker(KEY, init, f"{origin['seat']}.{origin['seq']}", "comment")

    def give_command(self, wait: float) -> str:
        """`collab give --scope delivery --to b` on a, through the command the skill pages name: its printed line."""
        args = types.SimpleNamespace(collab_action="give", scope="delivery", to=self.second, wait=wait, key=KEY)
        out = io.StringIO()
        with mock.patch.object(rd, "collab_config", return_value=(self.config(self.a), KEY, self.a.directory)), \
                mock.patch.object(rd, "cfg", side_effect=AssertionError("the global config was read")), \
                contextlib.redirect_stdout(out):
            rd.collab_scope(args)
        return out.getvalue()

    def hand_over(self, wait: float = 5.0) -> dict:
        said = self.give_command(wait)
        self.assertTrue(said.startswith("scope.transferred (entry "), said)
        self.a.push()
        self.b.take()
        return next(entry for entry in reversed(self.a.journal()) if entry["kind"] == "scope.transferred")



class TrackerLagAcrossSeatsTests(PublisherFixture):
    """Only the seat holding delivery posts tracker updates, so only it judges whether the tracker lags the record."""

    def lag(self, machine, closing: bool = False) -> list[str]:
        """The tracker's "Needs you" texts ``machine``'s pass reads in publisher mode."""
        doc = {"state": machine.state(), "journal": machine.journal()}
        return [item["text"] for item in tp.needs_you(doc, machine.directory, machine.repo / "flow-log", KEY, self.CONF,
                                                      closing=closing)]

    def test_a_seat_without_delivery_lists_no_lag_for_what_the_delivery_holder_posted(self) -> None:
        self.decide(self.a, "Take the left lane.")
        self.publish(self.a)
        self.exchange(self.a, self.b)
        self.assertEqual(self.lag(self.a), [])
        self.assertEqual(self.lag(self.b), [])
        # A closing pass names each start still waiting only where updates are posted.
        state_tool.append_journal(self.a.directory, kind="lane.assigned", lane="lane-2", subject="APP-2",
                                  data={"title": "Again"})
        self.exchange(self.a, self.b)
        self.assertEqual([text for text in self.lag(self.a, closing=True) if "start never recorded" in text],
                         [f"APP-2: start never recorded (journal entry {self.a.journal()[-1]['id']} waits for its "
                          "lane-start)"])
        self.assertEqual(self.lag(self.b, closing=True), [])

    def test_a_real_lag_still_shows_on_the_delivery_holder_and_nowhere_else(self) -> None:
        self.decide(self.a, "Take the left lane.")
        self.publish(self.a)
        unposted = self.decide(self.a, "Take the right lane.")
        self.exchange(self.a, self.b)
        self.assertEqual(self.lag(self.a), [f"The tracker publisher hasn't posted journal entries {unposted['id']}"])
        self.assertEqual(self.lag(self.b), [])
        # Once delivery is handed to b, a no longer judges the lag: b's publisher posts from here on, once b has taken
        # what a carried, and from then b judges it, from the ledger position a passed on.
        transfer = self.hand_over()
        self.assertEqual(self.lag(self.a), [])
        self.assertEqual(self.lag(self.b), [])
        rd.take_delivery(self.config(self.b))
        on_b = lambda entry: next(found["id"] for found in self.b.journal() if found["origin"] == entry["origin"])
        # Nothing a posted is owed again: only the unposted entry and the hand-over's own transfer.
        self.assertEqual(self.lag(self.b), [f"The tracker publisher hasn't posted journal entries {on_b(unposted)}, "
                                            f"{on_b(transfer)}"])


class HandoverTests(PublisherFixture):
    """Handing delivery over keeps the public link and posts nothing twice; handing it over, or a lane, while this
    machine still has something of it in flight is refused with scope.handover_busy, naming it."""

    def test_delivery_moves_to_b_keeping_the_public_link_and_each_update_is_posted_once_by_its_holder(self) -> None:
        x = self.decide(self.a, "X")
        self.exchange(self.a, self.b)
        # Before delivery moves: a posts X, and b, holding a lane only, posts nothing.
        self.publish(self.b)
        self.assertEqual(self.tracker.posted, [])
        self.publish(self.a)
        self.assertEqual(self.tracker.posted, [("APP-1", self.stamp(self.a, x))])
        published = hosted.Publisher(self.a.directory, self.hosted, KEY, self.api)
        published.step(lambda: json.loads(json.dumps(VALID)))
        link = published.identity["publicId"]
        # Z, journalled after a's last post, is a's not yet posted when delivery moves.
        z = self.decide(self.a, "Z")
        seq = lambda machine, entry: next(e["origin"]["seq"] for e in machine.journal() if e["id"] == entry["id"])
        # Before the move, b publishes no hosted view: its start is refused without a call.
        self.assertEqual(rd.start_hosted(self.config(self.b)), {"state": "held_elsewhere"})
        self.assertEqual(self.hosted_calls, [])
        self.hand_over()
        self.assertIn(("stop", str(self.a.directory)), self.hosted_calls)
        self.assertEqual(rd.start_hosted(self.config(self.a)), {"state": "held_elsewhere"})
        self.assertNotIn(("start", str(self.a.directory)), self.hosted_calls)
        carried = collab.read_partition(self.b.directory, collab.peer_ref(KEY, self.first))[0]["carried"]
        self.assertEqual(carried["hostedIdentity"]["publicId"], link)
        # The position a carried covers X and stops below Z, which it never posted.
        self.assertGreaterEqual(carried["trackerThrough"][self.first], seq(self.a, x))
        self.assertLess(carried["trackerThrough"][self.first], seq(self.a, z))
        # Moved, before b takes it: neither machine posts, and b starts no hosted view.
        self.publish(self.a)
        self.publish(self.b)
        self.assertEqual(len(self.tracker.posted), 1)
        self.assertEqual(rd.start_hosted(self.config(self.b)), {"state": "held_elsewhere"})
        # b takes it: a's identity is b's own, its own stale status and retry files go, its session is resumed, and X
        # is covered by the position a carried, posting nothing.
        for name in (hosted.STATUS, hosted.RETRY):
            (self.b.directory / name).write_text("{}\n")
        taken = rd.take_delivery(self.config(self.b))
        self.assertIn(f"took delivery from seat {self.first}", taken)
        self.assertIsNone(rd.take_delivery(self.config(self.b)))
        starts = [options for (operation, folder), options in zip(self.hosted_calls, self.hosted_options)
                  if (operation, folder) == ("start", str(self.b.directory))]
        self.assertEqual([options.get("resume") for options in starts], [True])
        self.assertEqual(json.loads((self.b.directory / hosted.IDENTITY).read_text())["publicId"], link)
        self.assertFalse((self.b.directory / hosted.STATUS).exists() or (self.b.directory / hosted.RETRY).exists())
        on_b = {e["data"]["text"]: e for e in self.b.journal() if e["kind"] == "decision.recorded"}
        reasons = lambda entry: [line.get("reason") for line in tp.read_ledger(self.b.directory)
                                 if line["journal"] == entry["id"]]
        self.assertEqual((reasons(on_b["X"]), reasons(on_b["Z"])), ([tp.TAKEN], []))
        # b's next update, written on a clock an hour behind a's, is posted once by b, with its origin's marker.
        behind = "2026-11-23T23:00:00.000000Z"
        with mock.patch.object(state_tool, "now", return_value=behind):
            y = self.decide(self.b, "Y")
        self.publish(self.b)
        self.publish(self.b)
        self.publish(self.a)
        # Z once, by b, under a's origin; Y once, under b's; X never again.
        self.assertEqual(self.tracker.posted, [("APP-1", self.stamp(self.a, x)), ("APP-1", self.stamp(self.a, z)),
                                               ("APP-1", self.stamp(self.b, y))])
        self.assertIn(f":{self.first}.{seq(self.a, z)}:comment", self.tracker.posted[1][1])
        self.assertIn(f":{self.second}.", self.tracker.posted[2][1])
        # The hosted session resumes on b with the same identity, so the link stays, and a is fenced off it.
        self.api.session_value["leaseUntil"] = 1
        moved = hosted.Publisher(self.b.directory, self.hosted, KEY, self.api)
        moved.step(lambda: json.loads(json.dumps(VALID)), resume=True)
        self.assertEqual((moved.identity["publicId"], moved.identity["epoch"]), (link, 2))
        with self.assertRaisesRegex(hosted.PublishError, "writer_fenced"):
            hosted.Publisher(self.a.directory, self.hosted, KEY, self.api).step(lambda: json.loads(json.dumps(VALID)))

    def test_a_handover_with_a_tracker_post_in_flight_or_a_hosted_publication_pending_is_busy_then_passes(self) -> None:
        before = self.a.surfaces(self.remote)
        held, release = threading.Event(), threading.Event()

        def posting() -> None:
            with tp.ledger_lock(self.a.directory, wait=True):
                held.set()
                release.wait(10)
        thread = threading.Thread(target=posting)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(release.set)
        held.wait(5)
        with self.assertRaisesRegex(rd.Stop, "^scope.handover_busy: .*a tracker post is in flight"):
            self.give_command(0.3)
        self.assertEqual(self.a.surfaces(self.remote), before)
        release.set()
        thread.join()
        identity = hosted.Publisher(self.a.directory, self.hosted, KEY, self.api).identity
        identity.update(epoch=1, pending={"epoch": 1, "sequence": 2, "digest": "d" * 64, "sourceFingerprint": "e" * 64})
        (self.a.directory / hosted.IDENTITY).write_text(json.dumps(identity))
        with self.assertRaisesRegex(rd.Stop, "^scope.handover_busy: .*hosted snapshot 2 is pending"):
            rd.give_delivery(self.config(self.a), KEY, self.a.directory, self.second, 0.3)
        self.assertEqual(self.a.surfaces(self.remote), before)
        self.assertNotIn("stop", [operation for operation, _ in self.hosted_calls])
        identity["pending"] = None
        (self.a.directory / hosted.IDENTITY).write_text(json.dumps(identity))
        # A publication the stop catches mid-way leaves it pending: the publisher is started again to finish it, and
        # the handover keeps waiting.
        caught = {**identity, "pending": {"epoch": 1, "sequence": 3, "digest": "d" * 64, "sourceFingerprint": "e" * 64}}

        archives = []

        def stopped_mid_publication(c, operation, folder, key, **options) -> dict:
            self.hosted_calls.append((operation, str(folder)))
            archives.append(options.get("archive", True))
            if operation == "stop":
                (self.a.directory / hosted.IDENTITY).write_text(json.dumps(caught))
            return {"state": "stopped"}
        with mock.patch.object(rd, "hosted_call", side_effect=stopped_mid_publication):
            with self.assertRaisesRegex(rd.Stop, "^scope.handover_busy: .*hosted snapshot 3 is pending"):
                rd.give_delivery(self.config(self.a), KEY, self.a.directory, self.second, 0.3)
        self.assertEqual([operation for operation, _ in self.hosted_calls][:2], ["stop", "start"])
        # The handover's config names no delivery to archive under: neither call takes an archive root.
        self.assertEqual(archives[:2], [False, False])
        self.assertEqual(self.a.surfaces(self.remote), before)
        (self.a.directory / hosted.IDENTITY).write_text(json.dumps(identity))
        # A publisher that isn't known to have stopped would publish beside the next seat's: nothing is handed over.
        for outcome, code in ((subprocess.TimeoutExpired("hosted.py", 5), "publisher_timeout"),
                              ({"state": "failed", "code": "owner_stop_timeout"}, "owner_stop_timeout")):
            called = []

            def unsure(c, operation, folder, key, **options):
                called.append(operation)
                if operation == "stop" and isinstance(outcome, Exception):
                    raise outcome
                return outcome if operation == "stop" else {"state": "pending"}
            with self.subTest(code=code), mock.patch.object(rd, "hosted_call", side_effect=unsure):
                with self.assertRaisesRegex(rd.Stop, f"^scope.handover_busy: .*did not stop .{code}"):
                    rd.give_delivery(self.config(self.a), KEY, self.a.directory, self.second, 0.3)
                self.assertEqual(self.a.surfaces(self.remote), before)
                # The stop may yet land, so this seat, which still publishes, starts a fresh one before it refuses.
                self.assertEqual(called[-1], "retry")
        self.assertEqual(self.hand_over(0.3)["data"], {"scope": "delivery", "from": self.first, "to": self.second})
        self.assertTrue(state_tool.holds(self.b.journal(), self.second, "delivery"))

    def test_a_lane_with_a_merged_storys_checkout_left_on_this_machine_is_busy_until_it_is_cleaned_up(self) -> None:
        entries = self.b.state()["planned"]
        self.b.patch({"planned": [{**entry, "stage": "settled"} if entry["subject"] == "APP-1" else entry
                                  for entry in entries]})
        checkout = self.b.repo / "lanes" / "APP-1"
        checkout.mkdir(parents=True)
        args = types.SimpleNamespace(collab_action="give", scope="lane:lane-1", to=self.first, wait=0.1, key=KEY)
        c = self.config(self.b)
        before = self.b.surfaces(self.remote)
        # collab_config's own config is the one it acts with: nothing reads the global one, whatever the checkout.
        with mock.patch.object(rd, "collab_config", return_value=(c, KEY, self.b.directory)), \
                mock.patch.object(rd, "cfg", side_effect=AssertionError("the global config was read")), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(rd.Stop, "^scope.handover_busy: lane:lane-1 still has the checkout of APP-1"):
                rd.collab_scope(args)
            self.assertEqual(self.b.surfaces(self.remote), before)
            shutil.rmtree(checkout)
            rd.collab_scope(args)
        self.assertTrue(state_tool.holds(self.b.journal(), self.first, "lane:lane-1"))


class StateToolDeliveryGiveTests(CoLeadFixture):
    """Delivery never moves unparked: the state tool's own `scope give --scope delivery` is refused, naming
    run-delivery's `collab give`, and leaves the record as it was; it still gives every other scope."""

    def cli(self, machine, *arguments: str) -> tuple[int, dict]:
        ran = subprocess.run([sys.executable, "-B", str(partitions.TOOL), "--dir", str(machine.directory), *arguments],
                             capture_output=True, text=True, env=dict(colead.os.environ))
        return ran.returncode, json.loads(ran.stdout)

    def test_the_state_tools_give_of_delivery_is_refused_and_writes_nothing(self) -> None:
        before = self.a.surfaces(self.remote)
        code, said = self.cli(self.a, "scope", "give", "--scope", "delivery", "--to", self.second)
        self.assertNotEqual(code, 0, said)
        self.assertEqual(said["code"], "scope.handover_unparked", said)
        self.assertIn("collab give --scope delivery", json.dumps(said))
        self.assertEqual(self.a.surfaces(self.remote), before)
        self.assertTrue(state_tool.holds(self.a.journal(), self.first, "delivery"))
        # Another scope still passes through the same command.
        code, said = self.cli(self.a, "scope", "give", "--scope", "lane:lane-2", "--to", self.second)
        self.assertEqual((code, said["entry"]["kind"]), (0, "scope.transferred"), said)


class HandoffMarkerTests(PublisherFixture):
    """A lane's hand-off update posted on b's machine is found under its origin by a's publisher, never posted twice."""

    def test_b_posting_its_hand_off_and_a_publishing_after_leaves_one_comment_under_the_seat_and_seq_marker(self) -> None:
        def handed(*args: str) -> None:
            value = lambda flag: args[args.index(flag) + 1]
            state_tool.handoff(self.b.directory, lane=value("--lane"), subject=value("--subject"), head=value("--head"),
                               change_request=value("--change-request"))
        c = self.config(self.b)
        with mock.patch.object(rd, "tracker_conf", return_value=self.CONF), \
                mock.patch.object(rd, "state_tool", handed), \
                mock.patch.object(rd, "load_state", lambda: {"state": self.b.state(), "journal": self.b.journal()}), \
                mock.patch.object(tp, "Adapter", lambda conf, root: self.tracker):
            said = rd.handoff_and_post(c, "APP-1", "lane-1", HEAD, "cr-1", 1, "handed off")
        self.assertEqual(said, "Tracker post: posted the hand-off update on APP-1.")
        entry = next(found for found in self.b.journal() if found["kind"] == "candidate.handed")
        stamp = tp.marker(KEY, tp.init_id(self.b.journal()), f"{self.second}.{entry['origin']['seq']}", "comment")
        self.assertEqual(self.tracker.posted, [("APP-1", stamp)])
        self.exchange(self.b, self.a)
        self.publish(self.a)
        self.assertEqual([posted for posted in self.tracker.posted if posted == ("APP-1", stamp)], [("APP-1", stamp)])
        # Nothing is posted under the id either seat's journal gives the entry.
        ids = {found["id"] for machine in (self.a, self.b) for found in machine.journal()
               if found["kind"] == "candidate.handed"}
        self.assertEqual([marker for _, marker in self.tracker.posted if marker.split(":")[3] in map(str, ids)], [])


class SharedMarkerTests(unittest.TestCase):
    def test_a_shared_records_init_id_is_its_record_started_whatever_each_seat_ingested_first(self) -> None:
        opener = {"seat": "s-aaaaaaaaaaaa", "seq": 1}
        started = {"id": 1, "kind": "record.started", "at": "2026-11-24T00:00:00.000000Z", "origin": opener}
        earlier = {"id": 1, "kind": "seat.requested", "at": "2026-11-23T00:00:00.000000Z",
                   "origin": {"seat": "s-bbbbbbbbbbbb", "seq": 1}}
        self.assertEqual(tp.init_id([started]), tp.init_id([earlier, {**started, "id": 2}]))
        self.assertEqual(tp.init_id([started]), "20261124T000000000000Z")
        # An unshared record's is still its first entry's, as before.
        self.assertEqual(tp.init_id([{k: v for k, v in earlier.items() if k != "origin"}]), "20261123T000000000000Z")
        self.assertEqual(tp.entry_ref({"id": 7, "origin": {"seat": "s-aaaaaaaaaaaa", "seq": 3}}), "s-aaaaaaaaaaaa.3")
        self.assertEqual(tp.entry_ref({"id": 7}), 7)


class SyncTimingTests(partitions.SharedFixture):
    """With each seat's sync loop running, a write on one machine reaches the other's record within two polls and one
    push, with no sync command run; a write stamped an hour ahead of the peer's clock arrives the same way."""

    run_quietly = True  # it waits on two real sync loops, each a git process every poll
    POLL = 2.0

    def serve(self, machine) -> subprocess.Popen:
        stop = machine.repo / "serve.stop"
        process = subprocess.Popen([sys.executable, "-B", str(collab.__file__), "serve", "--dir", str(machine.directory),
                                    "--remote", REMOTE, "--poll", str(self.POLL), "--stop", str(stop)],
                                   cwd=machine.repo, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        def stopped() -> None:
            stop.write_text("stop\n")
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        self.addCleanup(stopped)
        return process

    def arrival(self, write, reader) -> float:
        """Seconds from ``write`` on one machine until ``reader``'s record holds its entry."""
        started = time.monotonic()
        entry = write()
        origin = next(found["origin"] for found in json.loads(
            "[" + ",".join((self.a.directory / "journal.jsonl").read_text().splitlines()) + "]") if found["id"] == entry["id"])
        while time.monotonic() - started < 6 * self.POLL + 30:
            if any(found.get("origin", {}).get("seat") == origin["seat"] and found["origin"]["seq"] == origin["seq"]
                   for found in reader.journal()):
                return time.monotonic() - started
            time.sleep(0.05)
        self.fail("the write never reached the peer")

    def first_passes(self, written: list[dict]) -> None:
        """Until each loop has run its first pass: `written` holds the origin of the entry a and b each wrote and
        pushed before the loops started, and each record holds the other's, which only its own loop's fetch and
        ingest put there."""
        deadline = time.monotonic() + 6 * self.POLL + 30
        while not all(origin in [found.get("origin") for found in reader.journal()]
                      for origin, reader in zip(written, (self.b, self.a))):
            if time.monotonic() >= deadline:
                self.fail("a sync loop never ran its first pass")
            time.sleep(0.05)

    def test_a_write_reaches_the_running_peer_within_two_polls_and_one_push_whatever_its_clock(self) -> None:
        self.open()
        self.join(self.b)
        # One push of a write and one fetch and ingest of it, measured: what the bound allows beyond the two polls.
        self.a.decide("Before the loops run.")
        started = time.monotonic()
        self.a.push()
        push = time.monotonic() - started
        started = time.monotonic()
        self.b.take()
        take = time.monotonic() - started
        # Each machine writes and pushes one more entry, for the other's loop to show its first pass by.
        for machine in (self.a, self.b):
            machine.decide("For the loops' first pass.")
            machine.push()
        written = [machine.journal()[-1]["origin"] for machine in (self.a, self.b)]
        self.serve(self.a)
        self.serve(self.b)
        self.first_passes(written)
        bound = 2 * self.POLL + push + take
        self.assertLess(self.arrival(lambda: self.a.decide("Now."), self.b), bound)
        with mock.patch.object(state_tool, "now", return_value="2026-11-25T01:00:00.000000Z"):
            self.assertLess(self.arrival(lambda: self.a.decide("An hour ahead."), self.b), bound)


class ServeSettlesUnderTheLockTests(colead.mq.MergeQueueTestCase):
    """What serve writes after a turn, such as the stop of a refused candidate, is written under the turn's queue lock:
    a handover tried then waits for it, and the write lands."""

    def setUp(self) -> None:
        """a serves the queue of the merge-queue tests' adopter; b, a clone of its remote, holds lane-1."""
        super().setUp()
        cleared = mock.patch.dict(colead.os.environ, partitions.own_git_environment(), clear=True)
        cleared.start()
        self.addCleanup(cleared.stop)
        self.adopter = colead.QueueAcrossSeatsTests.adopter_for_seats(self)
        self.a = partitions.Machine(self.adopter.operator)
        self.b = partitions.Machine(partitions.clone(self.adopter.remote, self.directory / "b", name="B"))
        collab.open_record(self.a.directory, key=KEY, headline="Shared",
                           base={"ref": "main", "head": partitions.git(self.a.repo, "rev-parse", "HEAD")})
        self.a.push()
        self.b.take()
        collab.request_seat(self.b.directory)
        self.b.push()
        self.a.take()
        collab.admit_seat(self.a.directory, self.b.seat())
        self.second = self.b.seat()
        self.a.patch({"lanes": [lane_row("lane-1")], "planned": [planned("feature", "lane-1")],
                      "meta": {"handoffsNeedAcceptance": True}})
        collab.give_scope(self.a.directory, "lane:lane-1", self.second)
        self.a.push()
        self.b.take()

    def item(self, machine, subject: str = "feature") -> dict:
        return next(entry for entry in machine.state()["queue"] if entry["subject"] == subject)

    def test_a_handover_tried_while_serve_stops_a_refused_candidate_waits_and_the_stop_lands(self) -> None:
        queue = colead.mq.queue
        head = self.adopter.lane_commit("feature", {"src/app.txt": "app two\n"})
        state_tool.handoff(self.b.directory, lane="lane-1", subject="feature", head=head, change_request="cr-1")
        state_tool.accept_handoff(self.b.directory, "feature")
        self.b.push()
        self.a.take()
        tried, refused_stop = [], queue._refused_stop

        def stopping(directory, subject, head, reason):
            build = refused_stop(directory, subject, head, reason)

            def handed_over_first(current: dict):
                try:
                    collab.give_scope(self.a.directory, "queue", self.second, wait=0.05, poll=0.01)
                except state_tool.StateError as error:
                    tried.append(error.code)
                return build(current)
            return handed_over_first

        # The turn refuses the candidate, as one whose branch is gone is refused.
        with mock.patch.object(queue, "_refused_stop", stopping), mock.patch.object(
                queue.Runner, "resolve", side_effect=queue.Stop("candidate_unknown", "feature's branch is gone")):
            results = queue.serve(self.adopter.operator, self.a.directory, remote="origin", base="main",
                                  until_idle=True, poll=0)
        self.assertEqual([result.outcome for result in results], ["refused"], [result.stop for result in results])
        self.assertEqual(tried, ["scope.handover_busy"])
        self.assertEqual(self.item(self.a)["stage"], "stopped")
        # Once the turn is over, the queue is idle and passes on.
        self.assertEqual(collab.give_scope(self.a.directory, "queue", self.second, wait=1)["kind"], "scope.transferred")


    def test_a_turn_refused_before_its_settle_records_and_stops_the_candidate_by_the_fallback_outside_the_lock(self) -> None:
        queue = colead.mq.queue
        head = self.adopter.lane_commit("feature", {"src/app.txt": "app two\n"})
        state_tool.handoff(self.b.directory, lane="lane-1", subject="feature", head=head, change_request="cr-1")
        state_tool.accept_handoff(self.b.directory, "feature")
        self.b.push()
        self.a.take()
        helds, setup_stop = [], queue._setup_stop

        def recorded(*args, **kwargs):
            helds.append(kwargs.get("held", False))
            return setup_stop(*args, **kwargs)
        # The turn stops under the lock before its results, so its own settle never runs.
        with mock.patch.object(queue, "_setup_stop", recorded), mock.patch.object(
                queue.Runner, "recover_interrupted", side_effect=queue.Stop("candidate_unknown", "feature's branch is gone")):
            results = queue.serve(self.adopter.operator, self.a.directory, remote="origin", base="main",
                                  until_idle=True, poll=0)
        self.assertEqual([result.outcome for result in results], ["refused"], [result.stop for result in results])
        # Before the turn, then the fallback's own check, which takes the lock the turn let go; serve's next pass
        # checks again before it finds nothing queued. None of them held the lock.
        self.assertEqual(helds[:2], [False, False])
        self.assertNotIn(True, helds)
        self.assertEqual(self.item(self.a)["stage"], "stopped")


class TakingDeliveryTests(PublisherFixture):
    """The seat given delivery takes what was carried once, retries a partition it can't read yet, and starts its
    hosted publisher either way; a publisher run that began before the handover posts nothing after it."""

    def test_delivery_passed_with_no_hosted_identity_still_starts_the_takers_publisher(self) -> None:
        self.hand_over()
        rd.take_delivery(self.config(self.b))
        self.assertIn(("start", str(self.b.directory)), self.hosted_calls)
        self.assertFalse((self.b.directory / hosted.IDENTITY).exists())

    def test_a_givers_partition_that_cant_be_read_is_taken_on_a_later_pass(self) -> None:
        x = self.decide(self.a, "X")
        self.exchange(self.a, self.b)
        self.publish(self.a)
        self.hand_over()
        tool = rd._validator(ROOT)  # the state tool run-delivery reads with, which loads collab afresh each time
        loaded = tool._collab
        for error in (ValueError("not a partition"), OSError("unreadable"), subprocess.SubprocessError("git failed")):

            def unreadable():
                module = loaded()

                def failing(repo, ref):
                    raise error
                module.read_partition = failing
                return module
            with self.subTest(error=type(error).__name__), mock.patch.object(tool, "_collab", unreadable):
                self.assertIsNone(rd.take_delivery(self.config(self.b)))
            self.assertFalse(collab.delivery_taken(self.b.directory))
        self.assertEqual(tp.read_ledger(self.b.directory), [])
        self.assertIn("tracker update(s) it had posted", rd.take_delivery(self.config(self.b)))
        self.assertTrue(collab.delivery_taken(self.b.directory))
        self.assertEqual(self.tracker.posted, [("APP-1", self.stamp(self.a, x))])

    def test_a_publisher_run_that_passed_before_the_handover_takes_the_lock_after_it_and_posts_nothing(self) -> None:
        x = self.decide(self.a, "X")
        handed, real = [], tp.ledger_lock

        @contextlib.contextmanager
        def handed_over_first(state_dir, wait):
            # The publisher's run on a reaches the ledger's lock just after a handover took and released it.
            if not handed and Path(state_dir) == self.a.directory and not wait:
                handed.append(True)
                with mock.patch.object(tp, "ledger_lock", real):
                    rd.give_delivery(self.config(self.a), KEY, self.a.directory, self.second, 1.0)
            with real(state_dir, wait) as taken:
                yield taken

        with mock.patch.object(tp, "ledger_lock", handed_over_first):
            self.publish(self.a)
        self.assertEqual(handed, [True])
        self.assertEqual(self.tracker.posted, [])
        self.a.push()
        self.b.take()
        rd.take_delivery(self.config(self.b))
        self.publish(self.b)
        self.assertEqual(self.tracker.posted, [("APP-1", self.stamp(self.b, next(
            e for e in self.b.journal() if e["kind"] == "decision.recorded")))])
        self.assertIn(f":{self.first}.", self.tracker.posted[0][1])


class TargetSettleAcrossSeatsTests(PublisherFixture, AcrossSeatsFixture):
    """Delivery passed between seats carries the integration target's settle: the window, and each target peer's last
    settled merge by its head, which the taker finds in its own reading of the peer's journal. Neither the target nor
    the peer step journals again what the giver journalled, and only the delivery holder sets the window."""

    FIRST, SECOND, OTHER = "1" * 40, "2" * 40, "9" * 40

    def setUp(self) -> None:
        super().setUp()
        for name, value in (("integration_target", lambda c: "main"), ("settle_clock", lambda: self.clock)):
            patcher = mock.patch.object(rd, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.clock = time.time() + 1000
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.peers = Path(folder.name)

    def peer(self, machine, key: str, *heads: str, before: int = 0) -> Path:
        """``machine``'s own record of the delivery ``key`` merging into the target, registered there: ``before``
        entries of its own, then a merge of each head, so the same merge has another journal id on another machine."""
        state = self.peers / f"{machine.repo.name}-{key}"
        if not state.exists():
            state_tool.init(state, key)
            registry = rd.registry_path(machine.repo, key)
            registry.parent.mkdir(parents=True, exist_ok=True)
            registry.write_text(json.dumps({"key": key, "base": "main", "state": str(state)}))
        for _ in range(before):
            state_tool.append_journal(state, kind="decision.recorded", data={"text": "Earlier.", "why": "A fixture."})
        for number, head in enumerate(heads):
            state_tool.append_journal(state, kind="candidate.merged", subject=f"{key}-{number + 2}", data={"head": head})
        return state

    def merge_id(self, state: Path, head: str) -> int:
        return next(entry["id"] for entry in state_tool.read_journal(state)
                    if entry["kind"] == "candidate.merged" and entry["data"]["head"] == head)

    def target(self, machine) -> str:
        with self.on(machine):
            return rd.Supervisor(self.config(machine), True).target_settles({})

    def settled(self, machine) -> list[dict]:
        return [entry for entry in machine.journal() if entry["kind"] == "target.settled"]

    def targets(self, machine) -> list[dict]:
        return tp.read_lines(tp.flow_file(machine.repo / "flow-log", KEY, "targets"))

    def test_a_settle_and_its_window_cross_a_delivery_move_and_a_later_merge_settles_once_a_window_after_it(self) -> None:
        theirs_a, theirs_b = self.peer(self.a, "P", self.FIRST), self.peer(self.b, "P", self.FIRST, before=2)
        self.assertNotEqual(self.merge_id(theirs_a, self.FIRST), self.merge_id(theirs_b, self.FIRST))
        rd.write_target_quiet(self.a.directory, 120)
        self.assertIn("main settled after P merged", self.target(self.a))
        self.hand_over()
        partition = json.loads(subprocess.run(
            ["git", "cat-file", "blob", f"refs/agent-skills/{KEY}/{self.first}:partition.json"], cwd=self.remote,
            capture_output=True, text=True, check=True).stdout)
        self.assertEqual(partition["carried"]["targetSettle"], {"seconds": 120, "peers": {"P": self.FIRST}})
        self.assertEqual(state_tool.validate(partition, state_tool.load_schema(collab.PARTITION)), [])
        self.assertIn("took delivery", rd.take_delivery(self.config(self.b)))
        self.assertEqual(rd.target_quiet_seconds(self.b.directory), 120)
        # b marks its own journal id for the merge a settled, and its quiet window begins at the take.
        self.assertIn({"settled": {"P": self.merge_id(theirs_b, self.FIRST)}},
                      [{"settled": row["settled"]} for row in self.targets(self.b) if "settled" in row])
        self.assertIn(self.clock, [row.get("busyAt") for row in self.targets(self.b)])
        self.assertEqual(self.target(self.b), "nothing merged into main since its last settle")
        self.assertEqual(len(self.settled(self.b)), 1)
        # A later merge settles once, a full window after the take and not a second before.
        taken = self.clock
        for theirs in (theirs_a, theirs_b):
            state_tool.append_journal(theirs, kind="candidate.merged", subject="P-3", data={"head": self.SECOND})
        self.clock = taken + 119
        self.assertIn("settles in", self.target(self.b))
        self.clock += 1
        self.assertIn("main settled after P merged", self.target(self.b))
        self.assertIn("nothing merged into main", self.target(self.b))
        self.assertEqual([entry["data"]["stories"] for entry in self.settled(self.b)], [["P-2"], ["P-3"]])

    def test_a_head_the_taker_reads_twice_marks_its_later_entry(self) -> None:
        self.peer(self.a, "P", self.FIRST)
        theirs_b = self.peer(self.b, "P", self.FIRST, self.FIRST)
        self.assertIn("main settled after P merged", self.target(self.a))
        self.hand_over()
        rd.take_delivery(self.config(self.b))
        latest = max(e["id"] for e in state_tool.read_journal(theirs_b) if e["kind"] == "candidate.merged")
        self.assertEqual([row["settled"] for row in self.targets(self.b) if "settled" in row], [{"P": latest}])
        self.clock += 10 ** 6
        self.assertEqual(self.target(self.b), "nothing merged into main since its last settle")

    def test_a_giver_pass_that_reaches_the_settle_after_the_handover_settles_nothing(self) -> None:
        self.peer(self.a, "P", self.FIRST)
        self.peer(self.b, "P", self.FIRST)
        self.hand_over()  # a's pass began before it, and reaches its target step now
        self.assertEqual(self.target(self.a), "delivery passed on during this pass, so main isn't settled here")
        self.assertEqual(self.settled(self.a), [])
        self.assertEqual([row for row in self.targets(self.a) if "settled" in row], [])
        # The taker settles it, once.
        rd.take_delivery(self.config(self.b))
        self.clock += 600
        self.assertIn("main settled after P merged", self.target(self.b))
        self.assertEqual(len(self.settled(self.b)), 1)

    def test_a_settle_waits_for_the_lock_and_a_handover_holds_it_through_the_transfer(self) -> None:
        self.peer(self.a, "P", self.FIRST)
        self.peer(self.b, "P", self.FIRST)
        # A settle that reaches the lock while another holds it journals nothing until it is free.
        said: list[str] = []
        with rd.target_settle_lock(self.a.directory):
            step = threading.Thread(target=lambda: said.append(self.target(self.a)))
            step.start()
            step.join(0.5)
            self.assertTrue(step.is_alive())
            self.assertEqual(self.settled(self.a), [])
        step.join(30)
        self.assertIn("main settled after P merged", said[0])
        # The handover takes the lock before it reads the carry, and keeps it until the transfer is journalled.
        transferred: list[bool] = []
        carried = rd.target_settle_carried

        def waiter() -> None:
            with rd.target_settle_lock(self.a.directory):
                transferred.append(any(e["kind"] == "scope.transferred" for e in self.a.journal()))

        def carry(c, folder):
            locked = threading.Thread(target=waiter)
            locked.start()
            locked.join(0.5)
            self.assertTrue(locked.is_alive())
            self.waiting = locked
            return carried(c, folder)

        with mock.patch.object(rd, "target_settle_carried", carry):
            self.hand_over()
        self.waiting.join(30)
        self.assertEqual(transferred, [True])

    def test_a_carried_merge_the_taker_cant_find_is_left_unsettled_and_a_peer_it_has_no_record_of_is_named(self) -> None:
        self.peer(self.a, "P", self.FIRST)
        self.peer(self.a, "Q", self.FIRST)
        self.peer(self.b, "P", self.OTHER)
        self.clock = time.time() + 600
        self.assertIn("settled after P, Q merged", self.target(self.a))
        self.hand_over()
        said = rd.take_delivery(self.config(self.b))
        self.assertIn("target peer Q has no record on this machine", said)
        self.assertEqual([row for row in self.targets(self.b) if "settled" in row], [])
        # Its own merge, never the one a settled, is unsettled on b.
        self.clock += 600
        self.assertIn("main settled after P merged", self.target(self.b))
        self.assertEqual(self.settled(self.b)[-1]["data"]["stories"], ["P-2"])

    def test_the_peer_step_journals_no_merge_the_giver_journalled_and_a_later_one_once(self) -> None:
        self.peer(self.a, "Q", self.FIRST)
        self.peer(self.b, "Q", self.FIRST, before=3)

        def step(machine) -> str:
            with self.on(machine), mock.patch.object(rd, "integration_target", lambda c: None), \
                    mock.patch.object(rd, "tracked_at_base", lambda c: set()), \
                    mock.patch.object(rd, "story_named_files", lambda c, key, tracked: ["src/a.txt"]), \
                    mock.patch.object(rd.Supervisor, "peer_merge_files", lambda self, peer, merged: (merged["data"]["head"], {"src/a.txt"})):
                return rd.Supervisor(self.config(machine), True).peer_merges({})

        merged = lambda machine: [(e["subject"], e["data"]["peer"], e["data"]["head"]) for e in machine.journal()
                                  if e["kind"] == "peer.merged"]
        # One merge changing a file both open stories name: one entry a story.
        self.assertIn("which APP-2 names", step(self.a))
        self.assertEqual(merged(self.a), [("APP-1", "Q", self.FIRST), ("APP-2", "Q", self.FIRST)])
        self.hand_over()
        rd.take_delivery(self.config(self.b))
        self.assertEqual(step(self.b), "nothing new")
        self.assertEqual(merged(self.b), [("APP-1", "Q", self.FIRST), ("APP-2", "Q", self.FIRST)])
        for machine in (self.a, self.b):
            state_tool.append_journal(self.peers / f"{machine.repo.name}-Q", kind="candidate.merged", subject="Q-3",
                                      data={"head": self.SECOND})
        self.assertIn("which APP-1 names", step(self.b))
        self.assertEqual(step(self.b), "nothing new")
        self.assertEqual(merged(self.b), [("APP-1", "Q", self.FIRST), ("APP-2", "Q", self.FIRST),
                                          ("APP-1", "Q", self.SECOND), ("APP-2", "Q", self.SECOND)])

    def test_only_the_delivery_holder_sets_the_settle_window(self) -> None:
        rd.write_target_quiet(self.a.directory, 300)
        started: list[list[str]] = []
        popen = subprocess.Popen

        def wait(machine, seconds: str) -> None:
            # The wait process is recorded, not started; git still runs.
            start = lambda argv, **options: started.append(argv) if "wait" in argv else popen(argv, **options)
            with self.on(machine), mock.patch.object(rd, "wait_output", lambda c: machine.repo / "out/wait.json"), \
                    mock.patch.object(rd.subprocess, "Popen", start), \
                    mock.patch.object(rd, "hold_lease", lambda *a, **k: 0), self.assertRaises(SystemExit):
                rd.lead_wait(types.SimpleNamespace(wait_args=["--after", "1", "--target-quiet", seconds]))

        every = lambda folder: {path.name: path.read_bytes() for path in sorted(folder.iterdir()) if path.is_file()}
        rd.write_target_quiet(self.b.directory, 300)
        before = every(self.b.directory)
        # A session the host names, so recording it would write sessions.json.
        with mock.patch.dict(rd.os.environ, {rd.SESSION_VARIABLE: "session-b"}):
            with self.assertRaisesRegex(rd.Stop, "scope.not_held: only the holder of delivery"):
                wait(self.b, "5")
            self.assertEqual(every(self.b.directory), before)
            self.assertNotIn(rd.SESSIONS_FILE, before)
            self.assertEqual(rd.target_quiet_seconds(self.b.directory), 300)
            self.assertEqual(started, [])
            wait(self.a, "5")
        self.assertEqual(rd.target_quiet_seconds(self.a.directory), 5)
        self.assertEqual(len(started), 1)

    def test_a_seat_without_delivery_is_refused_the_settle_window_before_it_stops_another_sessions_listener(self) -> None:
        signals, started, held = [], [], []
        popen = subprocess.Popen

        def listening(machine) -> None:
            """A live lease on `machine`'s record from session-a's listener, whose pid still started when it says."""
            now = rd.utc_stamp(time.time())
            (machine.directory / rd.LEAD_WAIT_LEASE).write_text(json.dumps(
                {"pid": rd.os.getppid(), "startedAt": now, "updatedAt": now, "after": 0, "checkout": "/other",
                 "follow": False, "pidStarted": "then", "session": "session-a"}))

        def wait(machine) -> str:
            """lead-wait --target-quiet 5 from session-b on `machine`: what it printed. The waits it starts and the
            leases it holds are recorded, not made; git still runs."""
            out = io.StringIO()
            start = lambda argv, **options: started.append(argv) if "wait" in argv else popen(argv, **options)
            with self.on(machine), mock.patch.dict(rd.os.environ, {rd.SESSION_VARIABLE: "session-b"}), \
                    mock.patch.object(rd, "wait_output", lambda c: machine.repo / "out/wait.json"), \
                    mock.patch.object(rd, "process_started", lambda pid: "then" if pid == rd.os.getppid() else None), \
                    mock.patch.object(rd.os, "kill", lambda pid, sig: signals.append((pid, sig)) if sig else None), \
                    mock.patch.object(rd.subprocess, "Popen", start), \
                    mock.patch.object(rd, "hold_lease", lambda *a, **k: held.append(k) or 0), \
                    contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
                rd.lead_wait(types.SimpleNamespace(wait_args=["--after", "1", "--target-quiet", seconds]))
            return out.getvalue()

        seconds = "5"
        every = lambda folder: {path.name: path.read_bytes() for path in sorted(folder.iterdir()) if path.is_file()}
        # Seat b doesn't hold delivery: refused before the other session's listener is stopped or anything written.
        rd.write_target_quiet(self.b.directory, 300)
        listening(self.b)
        before = every(self.b.directory)
        with self.assertRaisesRegex(rd.Stop, "scope.not_held: only the holder of delivery"):
            wait(self.b)
        self.assertEqual(signals, [], "a seat without delivery stopped another session's listener")
        self.assertEqual((started, held), ([], []))
        self.assertEqual(every(self.b.directory), before)
        self.assertNotIn(rd.SESSIONS_FILE, before)
        self.assertEqual(rd.target_quiet_seconds(self.b.directory), 300)
        # Seat a holds it: the other listener is stopped by its pid, the lease taken and the window written.
        listening(self.a)
        out = wait(self.a)
        self.assertEqual(signals, [(rd.os.getppid(), rd.signal.SIGTERM)])
        self.assertIn(f"Replaced lead-wait pid {rd.os.getppid()}, which listened for session session-a", out)
        self.assertEqual((len(started), len(held)), (1, 1))
        self.assertEqual(rd.target_quiet_seconds(self.a.directory), 5)
