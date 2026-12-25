"""Replay merged stories through today's caller rule and each step of the new one, and say what each step loses.

    .venv/bin/python -B docs/plans/delivery-cost/replay/replay.py [--story KEY ...] [--write]

Reads `stories.json`, `faults.json`, `failures.json` (the recorded failures) and `results.json` (what `plant.py` found),
and prints each step's proposals, its losses with their references, and which kind of reference each fault proves.
`--write` keeps the whole answer in `replay.json`, and `replay.md` for reading. It exits 1 when a step proposes a check
today's rule doesn't, when the adopted step (`ADOPTED`) loses a reader that `ACCEPTED` doesn't name, or when it misses a
reader of a `PARSERS` edit. Outside a checkout that knows its delivery, set RUN_DELIVERY_DELIVERY to one the
record shelf holds, such as V26-4422.

The steps, each over the one before: "a" counts a name or a command only in code; "b" counts a command only where it
reaches the tool's entry point; "c" no longer counts a direct caller. "a strict" and "b strict" leave out programs held
in strings and tests that read the source's text, which decision 1 doesn't list: they show what the corrections keep.
"""

from __future__ import annotations

import argparse
import ast
import collections
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import tokenize
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import today  # noqa: E402

ROOT = today.ROOT
STEPS = {"a strict": {"reach", "program", "source"}, "a": {"reach"}, "b strict": {"program", "source"}, "b": set(),
         "c": {"callers"}}
ADOPTED = "b"
ACCEPTED = {("V26-4384", "tests.test_run_delivery"), ("V26-4245", "tests.test_run_delivery_tool_commits")}
# Edits to a sub-command's parser that a review found a draft blind to, over this story's first commit: each breaks the
# module that runs the command, and the adopted step has to propose it.
PARSERS = [
    {"base": "6a69d10263", "path": "skills/orchestrate-work/scripts/delivery_state.py", "old": 'add_argument("--expected",',
     "new": 'add_argument("--expected-writer",', "module": "tests.test_orchestration_state", "command": "writer-upgrade",
     "red": "3 of WriterGenerationTests"},
    {"base": "6a69d10263", "path": "agent_skills/cli.py", "old": '    _release_arguments(validate)\n',
     "new": '    _release_arguments(validate)\n    validate.add_argument("--why", required=True)\n',
     "module": "tests.test_release_archive", "command": "validate", "red": "test_archive_validates_outside_checkout"}]
KNOWN = {"V26-4096": "This machine's git 2.39.5: the fixtures relied on git 2.48 setting origin/HEAD on a fetch. Pull "
                     "request 884 has fixed them on main since.",
         "V26-4008": "It failed once on a busy machine and passed three times of three alone. No fault ran it.",
         "V26-3527": "It fails at the merged commit itself, alone too: its list of release files lacks three the story added."}
KINDS = ("import", "name", "patch", "command", "program", "source")


def load(name: str):
    path = HERE / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def new_rule():
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("run_delivery_new", ROOT / "skills/run-delivery/scripts/run_delivery.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def git(*argv: str) -> str:
    return subprocess.run(["git", *argv], cwd=ROOT, check=True, capture_output=True, text=True).stdout


def parser_edits(tool) -> list[dict]:
    """Each edit of PARSERS, with whether today's rule and the adopted step propose the module it breaks. The edit is a
    commit of its own that no branch holds, so no checkout is touched."""
    found = []
    with tempfile.TemporaryDirectory() as folder:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(folder) / "index")}
        run = lambda *argv, text=None: subprocess.run(["git", *argv], cwd=ROOT, check=True, capture_output=True, text=True,
                                                      env=env, input=text).stdout.strip()
        for edit in PARSERS:
            text = git("show", f"{edit['base']}:{edit['path']}")
            if text.count(edit["old"]) != 1:
                raise SystemExit(f"{edit['old']!r} isn't in {edit['path']} once")
            run("read-tree", edit["base"])
            blob = run("hash-object", "-w", "--stdin", text=text.replace(edit["old"], edit["new"]))
            run("update-index", "--cacheinfo", f"100644,{blob},{edit['path']}")
            head = run("commit-tree", run("write-tree"), "-p", edit["base"], "-m", f"plant {edit['command']}")
            before, _ = today.proposal(ROOT, head)
            after, _ = tool.caller_modules(None, edit["base"], head, ROOT, off=frozenset(STEPS[ADOPTED]))
            found.append({**{key: edit[key] for key in ("path", "command", "module", "red")},
                          "today": edit["module"] in before, "why": after[edit["module"]].why() if edit["module"] in after
                          else None})
    return found


