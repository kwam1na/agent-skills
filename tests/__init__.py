from __future__ import annotations

import atexit
import importlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

# Bytecode under skills/ fails corpus validation, and tests import skill scripts and start them.
sys.dont_write_bytecode = True
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
# Empty means no template: every fixture's git init and clone would otherwise write the sample hooks.
os.environ.setdefault("GIT_TEMPLATE_DIR", "")
# Every test process gets its own machine ledger, overwriting any it inherited, so no test reads or writes the real
# machine directory and a fixture's queue or command, which inherits this, uses the test's ledger too.
MACHINE_DIRECTORY = os.environ["AGENT_SKILLS_MACHINE_DIR"] = tempfile.mkdtemp(prefix="agent-skills-machine-")
atexit.register(shutil.rmtree, MACHINE_DIRECTORY, True)
# The code `tests/cached_main.py` compiles once and keeps for every fixture start, never under the checkout or a
# generation. Under `scripts/run-tests.py` it is the run's, shared by its units and removed by the runner as the run
# ends. Otherwise it is this test process's own, made here and removed as it exits. Overwritten like the ledger either
# way, so a test process never uses, or removes, a folder some other process left it.
_RUN_CODE = os.environ.get("AGENT_SKILLS_RUN_CODE_CACHE")
if _RUN_CODE and os.path.isdir(_RUN_CODE):
    CODE_CACHE = os.environ["AGENT_SKILLS_CODE_CACHE"] = _RUN_CODE
else:
    CODE_CACHE = os.environ["AGENT_SKILLS_CODE_CACHE"] = tempfile.mkdtemp(prefix="agent-skills-code-")
    atexit.register(shutil.rmtree, CODE_CACHE, True)
# The releases a unit's tests build and install, built once in a run and shared by its units, read-only. Under
# `scripts/run-tests.py` the folder is the run's, and the runner removes it as the run ends; otherwise there is none, and
# each test process builds its own.
_RUN_RELEASES = os.environ.get("AGENT_SKILLS_RUN_RELEASES")
SHARED_RELEASES = Path(_RUN_RELEASES) if _RUN_RELEASES and os.path.isdir(_RUN_RELEASES) else None


TESTS = Path(__file__).resolve().parent


def credential_variables() -> list[str]:
    """The provider tokens this repository's delivery views list: no test reaches the live tracker, forge or host with
    them, and a test that needs one sets a fixture value."""
    try:
        views = json.loads((TESTS.parent / ".agents/delivery-views.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    hosted = views.get("hosted") if isinstance(views.get("hosted"), dict) else {}
    names = [*views.get("scrubEnv", []), hosted.get("tokenEnv")]
    return sorted({name for name in names if isinstance(name, str) and name})


for _name in credential_variables():
    os.environ.pop(_name, None)

try:
    importlib.import_module("jsonschema")
except ModuleNotFoundError as error:
    if error.name != "jsonschema":
        raise
    TEST_EXTRA_MISSING = True
else:
    TEST_EXTRA_MISSING = False


# Preserve the existing discovery command's top-level helper imports while
# the package-aware command imports each test as `tests.test_*`.
tests_path = str(TESTS)
if tests_path not in sys.path:
    sys.path.insert(0, tests_path)


if TEST_EXTRA_MISSING:
    class TestExtraDependency(unittest.TestCase):
        def test_test_extra_is_installed(self) -> None:
            self.fail(
                "The repository test extra is missing; run "
                "python3 -m pip install -e '.[test]' before running the suite."
            )

    # Intercept only the missing-dependency path. With dependencies installed,
    # unittest discovers the suite normally; there is no success-path loader.
    def load_tests(
        loader: unittest.TestLoader,
        standard_tests: unittest.TestSuite,
        pattern: str | None,
    ) -> unittest.TestSuite:
        return standard_tests
