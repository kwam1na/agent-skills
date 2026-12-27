from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from unittest import mock

from agent_skills.release import build_release
from agent_skills.validate import canonical_json


CORPUS_ROOT = Path(__file__).resolve().parents[1]
ADOPTING_FIXTURE = CORPUS_ROOT / "tests" / "fixtures" / "adopting-repos"


def run_git(root: Path, *arguments: str) -> str:
    # No automatic maintenance: a detached run after a commit races the fixture's removal of the folder.
    return subprocess.run(
        ["git", "-c", "maintenance.auto=false", "-c", "gc.auto=0", *arguments],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def initialize_repository(parent: Path) -> Path:
    root = parent / "adopting-repository"
    shutil.copytree(ADOPTING_FIXTURE, root)
    run_git(root, "init", "-q")
    run_git(root, "config", "user.email", "tests@example.invalid")
    run_git(root, "config", "user.name", "Lifecycle Tests")
    run_git(root, "add", ".")
    run_git(root, "commit", "-qm", "initial fixture")
    return root


def build_version(parent: Path, release_id: str) -> tuple[Path, Path]:
    archive = parent / f"{release_id}.zip"
    metadata = parent / f"{release_id}.release.json"
    build_release(
        CORPUS_ROOT,
        archive,
        metadata,
        release_id=release_id,
        profile_id="core",
    )
    return archive, metadata


def _kept(case: object, name: str, build) -> Path:
    """The folder `build(folder)` fills, built once for the case's class under `name` and removed after the class.
    A build reads only the unchanged corpus, so every case of the class would build the same bytes."""
    cls = type(case)
    kept = cls.__dict__.get("kept_lifecycle_builds")
    if kept is None:
        kept = cls.kept_lifecycle_builds = {"": Path(tempfile.mkdtemp(prefix="kept-lifecycle-"))}
        cls.addClassCleanup(shutil.rmtree, kept[""], True)
        cls.addClassCleanup(delattr, cls, "kept_lifecycle_builds")
    if name not in kept:
        # A folder of its own each time, so a build that failed leaves the next case its own error, not this one's folder.
        folder = Path(tempfile.mkdtemp(dir=kept[""]))
        build(folder)
        kept[name] = folder
    return kept[name]


def kept_release(case: object, archive: Path, metadata: Path, *, release_id: str, profile_id: str) -> tuple[Path, Path]:
    """What `build_release(CORPUS_ROOT, archive, metadata, ...)` writes, as the case's own copy. The release is built
    once for the case's class and each set of settings, and copied to these paths for every case that asks: its bytes
    depend on neither path, so a case may change or remove its copy and the next case still gets the built one."""
    def build(folder: Path) -> None:
        build_release(CORPUS_ROOT, folder / "release.zip", folder / "release.json",
                      release_id=release_id, profile_id=profile_id)

    built = _kept(case, repr(("release", release_id, profile_id)), build)
    metadata.parent.mkdir(parents=True, exist_ok=True)
    archive.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(built / "release.zip", archive)
    shutil.copyfile(built / "release.json", metadata)
    return archive, metadata


def kept_version(case: object, parent: Path, release_id: str) -> tuple[Path, Path]:
    """`build_version(parent, release_id)`, built once for the case's class: see `kept_release`."""
    return kept_release(case, parent / f"{release_id}.zip", parent / f"{release_id}.release.json",
                        release_id=release_id, profile_id="core")


def kept_repository(case: object, parent: Path) -> Path:
    """`initialize_repository(parent)`, built once for the case's class and copied into `parent` for each case, so a
    case that commits to it, changes it or removes it leaves the next case the repository as built."""
    built = _kept(case, "repository", initialize_repository) / "adopting-repository"
    root = parent / "adopting-repository"
    shutil.copytree(built, root, symlinks=True)
    return root


# A core skill with no dependencies, so the same hook-bearing release can be adopted too.
HOOK_SKILL = "compound-delivery-kernel"
HOLD_SCRIPT = (
    "import json, sys\n"
    "json.load(sys.stdin)\n"
    'print(json.dumps({"verdict": "block", "reason": "held by the fixture"}))\n'
)
ORIENT_SCRIPT = (
    "import json, sys\n"
    "json.load(sys.stdin)\n"
    'print(json.dumps({"verdict": "allow", "context": "oriented by the fixture"}))\n'
)


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def hooked_corpus(target: Path, events: tuple[str, ...], *, hosts: tuple[str, ...] = ("claude-code",)) -> Path:
    """A copy of the corpus whose ``HOOK_SKILL`` declares one hook for ``hosts`` for each of ``events``."""
    from corpus_copy import copy_corpus

    copy_corpus(target)
    scripts = {"stop": ("hold", HOLD_SCRIPT), "session-start": ("orient", ORIENT_SCRIPT)}
    manifest = {
        "hooks": [
            {
                "argv": [f"scripts/{scripts[event][0]}.py"],
                "event": event,
                "hosts": list(hosts),
                "id": f"{HOOK_SKILL}.{scripts[event][0]}",
            }
            for event in events
        ],
        "schemaVersion": "skill-hooks/1",
    }
    outputs = {"hooks.json": json.dumps(manifest, indent=2) + "\n"}
    for event in events:
        name, body = scripts[event]
        outputs[f"scripts/{name}.py"] = body
    catalog = json.loads((target / "catalog.json").read_text(encoding="utf-8"))
    skill = next(skill for skill in catalog["skills"] if skill["id"] == HOOK_SKILL)
    provenance_path = target / "provenance.lock.json"
    provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
    entry = next(entry for entry in provenance["entries"] if entry["id"] == skill["provenanceId"])
    added = []
    for relative, contents in outputs.items():
        path = target / "skills" / HOOK_SKILL / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents, encoding="utf-8")
        output = f"skills/{HOOK_SKILL}/{relative}"
        added.append(output)
        entry["outputs"].append({"path": output, "sha256": hashlib.sha256(contents.encode()).hexdigest()})
    entry["outputs"].sort(key=lambda item: item["path"])
    _write_json(provenance_path, provenance)
    for profile_id in skill["profiles"]:
        profile_path = target / "profiles" / f"{profile_id}.json"
        profile = json.loads(profile_path.read_text(encoding="utf-8"))
        if profile.get("expectedFiles") is not None:
            profile["expectedFiles"] = sorted([*profile["expectedFiles"], *added])
            _write_json(profile_path, profile)
    return target