class Story:
    """One replayed story: its diff, its binding as its base held it, and the checks a set of callers brings."""

    def __init__(self, tool, commit: str) -> None:
        self.tool, self.commit, self.base = tool, commit, f"{commit}^"
        self.changed = sorted(filter(None, git("diff", "--name-only", "--no-renames", "-z", self.base, commit).split("\0")))
        self.binding = json.loads(git("show", f"{self.base}:.agents/orchestration.json"))
        self.config = types.SimpleNamespace(binding=self.binding)
        self.added = tool.catalogue_additions(self.config, commit, cwd=ROOT)
        self.test_modules = {f"tests.{Path(path).stem}" for path in self.changed
                             if re.fullmatch(r"tests/test_\w+\.py", path)}
        self.over: list = []
        self.forms: dict[str, dict] = {}
        self.named: dict[str, set[str]] = {}  # each changed source: the names and the quoted commands it changes
        for path in self.changed:
            if path.endswith(".py") and not {"tests", "test"} & set(Path(path).parts[:-1]):
                before, after = (subprocess.run(["git", "show", f"{at}:{path}"], cwd=ROOT, capture_output=True,
                                                text=True).stdout for at in (self.base, commit))
                names, commands = today.tool().changed_names(before, after)
                self.named[path] = {name for name in names if name != "main" and not name.startswith("__")} | {
                    f'"{command}"' for command in commands}
        self.without = set(self.checks([]))  # what a changed module, a declared reader or a guard brings

    def checks(self, callers) -> list[str]:
        proposed = self.tool.proposed_checks(self.config, self.changed, list(self.added), self.added, callers=list(callers))
        resolved, _, problem = self.tool.selection_resolution(self.binding, proposed, self.changed, self.added)
        if problem:
            raise SystemExit(f"{self.commit}: {problem}")
        return [check["id"] if isinstance(check, dict) else check
                for check in (proposed if resolved is None else resolved)]  # None: the binding held no catalogue yet


def form_of(node, name: str, parent: dict, docs: set) -> str | None:
    """The form a node's mention of a changed name or command takes; None when the node isn't one."""
    if isinstance(node, ast.Constant):
        if node in docs:
            return "docstring"
        if node.value.strip("\"'") != name.strip('"'):
            return "part of a program in a string" if "import " in node.value else "part of a longer string"
        at = parent[node]
        while isinstance(at, (ast.Tuple, ast.List, ast.Starred, ast.keyword)):
            at = parent[at]
        return f"string given to {ast.unparse(at.func)[:40]}" if isinstance(at, ast.Call) else f"string in a {type(at).__name__}"
    if isinstance(node, ast.Attribute):
        own = isinstance(node.value, ast.Name) and node.value.id in ("self", "cls")
        return "its own attribute" if own else "attribute of another object"
    return {ast.Name: "local variable", ast.arg: "argument or keyword", ast.keyword: "argument or keyword",
            ast.ImportFrom: "import from another module", ast.alias: "import from another module"}.get(type(node), "its own definition")


def dropped_forms(story: Story, module: str) -> dict[str, str]:
    """The forms of a dropped module's mentions, each with its first name and line."""
    if module in story.forms:
        return story.forms[module]
    text = git("show", f"{story.commit}:{module.replace('.', '/')}.py")
    names: set[str] = set()
    for path, held in story.named.items():
        if re.search(rf"\b{re.escape(Path(path).stem)}\b", text):
            names |= held
    names -= {name for name, _ in story.over}
    quoted = {name.strip('"') for name in names if name.startswith('"')}
    plain = {name for name in names if not name.startswith('"')}
    tree, parent = ast.parse(text), {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parent[child] = node
    docs = {node.body[0].value for node in ast.walk(tree)
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body
            and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)}
    forms: dict[str, str] = {}

    def said(name: str, form: str, line: int) -> None:
        forms.setdefault(form, f"{name} line {line}")

    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            hits = plain & set(re.findall(r"\w+", node.value))
            hits |= {f'"{name}"' for name in quoted if node.value == name or re.search(rf"[\"']{name}[\"']", node.value)}
        elif isinstance(node, ast.ImportFrom):
            hits = plain & {alias.name for alias in node.names}
        else:
            hits = plain & {getattr(node, field, None) for field in ("attr", "id", "arg", "name")
                            if isinstance(getattr(node, field, None), str)}
        for name in hits:
            said(name, form_of(node, name, parent, docs), node.lineno)
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        if token.type == tokenize.COMMENT:
            for name in plain & set(re.findall(r"\w+", token.string)) | {
                    f'"{name}"' for name in quoted if re.search(rf"[\"']{name}[\"']", token.string)}:
                said(name, "comment", token.start[0])
    story.forms[module] = forms
    return forms


