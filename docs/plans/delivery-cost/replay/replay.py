"""Replay merged stories through today's caller rule and each step of the new one, and say what each step loses.

    .venv/bin/python -B docs/plans/delivery-cost/replay/replay.py [--story KEY ...] [--write]

Reads `stories.json`, `faults.json`, `failures.json` (the recorded failures) and `results.json` (what `plant.py` found),
and prints each step's proposals, its losses with their references, and which kind of reference each fault proves.
`--write` keeps the whole answer in `replay.json`. It exits 1 when a step proposes a check today's rule doesn't, or when
an adopted step (`ADOPTED`) loses a reader.

The steps, each over the one before: "a" counts a name or a command only in code; "b" counts a command only where it
reaches the tool's entry point; "c" no longer counts a direct caller. "a strict" and "b strict" leave out programs held
in strings, which decision 1 doesn't list: they show what that correction keeps.
"""

from __future__ import annotations

import argparse
import ast
import collections
import importlib.util
import io
import json
import re
import subprocess
import sys
import time
import tokenize
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import today  # noqa: E402

ROOT = today.ROOT
STEPS = {"a strict": {"reach", "program"}, "a": {"reach"}, "b strict": {"program"}, "b": set(), "c": {"callers"}}
ADOPTED = "b"
KINDS = ("import", "name", "patch", "command", "program")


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
        return [check["id"] if isinstance(check, dict) else check for check in resolved]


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
            ast.ImportFrom: "import from another module"}.get(type(node), "its own definition")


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


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--story", nargs="*")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    tool, results = new_rule(), load("results.json") or {"baselines": {}, "faults": {}}
    recorded, wrong = load("failures.json") or [], False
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
            "reasons": {name: caller.why() for name, caller in sorted(found[ADOPTED].items())},
            "dropped": {step: sorted(set(proposals["today"]) - set(proposals[step])) for step in STEPS}}
        print(f"{key}: checks " + ", ".join(f"{step} {len(held)}" for step, held in proposals.items())
              + "; callers " + ", ".join(f"{step} {len(held)}" for step, held in callers.items())
              + f"; {took['today']}s today, {took[ADOPTED]}s step {ADOPTED}", flush=True)
        reds = {(fault_id, module): tests for fault_id, held in results["faults"].items()
                if held["story"] == key for module, tests in held["red"].items()}
        reds.update({("recorded", f["check"]): f["failing"] for f in recorded if f["story"] == key})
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
                "red": {module: len(tests) for module, tests in held["red"].items()},
                "proves": {kind: {module: found["b"][module].why() for module in modules}
                           for kind, modules in proved.items() if modules}}
    for step, lost in answer["losses"].items():
        print(f"step {step} loses {len({(one['story'], one['module']) for one in lost})} readers"
              + ("" if not lost else ":"))
        for one in lost:
            print(f"  {one['story']} {one['module']} by {one['by']}: {one['mentions']}")
    counts = collections.Counter(kind for held in answer["faults"].values() for kind in held["proves"])
    print("faults that prove each kind: " + ", ".join(f"{kind} {counts[kind]}" for kind in (*KINDS, "direct caller")))
    print("faults that turned nothing red: " + (", ".join(i for i, held in answer["faults"].items() if not held["red"]) or "none"))
    if args.write:
        (HERE / "replay.json").write_text(json.dumps(answer, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 1 if wrong or answer["losses"][ADOPTED] else 0


if __name__ == "__main__":
    sys.exit(main())
