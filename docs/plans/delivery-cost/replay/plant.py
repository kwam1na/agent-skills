"""Run each planted fault of `faults.json` against every module today's caller rule proposes for its story.

    .venv/bin/python -B docs/plans/delivery-cost/replay/plant.py --tree <detached checkout> [--only ID ...] [--decides | --catch] [--check]

`--tree` is a checkout made for this and nothing else: it is moved to each story's commit and its files are rewritten.
Each story's modules run once without a fault, then once under each fault, with at most four workers. A module is red
under a fault when a test fails that passed without it. Results are merged into `results.json` beside this file.
`--decides` runs only the modules `replay.json` says a fault can speak about: each one some step drops, or that only one
kind of reference brings. The rest are proposed at every step or by something else, so no fault can show them lost. The
three `SLOW` modules run only where step (b) drops them, so a loss of one at step (c) can go unseen.
A story whose faults all say `"modules": "dropped"` runs the ones step (b) drops, the only ones those faults ask about.
`--catch` runs each fault's `catchers` instead, the modules that should notice it whether or not a rule proposes them,
without the fault and with it: a fault nothing proposed noticed is then a sound one, or a bad plant.
`--check` only plants and removes each fault, to show that its text is in the story's source once.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import today  # noqa: E402

SLOW = {"tests.test_run_delivery", "tests.test_run_delivery_supervisor", "tests.test_merge_queue"}
RESULTS = HERE / "results.json"


def sh(*argv, cwd: Path, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run([str(a) for a in argv], cwd=cwd, check=check, capture_output=True, text=True)


def planted(text: str, edits: list[dict]) -> str:
    for edit in edits:
        start, end = 0, len(text)
        if edit["within"]:
            node = next(n for n in ast.parse(text).body if getattr(n, "name", None) == edit["within"])
            lines = text.splitlines(keepends=True)
            start, end = sum(map(len, lines[:node.lineno - 1])), sum(map(len, lines[:node.end_lineno]))
        held = text[start:end]
        if held.count(edit["old"]) != 1:
            raise SystemExit(f"{edit['old']!r} is in the source {held.count(edit['old'])} times, not once")
        text = text[:start] + held.replace(edit["old"], edit["new"]) + text[end:]
    ast.parse(text)
    return text


FAILED = re.compile(r"^(?:FAIL|ERROR|UNEXPECTED SUCCESS): .*?\(?(tests\.test_\w+(?:\.\w+)*)", re.M)


def failing(tree: Path, modules: list[str]) -> tuple[dict[str, list[str]], float]:
    """The failing test ids of `modules`, by module, read from the whole output of the story's own runner: its
    failures report lists only the first ones."""
    runner = tree / "scripts/run-tests.py"
    if '"tests", nargs' not in runner.read_text(encoding="utf-8"):  # V26-4113's runner takes no module names
        runner.write_text((today.ROOT / "scripts/run-tests.py").read_text(encoding="utf-8"), encoding="utf-8")
    began = time.monotonic()
    done = sh(tree / ".venv/bin/python", "-B", "scripts/run-tests.py", "--workers", "4", *modules, cwd=tree, check=False)
    took = time.monotonic() - began
    said = done.stdout + done.stderr
    ids = sorted(set(FAILED.findall(said)))
    if done.returncode not in (0, 1) or bool(done.returncode) != bool(ids):
        raise SystemExit(f"run-tests exited {done.returncode} and named {len(ids)} failures: {said[-3000:]}")
    found: dict[str, list[str]] = {}
    for name in ids:
        found.setdefault(".".join(name.split(".")[:2]), []).append(name)
    return found, took


def catch(tree: Path, commit: str, faults: list[dict], results: dict) -> None:
    modules = sorted({module for fault in faults for module in fault.get("catchers", ())})
    clean = {name for ids in failing(tree, modules)[0].values() for name in ids} if modules else set()
    for fault in (f for f in faults if f.get("catchers")):
        path = tree / fault["path"]
        path.write_text(planted(path.read_text(encoding="utf-8"), fault["edits"]), encoding="utf-8")
        sh(tree / ".venv/bin/python", "-B", "scripts/update-provenance.py", cwd=tree, check=False)
        red, took = failing(tree, fault["catchers"])
        kept = {module: held for module, ids in sorted(red.items()) if (held := [name for name in ids if name not in clean])}
        results.setdefault("catches", {})[fault["id"]] = {"modules": fault["catchers"], "seconds": round(took),
                                                          "alreadyFailing": sorted(clean), "red": kept}
        RESULTS.write_text(json.dumps(results, indent=2) + "\n")
        print(fault["id"], f"{round(took)}s", {module: len(ids) for module, ids in kept.items()}, flush=True)
        sh("git", "checkout", "-q", "--force", commit, cwd=tree)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tree", type=Path, required=True)
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--decides", action="store_true")
    parser.add_argument("--catch", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    tree = args.tree.resolve()
    if (tree / ".git").is_dir():
        raise SystemExit("--tree is a linked worktree made for this, never a repository's own checkout")
    commits = {entry["story"]: entry["commit"] for entry in json.loads((HERE / "stories.json").read_text())}
    faults = [f for f in json.loads((HERE / "faults.json").read_text()) if not args.only or f["id"] in args.only]
    results = json.loads(RESULTS.read_text()) if RESULTS.exists() else {"baselines": {}, "faults": {}}
    for story in dict.fromkeys(f["story"] for f in faults):
        sh("git", "checkout", "-q", "--force", "--detach", commits[story], cwd=tree)
        modules = sorted(today.proposal(tree, commits[story])[0])
        if args.decides:
            held = json.loads((HERE / "replay.json").read_text())["stories"][story]
            only = {fault.get("modules") for fault in faults if fault["story"] == story} == {"dropped"}
            speak = held["dropped"]["b"] if only else [
                module for module in held["decides"] if module not in SLOW or module in held["dropped"]["b"]]
            modules = [module for module in modules if module in speak]
        if args.catch:
            sh("python3", "scripts/bootstrap-test-environment.py", cwd=tree)
            catch(tree, commits[story], [f for f in faults if f["story"] == story], results)
            continue
        if not args.check:
            sh("python3", "scripts/bootstrap-test-environment.py", cwd=tree)
            if set(modules) - set(results["baselines"].get(story, {}).get("modules", [])):
                red, took = failing(tree, modules)
                results["baselines"][story] = {"modules": modules, "seconds": round(took), "failing": red}
                RESULTS.write_text(json.dumps(results, indent=2) + "\n")
        for fault in (f for f in faults if f["story"] == story):
            path = tree / fault["path"]
            source = path.read_text(encoding="utf-8")
            path.write_text(planted(source, fault["edits"]), encoding="utf-8")
            if not args.check:
                # A release is built only from a corpus whose recorded digests match, so the lock moves with the fault.
                sh(tree / ".venv/bin/python", "-B", "scripts/update-provenance.py", cwd=tree, check=False)
                before = {name for ids in results["baselines"][story]["failing"].values() for name in ids}
                red, took = failing(tree, modules)
                red = {m: [name for name in ids if name not in before] for m, ids in red.items()}
                results["faults"][fault["id"]] = {"story": story, "modules": modules, "seconds": round(took),
                                                  "red": {m: ids for m, ids in sorted(red.items()) if ids}}
                RESULTS.write_text(json.dumps(results, indent=2) + "\n")
                print(fault["id"], f"{round(took)}s", {m: len(ids) for m, ids in red.items() if ids}, flush=True)
            else:
                print(fault["id"], "plants in", fault["path"], "against", len(modules), "modules")
            sh("git", "checkout", "-q", "--force", commits[story], cwd=tree)


if __name__ == "__main__":
    main()