def helper_only(tool) -> list[str]:
    """The test modules at HEAD whose code reaches run_delivery.py only through a test helper and whose text never names
    it: today's rule never proposes them, and neither does the new one."""
    files = [file for file in git("ls-tree", "-r", "--name-only", "HEAD").splitlines() if file.endswith(".py")]
    texts = tool.blobs_at(ROOT, "HEAD", [file for file in files if file.startswith("tests/")])
    code = tool.TestCode(texts, files, [], lambda file: tool.blobs_at(ROOT, "HEAD", [file]).get(file, ""))
    return sorted(Path(path).stem for path, text in texts.items()
                  if re.fullmatch(r"tests/test_\w+\.py", path) and not re.search(r"\brun_delivery\b", text)
                  and any("run_delivery" in code.names_in(at) for at in code.closure(path)))


def table(head: list[str], rows: list[list]) -> list[str]:
    return ["| " + " | ".join(head) + " |", "|" + " --- |" * len(head),
            *("| " + " | ".join(str(cell).replace("|", "\\|") for cell in row) + " |" for row in rows), ""]


def document(answer: dict, faults: dict, results: dict) -> str:
    """`replay.md`: the whole answer, for reading."""
    short = lambda module: module.removeprefix("tests.")
    stories, wide = answer["stories"], answer["stories"]["V26-4245"]
    lines = ["# What each step of the caller rule proposes and loses", "",
             "Written by `replay.py --write`; don't edit it by hand. The rule and its steps are in "
             "[the plan](../check-selection.md).", "",
             "**Steps (a) and (b) are adopted; step (c) is not.** The lead decided that from this page, and the operator "
             "hasn't reviewed it.", "",
             "- **Step (a)** counts a name or a command only in a test's code, never in a docstring, a comment or an "
             "unrelated string.",
             "- **Step (b)** also counts a command only where it reaches the tool's entry point.",
             "- **Step (c)** also stops counting the direct callers of what changed. It is measured here only.",
             "- **Strict** leaves out programs held in strings and tests that read the source's own text, which decision 1 "
             "doesn't list. The strict columns show what those corrections keep.", "",
             "## Proposals", "",
             "Checks proposed for each story over the binding its base held, with every prerequisite and guard. Caller "
             "matches are in brackets.", ""]
    steps = ["today", *STEPS]
    lines += table(["Story", *steps, "Seconds, today and (b)"],
                   [[key, *(f"{held['checks'][step]} ({held['callers'][step]})" for step in steps),
                     f"{held['seconds']['today']}, {held['seconds']['b']}"] for key, held in stories.items()]
                   + [["All", *(f"{sum(h['checks'][step] for h in stories.values())} "
                                f"({sum(h['callers'][step] for h in stories.values())})" for step in steps), ""]])
    lines += [f"**The halving.** V26-4245's merged diff brings {wide['checks']['today']} checks today, not the 61 its "
              "lane recorded: that proposal was made at an earlier head, and this machine's archives don't hold it. Step "
              f"(a) brings {wide['checks']['a']}, step (b) {wide['checks']['b']} and step (c) {wide['checks']['c']}. The "
              "target of 30 is missed, and the 61 couldn't be reproduced. The lead accepts the number as measured. Over the "
              "story's own binding, the reader entry V26-4418 adds for `test_run_delivery_tool_commits` makes it "
              f"{wide['checks']['b'] + 1}. Over the whole binding `integrate/code-readers` held on 2026-12-25 it is 40, because "
              "that binding's core boundary entry applies too. Neither is the rule's own number.", "",
              f"Over all {len(stories)} stories the adopted rule proposes "
              f"{sum(h['checks']['b'] for h in stories.values())} checks where today's proposes "
              f"{sum(h['checks']['today'] for h in stories.values())}, which is "
              f"{round(100 - 100 * sum(h['checks']['b'] for h in stories.values()) / sum(h['checks']['today'] for h in stories.values()))}% "
              "fewer.", "", "## Readers lost", "",
              "A lost reader is a check today's rule proposes and a step doesn't, that failed when the story ran or goes "
              "red under a planted fault.", ""]
    for step, lost in answer["losses"].items():
        lines += [f"### Step {step}", ""]
        if not lost:
            lines += ["None.", ""]
            continue
        lines += table(["Story", "Module", "Shown by", "How the module mentions what changed"],
                       [[one["story"], short(one["module"]), one["by"],
                         "; ".join(f"{form}: {where}" for form, where in one["mentions"].items())] for one in lost])
    lines += ["Steps (a) and (b) each lose a module that runs a whole delivery and never refers to what changed. Today's rule "
              "proposes it by accident:", "",
              "- V26-4384 `test_run_delivery` closes a delivery, which reaches `full_health_step` through the supervisor. "
              "It is proposed today for a local variable called `close_out`. Step (a) drops it. The fault turned it red in "
              "both of two runs, and it passed without the fault both times.",
              "- V26-4245 `test_run_delivery_tool_commits` starts a delivery through another test's fixture, which reaches "
              "`_init`. It is proposed today for the string \"run\", which it compares syntax-tree names with. Step (b) "
              "drops it.", "",
              "Neither holds a reference the rule could recognise, and neither only reads a file's text, so decision 5 "
              "doesn't let an entry stand in for the step on this ground. The lead accepts the loss of `test_run_delivery` for "
              "V26-4384. The second module also polices `run_delivery.py`'s text, and the reader entry V26-4418 adds for it "
              "lists `skills/run-delivery/scripts/run_delivery.py`, so that entry brings it back for V26-4245.", ""]
    lines += ["## Planted faults", "",
              "Each was planted in a story's changed function. *Proves* names a kind only when a red module is proposed "
              "through that kind alone: with the kind switched off, the replay finds the module gone.", ""]
    lines += table(["Fault", "Story", "Planted in", "What it does", "Ran", "Red", "Proves"],
                   [[key, held["story"], f"`{faults[key]['function']}`", faults[key]["plants"], held["ran"],
                     ", ".join(f"{short(m)} {n}" for m, n in held["red"].items()) or "none",
                     "; ".join(f"{kind}: {', '.join(map(short, modules))}" for kind, modules in held["proves"].items())
                     or "-"] for key, held in answer["faults"].items()])
    counts = collections.Counter(kind for held in answer["faults"].values() for kind in held["proves"])
    silent = [key for key, held in answer["faults"].items() if not held["red"]]
    lines += ["### Faults that turned nothing red", "",
              f"{len(silent)} faults turned no module red among those today's rule proposes that ran. Each was planted "
              "again under the tests that should notice it. In each story every module step (b) drops ran, "
              + ("so none of these faults hides a reader step (b) loses." if not any(
                  answer["faults"][key]["unrun"] for key in silent) else "except: " + ", ".join(
                  f"{key}: {', '.join(answer['faults'][key]['unrun'])}" for key in silent if answer["faults"][key]["unrun"])),
              ""]
    rows = []
    for key in silent:
        caught = results.get("catches", {}).get(key) or {"modules": [], "red": {}}
        story = answer["stories"][answer["faults"][key]["story"]]
        noticed = [f"{short(module)} {len(tests)}" + (
            " (the story changes it)" if module in answer["faults"][key]["changed"] else
            " (step (b) proposes it)" if module in story["reasons"] else
            " (never proposed by today's rule)" if module not in story["today"] else " (LOST)")
            for module, tests in caught["red"].items()]
        rows.append([key, faults[key]["story"], ", ".join(map(short, caught["modules"])), "; ".join(noticed) or "none",
                     faults[key].get("empty", "")])
    lines += table(["Fault", "Story", "Run again with", "Red there", "What the empty result means"], rows)
    failing = {key: tests for held in results["baselines"].items() for key, tests in [(held[0], [
        name for names in held[1]["failing"].values() for name in names])] if tests}
    if failing:
        lines += ["### Tests that already failed", "", "These failed with no fault planted, so no fault is credited with "
                  "them.", ""]
        lines += table(["Story", "Tests", "Why"], [[key, "; ".join(tests), KNOWN.get(key, "not established")]
                                                   for key, tests in failing.items()])
    lines += [f"- `{key}` proved no kind, so `{fault['replacedBy']}` stands in for it." for key, fault in faults.items()
              if fault.get("replacedBy")]
    lines += ["", "The first twenty faults were written before any proposal of the new rule was read. The `form` ones, "
              "`name-4` and `import-3` came after, to cover the forms step (b) drops and to replace a fault that proved "
              "nothing. A story's three slowest modules, `test_run_delivery`, `test_run_delivery_supervisor` and "
              "`test_merge_queue`, mostly ran only where step (b) drops them, so step (c) may lose more than is shown.", "",
              "## What the replay corrected", "",
              "The readers a draft of steps (a) and (b) lost, each kept now and held by a test:", "",
              "- a program held in a string that imports the source (`program-1`, V26-3821 `test_planning_record`);",
              "- a test that reads the source's own text and looks a changed name up in it (`source-text-1` and `source-text-2`, "
              "V26-4190 `test_run_delivery_peers`);",
              "- a program that loads the file an argument names (V26-4169 `test_run_delivery`);",
              "- a module another source's function gives back, such as `tool._collab()` (V26-4345 `test_collab_join`, "
              "`test_planning_record`);",
              "- a command run through a path a test function builds (V26-4345 `test_delivery_views_adopter`).", "",
              "The last three were found by reading every dropped mention, not by a fault. A review then found two parser edits "
              "whose readers a later draft lost. Each reader fails under its edit and is proposed now:", ""]
    lines += [f"- `{one['command']}` in `{one['path']}`: `{one['module']}` (red there: {one['red']}) "
              + (one["why"] or "the adopted step MISSES") + "." for one in answer["parsers"]]
    lines += [""]
    lines += ["Faults that prove each kind: " + ", ".join(f"{kind} {counts[kind]}" for kind in (*KINDS, "direct caller"))
              + ".", ""]
    failures = load("failures.json")
    why = collections.Counter(one["why"] for one in failures if not one["counts"])
    lines += ["## Recorded failures", "",
              f"This machine's archives hold {len({(f['delivery'], f['entry']) for f in failures})} failed checks, naming "
              f"{len(failures)} modules or checks. {sum(f['counts'] for f in failures)} were reached through the caller "
              "rule and nothing else, and no other failure can say anything about it:", ""]
    lines += [f"- {f['story']}: `{f['module']}`" for f in failures if f["counts"]]
    lines += ["", "The others: " + "; ".join(f"{said}, {count}" for said, count in why.most_common()) + ".", "",
              "A failed full-health or integration run is recorded for a batch of merges and names no module, so none is "
              "counted. The archives on the other machine, Olorin, weren't read: it was offline.", "",
              "## What the steps drop", "",
              "Every module a step drops, by the form its mentions of a changed name or command take.", ""]
    for step in ("a", "b"):
        lines += [f"### Step ({step})", ""]
        lines += table(["Form", "Modules", "The modules"],
                       [[form, len(held), "; ".join(sorted(one.replace("tests.", "") for one in held))]
                        for form, held in sorted(answer["forms"][step].items(), key=lambda one: -len(one[1]))])
    lines += ["## Reached only through a helper", "",
              f"{len(answer['helperOnly'])} test modules reach `run_delivery.py` only through a test helper and never "
              "name it. Neither rule proposes them; this is a finding, not a change: "
              + ", ".join(f"`{name}`" for name in answer["helperOnly"]) + ".", ""]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--story", nargs="*")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    tool, results = new_rule(), load("results.json") or {"baselines": {}, "faults": {}}
    recorded, wrong = [f for f in load("failures.json") if f["counts"]], False
    answer: dict = {"adopted": ADOPTED, "stories": {}, "faults": {}, "losses": {step: [] for step in STEPS},
                    "forms": {step: {} for step in STEPS}}
    faults = {fault["id"]: fault for fault in load("faults.json")}
    for entry in load("stories.json"):
        key, commit = entry["story"], entry["commit"]
        if args.story and key not in args.story:
            continue
        story = Story(tool, commit)
        began = time.monotonic()
        before, story.over = today.proposal(ROOT, commit)
        took = {"today": round(time.monotonic() - began, 1)}
        proposals, callers = {"today": story.checks(before)}, {"today": sorted(before)}
        found: dict[str, dict] = {}
        for step, off in STEPS.items():
            began = time.monotonic()
            found[step], over = tool.caller_modules(None, story.base, commit, ROOT, off=frozenset(off))
            took[step] = round(time.monotonic() - began, 1)
            proposals[step], callers[step] = story.checks(found[step]), sorted(found[step])
            wider = set(found[step]) - set(before)
            if wider or (step != "c" and over != story.over):
                print(f"{key} step {step} is wider than today's rule: {sorted(wider)} {over} {story.over}")
                wrong = True
        answer["stories"][key] = {
            "commit": commit, "checks": {step: len(held) for step, held in proposals.items()},
            "callers": {step: len(held) for step, held in callers.items()}, "seconds": took, "overMatched": len(story.over),
            "today": sorted(before), "reasons": {name: caller.why() for name, caller in sorted(found[ADOPTED].items())},
            "dropped": {step: sorted(set(proposals["today"]) - set(proposals[step])) for step in STEPS}}
        print(f"{key}: checks " + ", ".join(f"{step} {len(held)}" for step, held in proposals.items())
              + "; callers " + ", ".join(f"{step} {len(held)}" for step, held in callers.items())
              + f"; {took['today']}s today, {took[ADOPTED]}s step {ADOPTED}", flush=True)
        reds = {(fault_id, module): tests for fault_id, held in results["faults"].items()
                if held["story"] == key for module, tests in held["red"].items()}
        reds.update({("recorded", f["module"]): f["failing"] for f in recorded if f["story"] == key})
        for step in STEPS:
            for (source, module), tests in reds.items():
                if module in answer["stories"][key]["dropped"][step]:
                    answer["losses"][step].append({"story": key, "by": source, "module": module, "failing": tests[:3],
                                                   "mentions": dropped_forms(story, module)})
            if step in ("a", "b"):
                earlier = set(answer["stories"][key]["dropped"]["a"]) if step == "b" else set()
                for module in set(answer["stories"][key]["dropped"][step]) - earlier:
                    for form, where in dropped_forms(story, module).items():
                        answer["forms"][step].setdefault(form, []).append(f"{key} {module}: {where}")
        # What each fault proves: a module only this kind brings, red under the fault, and lost with the kind off.
        single = {}
        for kind in KINDS:
            left, _ = tool.caller_modules(None, story.base, commit, ROOT, off=frozenset({kind}))
            single[kind] = set(found["b"]) - set(left)
        single["direct caller"] = set(found["b"]) - set(found["c"])
        # The modules a fault can say anything about: the rest are proposed by every step, or by something else anyway.
        answer["stories"][key]["single"] = {kind: sorted(held - story.without) for kind, held in single.items()}
        answer["stories"][key]["decides"] = sorted(
            (set(before) - set(found["c"]) | set().union(*single.values())) - story.without)
        for fault_id, held in results["faults"].items():
            if held["story"] != key:
                continue
            proved = {kind: sorted(module for module in held["red"] if module in modules and module not in story.without)
                      for kind, modules in single.items()}
            answer["faults"][fault_id] = {
                "story": key, "aims": faults[fault_id]["aims"], "seconds": held["seconds"], "ran": len(held["modules"]),
                "unrun": sorted(set(answer["stories"][key]["dropped"][ADOPTED]) & set(before) - set(held["modules"])),
                "changed": sorted(story.test_modules),
                "red": {module: len(tests) for module, tests in held["red"].items()},
                "proves": {kind: {module: found["b"][module].why() for module in modules}
                           for kind, modules in proved.items() if modules}}
    answer["parsers"] = parser_edits(tool)
    for one in answer["parsers"]:
        print(f"parser edit {one['command']}: {one['module']} " + (one["why"] or "MISSED"))
    for step, lost in answer["losses"].items():
        print(f"step {step} loses {len({(one['story'], one['module']) for one in lost})} readers"
              + ("" if not lost else ":"))
        for one in lost:
            print(f"  {one['story']} {one['module']} by {one['by']}: {one['mentions']}")
    counts = collections.Counter(kind for held in answer["faults"].values() for kind in held["proves"])
    print("faults that prove each kind: " + ", ".join(f"{kind} {counts[kind]}" for kind in (*KINDS, "direct caller")))
    print("faults that turned nothing red: " + (", ".join(i for i, held in answer["faults"].items() if not held["red"]) or "none"))
    answer["helperOnly"] = helper_only(tool)
    if args.write:
        (HERE / "replay.md").write_text(document(answer, faults, load("results.json") or results), encoding="utf-8")
        (HERE / "replay.json").write_text(json.dumps(answer, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    lost = {(one["story"], one["module"]) for one in answer["losses"][ADOPTED]} - ACCEPTED
    missed = [one for one in answer["parsers"] if not one["why"]]
    for story, module in sorted(lost):
        print(f"step {ADOPTED} loses {module} for {story}, which nobody accepted")
    return 1 if wrong or lost or missed else 0


if __name__ == "__main__":
    sys.exit(main())