def build_hooked_version(corpus: Path, parent: Path, release_id: str) -> tuple[Path, Path]:
    archive = parent / f"{release_id}.zip"
    metadata = parent / f"{release_id}.release.json"
    build_release(corpus, archive, metadata, release_id=release_id, profile_id="core")
    return archive, metadata


def forge_provenance_failure(archive: Path, metadata: Path) -> None:
    with zipfile.ZipFile(archive) as source:
        entries = {name: source.read(name) for name in source.namelist()}
    provenance = json.loads(entries["provenance.lock.json"])
    provenance["entries"][0]["outputs"][0]["sha256"] = "0" * 64
    entries["provenance.lock.json"] = canonical_json(provenance).encode()
    manifest = json.loads(entries["release-manifest.json"])
    payload = {path: contents for path, contents in entries.items() if path != "release-manifest.json"}

    def path_digest(paths: list[str]) -> str:
        records = [
            {"path": path, "sha256": hashlib.sha256(payload[path]).hexdigest()}
            for path in sorted(paths)
        ]
        return hashlib.sha256(canonical_json(records).encode()).hexdigest()

    for record in manifest["files"]:
        record["sha256"] = hashlib.sha256(payload[record["path"]]).hexdigest()
    paths = sorted(payload)
    manifest["contentSha256"] = path_digest(paths)
    manifest["groups"]["core"]["sha256"] = path_digest(paths)
    entries["release-manifest.json"] = canonical_json(manifest).encode()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as target:
        for path, contents in sorted(entries.items()):
            target.writestr(path, contents)
    detached = json.loads(metadata.read_text(encoding="utf-8"))
    detached["archiveSha256"] = hashlib.sha256(archive.read_bytes()).hexdigest()
    metadata.write_text(canonical_json(detached), encoding="utf-8")


def unrelated_digest(root: Path) -> str:
    digest = hashlib.sha256()
    managed = root / ".agent-skills"
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        if path == root / ".git" or managed in path.parents or root / ".git" in path.parents:
            continue
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


class LifecycleFixture:
    def setUp(self) -> None:
        self.maintenance_environment = mock.patch.dict(
            os.environ,
            {
                "AGENT_SKILLS_EXECUTION_CONTEXT": "",
                "GITHUB_EVENT_NAME": "",
            },
        )
        self.maintenance_environment.start()
        self.temporary = tempfile.TemporaryDirectory()
        self.base = Path(self.temporary.name)
        # Built once for the class and copied for each case: see `kept_release`.
        self.repository = kept_repository(self, self.base)
        self.v1 = kept_version(self, self.base, "core-v1")
        self.v2 = kept_version(self, self.base, "core-v2")

    def tearDown(self) -> None:
        self.temporary.cleanup()
        self.maintenance_environment.stop()
