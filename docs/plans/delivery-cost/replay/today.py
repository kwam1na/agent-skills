"""Today's caller rule, as main held it before V26-4416: the tool at TODAY, loaded from git, never this checkout's."""

from __future__ import annotations

import atexit
import functools
import importlib.util
import io
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
TODAY = "fafc5cf7"


@functools.lru_cache
def tool():
    folder = Path(tempfile.mkdtemp(prefix="replay-today-"))
    atexit.register(shutil.rmtree, folder, True)
    packed = subprocess.run(["git", "archive", TODAY, "skills"], cwd=ROOT, check=True, capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(packed)) as archive:
        archive.extractall(folder, filter="data")
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("run_delivery_today",
                                                  folder / "skills/run-delivery/scripts/run_delivery.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def proposal(root: Path, commit: str) -> tuple[dict[str, str], list]:
    """Today's caller matches for the story merged as `commit`, one squash commit over its parent."""
    return tool().caller_modules(None, f"{commit}^", commit, root)
