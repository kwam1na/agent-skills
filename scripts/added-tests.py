#!/usr/bin/env python3
"""Say in one line what a change's tests add: how many, the seconds measured, and how many weren't measured.

    scripts/added-tests.py --base <commit> [--timings <file>]

The tests it adds are the ids ``scripts/run-tests.py --list-ids`` discovers in
this checkout less those it discovers in the base commit's tree, which is
read into a folder of its own and discovered with this checkout's runner. The
seconds are taken from a ``--timings`` file, only for the added tests it ran,
and only when the file names this checkout's ``HEAD`` as its ``commit``: a
file from another commit, or none, measures nothing, and every added test is
then counted as not measured. It changes nothing and always exits 0 once it
has read both commits; 2 when it can't.
"""

from __future__ import annotations

import argparse
import io
import json
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class Refused(Exception):
    pass


def git(root: Path, *args: str) -> bytes:
    done = subprocess.run(["git", "-C", str(root), *args], stdin=subprocess.DEVNULL, capture_output=True)
    if done.returncode != 0:
        raise Refused(f"git {' '.join(args)}: {done.stderr.decode(errors='replace').strip() or done.returncode}")
    return done.stdout


def discovered(runner: Path, tree: Path) -> set[str]:
    done = subprocess.run([sys.executable, "-B", str(runner), "-s", str(tree / "tests"), "-t", str(tree), "--list-ids"],
                          cwd=tree, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    if done.returncode != 0:
        raise Refused(f"run-tests.py --list-ids in {tree}: {done.stderr.strip()[-400:] or done.returncode}")
    return set(done.stdout.split())


def base_ids(root: Path, base: str, runner: Path) -> set[str]:
    """The ids the base commit's tree holds, discovered with ``runner``."""
    with tempfile.TemporaryDirectory(prefix="added-tests-") as folder:
        tree = Path(folder) / "tree"
        tree.mkdir()
        with tarfile.open(fileobj=io.BytesIO(git(root, "archive", "--format=tar", base)), mode="r:") as archive:
            archive.extractall(tree, filter="tar") if hasattr(tarfile, "tar_filter") else archive.extractall(tree)
        return discovered(runner, tree)


def summary(added: set[str], timings: dict | None, head: str) -> str:
    """The one line: what the change adds, what was measured and what wasn't."""
    ran: dict[str, float] = {}
    why = "no timings file"
    if timings is not None:
        if timings.get("commit") != head:
            why = f"its timings are from {timings.get('commit') or 'no commit'}, not {head}"
        else:
            times = timings.get("testTimes") or {}
            skipped = timings.get("skippedTests") or {}
            ran = {test: float(times[test]) for test in added if test in times and test not in skipped}
            why = ""
    unmeasured = len(added) - len(ran)
    line = (f"adds {len(added)} test{'' if len(added) == 1 else 's'}: {sum(ran.values()):.1f}s measured over "
            f"{len(ran)}, {unmeasured} not measured")
    return f"{line} ({why})" if why and added else line


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", required=True, help="the commit the change starts from")
    parser.add_argument("--timings", type=Path, help="a scripts/run-tests.py --timings file from this checkout's HEAD")
    parser.add_argument("--root", type=Path, default=ROOT, help="the checkout; this script's own when absent")
    arguments = parser.parse_args(argv)
    root = arguments.root.resolve()
    runner = root / "scripts" / "run-tests.py"
    try:
        head = git(root, "rev-parse", "--verify", "HEAD").decode().strip()
        base = git(root, "rev-parse", "--verify", f"{arguments.base}^{{commit}}").decode().strip()
        added = discovered(runner, root) - base_ids(root, base, runner)
        timings = None
        if arguments.timings is not None:
            try:
                timings = json.loads(arguments.timings.read_text(encoding="utf-8"))
            except (OSError, ValueError) as error:
                raise Refused(f"{arguments.timings}: {error}") from None
            if not isinstance(timings, dict):
                raise Refused(f"{arguments.timings}: not a timings file")
    except Refused as error:
        print(f"added-tests: {error}", file=sys.stderr)
        return 2
    print(summary(added, timings, head))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
