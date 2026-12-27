from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

from agent_skills.cli import main as lifecycle_cli
from agent_skills import generations
from agent_skills.generations import GenerationError, inspect_adoption_release, inspect_release
from agent_skills.hosts.exposure import HOSTS, _normalized_link
from agent_skills.lifecycle import Lifecycle
from agent_skills.locking import RepositoryLock
from agent_skills.release import verify_release
from agent_skills.validate import canonical_json

from lifecycle_support import (
    LifecycleFixture,
    build_version,
    forge_provenance_failure,
    run_git,
    unrelated_digest,
)
from tests.quiet_git import quieten


class LifecycleTests(LifecycleFixture, unittest.TestCase):
    def _repository_directories(self) -> set[str]:
        return {
            path.relative_to(self.repository).as_posix()
            for path in self.repository.rglob("*")
            if path.is_dir() and self.repository / ".git" not in path.parents
        }

    def _make_active_receipt_legacy(self, lifecycle: Lifecycle) -> None:
        marker = self.repository / ".agent-skills" / "active.json"
        receipt = json.loads(marker.read_text(encoding="utf-8"))
        receipt.pop("exposures")
        receipt.pop("createdDirectories")
        marker.write_text(canonical_json(receipt), encoding="utf-8")
        current = self.repository / ".agent-skills" / "current"
        current.unlink(missing_ok=True)
        for host in HOSTS:
            root = self.repository / host.root
            for skill in ("compound-delivery-kernel", "deliver-work"):
                (root / skill).unlink(missing_ok=True)

    def test_absent_and_current_status_are_stable_json(self) -> None:
        lifecycle = Lifecycle(self.repository)
        absent = lifecycle.status()
        self.assertEqual(absent.to_json(), lifecycle.status().to_json())
        self.assertEqual(
            absent.as_dict(),
            {
                "active": None,
                "blockers": [],
                "exposures": [],
                "journalPhase": None,
                "lifecycle": "absent",
                "recoveryPlan": [],
                "schemaVersion": "agent-skills-status/1",
            },
        )

        result = lifecycle.install(*self.v1, maintainer=True)
        self.assertEqual(result["action"], "install")
        current = lifecycle.status().as_dict()
        self.assertEqual(current["lifecycle"], "current")
        self.assertEqual(current["active"]["releaseId"], "core-v1")
        self.assertEqual(current["blockers"], [])

    def test_legacy_receipt_status_is_readable_and_update_enriches_it(self) -> None:
        lifecycle = Lifecycle(self.repository)
        lifecycle.install(*self.v1, maintainer=True)
        self._make_active_receipt_legacy(lifecycle)

        status = lifecycle.status().as_dict()
        self.assertEqual(status["lifecycle"], "current")
        self.assertEqual(status["exposures"], [])
        lifecycle.update(*self.v2, maintainer=True)
        self.assertEqual(lifecycle.status().as_dict()["active"]["releaseId"], "core-v2")
        self.assertEqual(len(lifecycle.status().as_dict()["exposures"]), 2)

    def test_legacy_receipt_can_rollback_to_retained_verified_bytes(self) -> None:
        lifecycle = Lifecycle(self.repository)
        lifecycle.install(*self.v1, maintainer=True)
        lifecycle.update(*self.v2, maintainer=True)
        self._make_active_receipt_legacy(lifecycle)

        lifecycle.rollback(maintainer=True)
        status = lifecycle.status().as_dict()
        self.assertEqual(status["active"]["releaseId"], "core-v1")
        self.assertEqual(len(status["exposures"]), 2)

    def test_legacy_receipt_can_be_removed_without_host_artifacts(self) -> None:
        lifecycle = Lifecycle(self.repository)
        lifecycle.install(*self.v1, maintainer=True)
        self._make_active_receipt_legacy(lifecycle)

        lifecycle.remove(maintainer=True)
        self.assertEqual(lifecycle.status().as_dict()["lifecycle"], "absent")

    def test_legacy_receipt_can_recover_an_interrupted_update(self) -> None:
        lifecycle = Lifecycle(self.repository)
        lifecycle.install(*self.v1, maintainer=True)
        self._make_active_receipt_legacy(lifecycle)

        def interrupt(phase: str) -> None:
            if phase == "staged":
                raise RuntimeError("stop after legacy journal")

        with self.assertRaisesRegex(RuntimeError, "legacy journal"):
            lifecycle.update(*self.v2, maintainer=True, fault=interrupt)
        self.assertEqual(lifecycle.recover(maintainer=True)["action"], "restore-prior")
        status = lifecycle.status().as_dict()
        self.assertEqual(status["lifecycle"], "current")
        self.assertEqual(status["exposures"], [])

    def test_install_update_no_op_rollback_remove_preserve_dirty_repository(self) -> None:
        lifecycle = Lifecycle(self.repository)
        dirty_tracked = self.repository / "unrelated.txt"
        dirty_untracked = self.repository / "scratch.txt"
        dirty_tracked.write_text("dirty tracked bytes\n", encoding="utf-8")
        dirty_untracked.write_text("dirty untracked bytes\n", encoding="utf-8")
        before = unrelated_digest(self.repository)

        lifecycle.install(*self.v1, maintainer=True)
        active = json.loads(
            (self.repository / ".agent-skills" / "active.json").read_text(encoding="utf-8")
        )
        installed_body = (
            self.repository
            / ".agent-skills"
            / "generations"
            / active["generation"]
            / "skills"
            / "compound-delivery-kernel"
            / "SKILL.md"
        ).read_bytes()
        self.assertEqual(lifecycle.install(*self.v1, maintainer=True)["action"], "no-op")

        def interrupt(phase: str) -> None:
            if phase == "generation-ready":
                raise RuntimeError("interrupted update")

        with self.assertRaisesRegex(RuntimeError, "interrupted update"):
            lifecycle.update(*self.v2, maintainer=True, fault=interrupt)
        self.assertEqual(unrelated_digest(self.repository), before)
        self.assertEqual(lifecycle.recover(maintainer=True)["action"], "restore-prior")
        self.assertEqual(unrelated_digest(self.repository), before)

        lifecycle.update(*self.v2, maintainer=True)
        self.assertEqual(lifecycle.status().as_dict()["active"]["releaseId"], "core-v2")
        self.v1[0].unlink()
        self.v1[1].unlink()
        lifecycle.rollback(maintainer=True)
        self.assertEqual(lifecycle.status().as_dict()["active"]["releaseId"], "core-v1")
        rolled_back = json.loads(
            (self.repository / ".agent-skills" / "active.json").read_text(encoding="utf-8")
        )
        rolled_back_body = (
            self.repository
            / ".agent-skills"
            / "generations"
            / rolled_back["generation"]
            / "skills"
            / "compound-delivery-kernel"
            / "SKILL.md"
        ).read_bytes()
        self.assertEqual(rolled_back_body, installed_body)
        generations = list((self.repository / ".agent-skills" / "generations").iterdir())
        self.assertEqual(len(generations), 2)
        lifecycle.remove(maintainer=True)
        self.assertEqual(lifecycle.status().as_dict()["lifecycle"], "absent")
        self.assertFalse((self.repository / ".agent-skills" / ".gitattributes").exists())
        self.assertEqual(unrelated_digest(self.repository), before)
        self.assertEqual(dirty_tracked.read_text(encoding="utf-8"), "dirty tracked bytes\n")
        self.assertEqual(dirty_untracked.read_text(encoding="utf-8"), "dirty untracked bytes\n")

    def test_fresh_install_remove_from_installed_generation_restores_directory_layout(self) -> None:
        lifecycle = Lifecycle(self.repository)
        before_directories = self._repository_directories()
        before_unrelated = unrelated_digest(self.repository)

        lifecycle.install(*self.v1, maintainer=True)
        receipt = json.loads(
            (self.repository / ".agent-skills" / "active.json").read_text(
                encoding="utf-8"
            )
        )
        created_directories = receipt["createdDirectories"]
        lifecycle.update(*self.v2, maintainer=True)
        self.assertEqual(
            json.loads(
                (self.repository / ".agent-skills" / "active.json").read_text(
                    encoding="utf-8"
                )
            )["createdDirectories"],
            created_directories,
        )
        lifecycle.rollback(maintainer=True)
        self.assertEqual(
            json.loads(
                (self.repository / ".agent-skills" / "active.json").read_text(
                    encoding="utf-8"
                )
            )["createdDirectories"],
            created_directories,
        )
        self.v1[0].unlink()
        self.v1[1].unlink()

        if os.name == "nt":
            environment = {**os.environ, "PYTHONPATH": ".agent-skills/current"}
            command = [
                sys.executable,
                "-B",
                "-m",
                "agent_skills.cli",
                "--root",
                ".",
                "remove",
                "--maintenance",
            ]
        else:
            environment = None
            command = [
                "sh",
                "-c",
                "PYTHONPATH=.agent-skills/current python3 -B -m agent_skills.cli "
                "--root . remove --maintenance",
            ]
        result = subprocess.run(
            command,
            cwd=self.repository,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )

        self.assertEqual(json.loads(result.stdout)["status"]["lifecycle"], "absent")
        self.assertEqual(self._repository_directories(), before_directories)
        self.assertEqual(unrelated_digest(self.repository), before_unrelated)

    def test_remove_preserves_content_added_to_a_created_directory(self) -> None:
        lifecycle = Lifecycle(self.repository)
        lifecycle.install(*self.v1, maintainer=True)
        local_file = self.repository / ".claude" / "local.json"
        local_file.write_text('{"existing": true}\n', encoding="utf-8")

        lifecycle.remove(maintainer=True)

        self.assertEqual(local_file.read_text(encoding="utf-8"), '{"existing": true}\n')
        self.assertTrue(self.repository.joinpath(".claude").is_dir())

    def test_directory_pruning_never_follows_a_replaced_parent_symlink(self) -> None:
        lifecycle = Lifecycle(self.repository)
        lifecycle.install(*self.v1, maintainer=True)
        receipt = json.loads(
            (self.repository / ".agent-skills" / "active.json").read_text(
                encoding="utf-8"
            )
        )
        claude_root = self.repository / ".claude"
        for projection in (claude_root / "skills").iterdir():
            projection.unlink()
        (claude_root / "skills").rmdir()
        claude_root.rmdir()
        outside = self.base / "outside"
        outside.joinpath("skills").mkdir(parents=True)
        claude_root.symlink_to(outside, target_is_directory=True)

        with self.assertRaisesRegex(ValueError, "lifecycle-created directory"):
            lifecycle._prune_created_directories(receipt)
        with mock.patch.object(os, "supports_dir_fd", set()):
            with self.assertRaisesRegex(ValueError, "became a symlink"):
                lifecycle._prune_created_directories(receipt)

        self.assertTrue(outside.joinpath("skills").is_dir())

    def test_remove_preserves_discovery_directories_that_predated_install(self) -> None:
        local_skill = self.repository / ".agents" / "skills" / "local-workflow"
        local_skill.mkdir(parents=True)
        (local_skill / "SKILL.md").write_text("local workflow\n", encoding="utf-8")
        self.repository.joinpath(".claude").mkdir()
        self.repository.joinpath(".claude", "launch.json").write_text(
            '{"existing": true}\n',
            encoding="utf-8",
        )
        self.repository.joinpath(".agent-skills").mkdir()
        before_directories = self._repository_directories()
        before_unrelated = unrelated_digest(self.repository)

        lifecycle = Lifecycle(self.repository)
        lifecycle.install(*self.v1, maintainer=True)
        receipt = json.loads(
            (self.repository / ".agent-skills" / "active.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(
            receipt["createdDirectories"],
            [".agent-skills/generations", ".claude/skills"],
        )

        lifecycle.remove(maintainer=True)

        self.assertEqual(self._repository_directories(), before_directories)
        self.assertEqual(unrelated_digest(self.repository), before_unrelated)
        self.assertEqual(
            (local_skill / "SKILL.md").read_text(encoding="utf-8"),
            "local workflow\n",
        )

    def test_fresh_install_rollback_points_to_remove(self) -> None:
        lifecycle = Lifecycle(self.repository)
        lifecycle.install(*self.v1, maintainer=True)

        with self.assertRaisesRegex(
            ValueError,
            r"rollback-unavailable: .*use remove --maintenance to return to absent",
        ):
            lifecycle.rollback(maintainer=True)

    def test_invalid_or_missing_release_never_changes_active_version(self) -> None:
        lifecycle = Lifecycle(self.repository)
        lifecycle.install(*self.v1, maintainer=True)
        before = (self.repository / ".agent-skills" / "active.json").read_bytes()
        self.v2[0].write_bytes(self.v2[0].read_bytes() + b"tampered")
        with self.assertRaisesRegex(ValueError, "release.archive_checksum"):
            lifecycle.update(*self.v2, maintainer=True)
        self.assertEqual((self.repository / ".agent-skills" / "active.json").read_bytes(), before)

        missing = self.base / "missing.zip"
        with self.assertRaisesRegex(ValueError, "source-unavailable"):
            lifecycle.update(missing, self.v2[1], maintainer=True)
        self.assertEqual(lifecycle.status().as_dict()["active"]["releaseId"], "core-v1")

    def test_receipt_uses_the_metadata_bytes_that_verification_authenticated(self) -> None:
        lifecycle = Lifecycle(self.repository)
        archive, metadata = self.v1
        verified_metadata = metadata.read_bytes()
        replacement_metadata = verified_metadata + b"\n"
        expected_digest = hashlib.sha256(verified_metadata).hexdigest()

        def verify_then_replace(*args: object, **kwargs: object):
            result = verify_release(*args, **kwargs)
            metadata.write_bytes(replacement_metadata)
            return result

        operations = (
            ("inspection", lambda: inspect_release(archive, metadata)),
            (
                "staging",
                lambda: lifecycle.store.stage(
                    archive,
                    metadata,
                    "a" * 32,
                )[0],
            ),
        )
        for name, operation in operations:
            with self.subTest(operation=name):
                # An inspection this process made earlier of the same bytes would answer without verifying.
                generations._INSPECTED.clear()
                metadata.write_bytes(verified_metadata)
                with mock.patch(
                    "agent_skills.generations.verify_release",
                    side_effect=verify_then_replace,
                ) as verify:
                    version = operation()
                self.assertEqual(verify.call_count, 1)
                self.assertEqual(
                    version["release"]["metadataSha256"],
                    expected_digest,
                )

    def test_provenance_failure_never_changes_active_version(self) -> None:
        lifecycle = Lifecycle(self.repository)
        lifecycle.install(*self.v1, maintainer=True)
        before = (self.repository / ".agent-skills" / "active.json").read_bytes()
        forge_provenance_failure(*self.v2)

        with self.assertRaisesRegex(ValueError, "release.standalone_validation"):
            lifecycle.update(*self.v2, maintainer=True)
        self.assertEqual((self.repository / ".agent-skills" / "active.json").read_bytes(), before)
        self.assertEqual(lifecycle.status().as_dict()["active"]["releaseId"], "core-v1")

    def test_tracked_installation_survives_clean_clone_without_journal(self) -> None:
        lifecycle = Lifecycle(self.repository)
        lifecycle.install(*self.v1, maintainer=True)
        run_git(
            self.repository,
            "add",
            ".agent-skills",
            ".agents/skills",
            ".claude/skills",
        )
        run_git(self.repository, "commit", "-qm", "track skill generation")

        clone = self.base / "clone"
        subprocess.run(
            [
                "git",
                "-c",
                "core.autocrlf=true",
                "clone",
                "-q",
                str(self.repository),
                str(clone),
            ],
            check=True,
        )
        quieten(clone)
        cloned_status = Lifecycle(clone).status().as_dict()
        self.assertEqual(cloned_status["lifecycle"], "current")
        self.assertEqual(cloned_status["active"]["releaseId"], "core-v1")
        for host in HOSTS:
            target = "../../.agent-skills/current/skills/deliver-work"
            self.assertEqual(
                _normalized_link(os.readlink(clone / host.root / "deliver-work")),
                target,
            )
            self.assertEqual(
                run_git(
                    clone,
                    "show",
                    f"HEAD:{(host.root / 'deliver-work').as_posix()}",
                ),
                target,
            )
        self.assertTrue(
            _normalized_link(
                os.readlink(clone / ".agent-skills" / "current")
            ).startswith(
                "generations/"
            )
        )
        self.assertFalse((clone / ".git" / "agent-skills" / "journal.json").exists())

    def test_diverged_managed_checkout_attributes_is_an_external_transition(self) -> None:
        lifecycle = Lifecycle(self.repository)
        lifecycle.install(*self.v1, maintainer=True)
        attributes = self.repository / ".agent-skills" / ".gitattributes"
        attributes.write_text("* text\n", encoding="utf-8")

        status = lifecycle.status().as_dict()
        self.assertEqual(status["lifecycle"], "externally-transitioned")
        self.assertIn("local-divergence", status["blockers"])

    def test_plan_and_diff_are_read_only_and_deterministic(self) -> None:
        lifecycle = Lifecycle(self.repository)
        install_plan = lifecycle.plan(*self.v1)
        self.assertEqual(install_plan, lifecycle.plan(*self.v1))
        self.assertEqual(install_plan["action"], "install")
        self.assertFalse((self.repository / ".agent-skills").exists())

        lifecycle.install(*self.v1, maintainer=True)
        self.assertEqual(lifecycle.plan(*self.v1)["action"], "no-op")
        update_plan = lifecycle.plan(*self.v2)
        self.assertEqual(update_plan["action"], "update")
        self.assertEqual(update_plan["target"]["releaseId"], "core-v2")
        self.assertEqual(lifecycle.diff(*self.v2), lifecycle.diff(*self.v2))

    def test_local_generation_divergence_blocks_destructive_operations(self) -> None:
        lifecycle = Lifecycle(self.repository)
        lifecycle.install(*self.v1, maintainer=True)
        marker = json.loads(
            (self.repository / ".agent-skills" / "active.json").read_text(encoding="utf-8")
        )
        generation = self.repository / ".agent-skills" / "generations" / marker["generation"]
        body = generation / "skills" / "compound-delivery-kernel" / "SKILL.md"
        body.write_text(body.read_text(encoding="utf-8") + "\nlocal edit\n", encoding="utf-8")

        status = lifecycle.status().as_dict()
        self.assertEqual(status["lifecycle"], "externally-transitioned")
        self.assertIn("local-divergence", status["blockers"])
        with self.assertRaisesRegex(ValueError, "local-divergence"):
            lifecycle.remove(maintainer=True)

    def test_python_bytecode_divergence_names_remediation_and_blocks_update(self) -> None:
        lifecycle = Lifecycle(self.repository)
        lifecycle.install(*self.v1, maintainer=True)
        receipt = json.loads(
            (self.repository / ".agent-skills" / "active.json").read_text(encoding="utf-8")
        )
        bytecode = (
            self.repository
            / ".agent-skills"
            / "generations"
            / receipt["generation"]
            / "agent_skills"
            / "__pycache__"
            / "lifecycle.cpython-311.pyc"
        )
        bytecode.parent.mkdir()
        bytecode.write_bytes(b"planted bytecode")

        status = lifecycle.status().as_dict()
        self.assertEqual(status["lifecycle"], "externally-transitioned")
        self.assertEqual(status["blockers"], ["local-bytecode-divergence"])
        self.assertEqual(status["recoveryPlan"], ["remove-python-bytecode"])
        with self.assertRaisesRegex(ValueError, "^local-bytecode-divergence:"):
            lifecycle.update(*self.v2, maintainer=True)

        managed_source = bytecode.parents[1] / "lifecycle.py"
        original_source = managed_source.read_bytes()
        managed_source.write_bytes(original_source + b"\n# mixed divergence\n")
        mixed_status = lifecycle.status().as_dict()
        self.assertEqual(mixed_status["blockers"], ["local-divergence"])
        self.assertEqual(mixed_status["recoveryPlan"], ["review-managed-diff"])
        managed_source.write_bytes(original_source)

        bytecode.unlink()
        bytecode.parent.rmdir()
        self.assertEqual(lifecycle.status().as_dict()["lifecycle"], "current")
        self.assertEqual(lifecycle.update(*self.v2, maintainer=True)["action"], "update")

    def test_python_bytecode_during_interrupted_update_keeps_named_blocker(self) -> None:
        lifecycle = Lifecycle(self.repository)
        lifecycle.install(*self.v1, maintainer=True)

        def interrupt(phase: str) -> None:
            if phase == "marker-committed":
                raise RuntimeError("stop before update cleanup")

        with self.assertRaisesRegex(RuntimeError, "stop before update cleanup"):
            lifecycle.update(*self.v2, maintainer=True, fault=interrupt)
        receipt = json.loads(
            (self.repository / ".agent-skills" / "active.json").read_text(encoding="utf-8")
        )
        bytecode = (
            self.repository
            / ".agent-skills"
            / "generations"
            / receipt["generation"]
            / "agent_skills"
            / "__pycache__"
            / "lifecycle.cpython-311.pyc"
        )
        bytecode.parent.mkdir()
        bytecode.write_bytes(b"planted bytecode")

        status = lifecycle.status().as_dict()
        self.assertEqual(status["journalPhase"], "marker-committed")
        self.assertEqual(status["blockers"], ["local-bytecode-divergence"])
        self.assertEqual(status["recoveryPlan"], ["remove-python-bytecode"])
        with self.assertRaisesRegex(ValueError, "^local-bytecode-divergence:"):
            lifecycle.update(*self.v2, maintainer=True)

    def test_non_bytecode_extra_remains_generic_local_divergence(self) -> None:
        lifecycle = Lifecycle(self.repository)
        lifecycle.install(*self.v1, maintainer=True)
        receipt = json.loads(
            (self.repository / ".agent-skills" / "active.json").read_text(encoding="utf-8")
        )
        generation = (
            self.repository
            / ".agent-skills"
            / "generations"
            / receipt["generation"]
        )
        (generation / "unexpected.txt").write_text("extra\n", encoding="utf-8")

        status = lifecycle.status().as_dict()
        self.assertEqual(status["blockers"], ["local-divergence"])
        self.assertEqual(status["recoveryPlan"], ["review-managed-diff"])
        with self.assertRaisesRegex(ValueError, "^local-divergence:"):
            lifecycle.update(*self.v2, maintainer=True)

    def test_python_bytecode_classification_requires_only_valid_cache_paths(self) -> None:
        lifecycle = Lifecycle(self.repository)
        lifecycle.install(*self.v1, maintainer=True)
        receipt = json.loads(
            (self.repository / ".agent-skills" / "active.json").read_text(encoding="utf-8")
        )
        generation = (
            self.repository
            / ".agent-skills"
            / "generations"
            / receipt["generation"]
        )
        scenarios = (
            (
                "alternate valid cache path",
                ("agent_skills/__pycache__/provider.cpython-314.opt-1.pyc",),
                "local-bytecode-divergence",
                "remove-python-bytecode",
            ),
            (
                "bytecode mixed with ordinary extra",
                (
                    "agent_skills/__pycache__/provider.cpython-314.pyc",
                    "unexpected.txt",
                ),
                "local-divergence",
                "review-managed-diff",
            ),
            (
                "pyc outside cache directory",
                ("agent_skills/provider.pyc",),
                "local-divergence",
                "review-managed-diff",
            ),
            (
                "non-pyc inside cache directory",
                ("agent_skills/__pycache__/provider.txt",),
                "local-divergence",
                "review-managed-diff",
            ),
        )

        for name, relative_paths, blocker, recovery in scenarios:
            with self.subTest(name=name):
                planted = [generation / relative for relative in relative_paths]
                for path in planted:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b"planted divergence")
                try:
                    status = lifecycle.status().as_dict()
                    self.assertEqual(status["blockers"], [blocker])
                    self.assertEqual(status["recoveryPlan"], [recovery])
                    with self.assertRaisesRegex(ValueError, f"^{blocker}:"):
                        lifecycle.update(*self.v2, maintainer=True)
                finally:
                    for path in planted:
                        path.unlink()
                    cache = generation / "agent_skills" / "__pycache__"
                    if cache.exists():
                        cache.rmdir()

    def test_mutation_requires_explicit_maintenance_authority(self) -> None:
        lifecycle = Lifecycle(self.repository)
        with self.assertRaisesRegex(ValueError, "maintainer"):
            lifecycle.install(*self.v1)

    def test_mutation_authority_rejects_candidate_provider_and_pull_request_contexts(self) -> None:
        lifecycle = Lifecycle(self.repository)
        for context in ("candidate", "provider"):
            with self.subTest(context=context):
                with self.assertRaisesRegex(ValueError, "context-unsupported"):
                    lifecycle.install(
                        *self.v1,
                        maintainer=True,
                        context=context,
                    )
        self.assertEqual(lifecycle.status().as_dict()["lifecycle"], "absent")

        output = StringIO()
        with mock.patch.dict(os.environ, {"GITHUB_EVENT_NAME": "pull_request"}):
            with redirect_stdout(output):
                result = lifecycle_cli(
                    [
                        "--root",
                        str(self.repository),
                        "install",
                        "--archive",
                        str(self.v1[0]),
                        "--metadata",
                        str(self.v1[1]),
                        "--maintenance",
                    ]
                )
        self.assertEqual(result, 1)
        self.assertEqual(json.loads(output.getvalue())["error"]["code"], "context-unsupported")
        self.assertEqual(lifecycle.status().as_dict()["lifecycle"], "absent")

    def test_concurrent_mutation_reports_stable_lock_blocker(self) -> None:
        lifecycle = Lifecycle(self.repository)
        lifecycle.install(*self.v1, maintainer=True)
        with RepositoryLock(lifecycle.lock_path):
            with self.assertRaisesRegex(ValueError, "lock-busy"):
                lifecycle.update(*self.v2, maintainer=True)
        self.assertEqual(lifecycle.status().as_dict()["active"]["releaseId"], "core-v1")

    def test_stale_recovery_never_deletes_a_replacement_live_lock(self) -> None:
        lifecycle = Lifecycle(self.repository)
        subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import os, sys; "
                    "from pathlib import Path; "
                    "from agent_skills.locking import RepositoryLock; "
                    "lock = RepositoryLock(Path(sys.argv[1])); "
                    "lock.__enter__(); "
                    "os._exit(0)"
                ),
                str(lifecycle.lock_path),
            ],
            cwd=Path(__file__).resolve().parents[1],
            check=True,
        )
        self.assertTrue(lifecycle.lock_path.exists())

        real_unlink = Path.unlink
        replacement: RepositoryLock | None = None

        def replace_before_delete(
            target: Path,
            *args: object,
            **kwargs: object,
        ) -> None:
            nonlocal replacement
            real_unlink(target, *args, **kwargs)
            replacement = RepositoryLock(target)
            replacement.__enter__()
            real_unlink(target, *args, **kwargs)

        try:
            with (
                mock.patch(
                    "agent_skills.locking.os.kill",
                    side_effect=ProcessLookupError,
                ),
                mock.patch.object(Path, "unlink", new=replace_before_delete),
            ):
                RepositoryLock.break_stale(lifecycle.lock_path)

            if replacement is None:
                replacement = RepositoryLock(lifecycle.lock_path)
                replacement.__enter__()
            self.assertTrue(lifecycle.lock_path.exists())
            with self.assertRaisesRegex(ValueError, "lock-busy"):
                RepositoryLock.break_stale(lifecycle.lock_path)
            with self.assertRaisesRegex(ValueError, "lock-busy"):
                with RepositoryLock(lifecycle.lock_path):
                    pass
        finally:
            if replacement is not None:
                replacement.__exit__(None, None, None)

    def test_managed_root_symlink_cannot_redirect_writes_or_deletion(self) -> None:
        outside = self.base / "outside"
        outside.mkdir()
        sentinel = outside / "sentinel.txt"
        sentinel.write_text("preserve\n", encoding="utf-8")
        os.symlink(outside, self.repository / ".agent-skills", target_is_directory=True)
        lifecycle = Lifecycle(self.repository)

        status = lifecycle.status().as_dict()
        self.assertEqual(status["lifecycle"], "externally-transitioned")
        self.assertIn("local-divergence", status["blockers"])
        with self.assertRaisesRegex(ValueError, "local-divergence"):
            lifecycle.install(*self.v1, maintainer=True)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "preserve\n")
        self.assertFalse((outside / "active.json").exists())

    @unittest.skipUnless(
        os.open in os.supports_dir_fd and os.rename in os.supports_dir_fd,
        "directory-descriptor replacement is not supported on this host",
    )
    def test_active_marker_parent_swap_cannot_redirect_external_write(self) -> None:
        outside = self.base / "external-managed-root"
        outside.mkdir()
        sentinel = outside / "sentinel.txt"
        sentinel.write_text("preserve\n", encoding="utf-8")
        detached = self.repository / ".agent-skills-detached"
        original_open = os.open
        managed_opens = 0
        swapped = False

        def swapping_open(path: object, flags: int, *args: object, **kwargs: object) -> int:
            nonlocal managed_opens, swapped
            descriptor = original_open(path, flags, *args, **kwargs)
            if path == ".agent-skills" and kwargs.get("dir_fd") is not None:
                managed_opens += 1
            if managed_opens == 2 and not swapped:
                os.rename(self.repository / ".agent-skills", detached)
                os.symlink(outside, self.repository / ".agent-skills", target_is_directory=True)
                swapped = True
            return descriptor

        lifecycle = Lifecycle(self.repository)
        with mock.patch("agent_skills.fs.os.open", side_effect=swapping_open):
            with self.assertRaisesRegex(ValueError, "local-divergence"):
                lifecycle.install(*self.v1, maintainer=True)
        self.assertTrue(swapped)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "preserve\n")
        self.assertFalse((outside / "active.json").exists())

    def test_third_update_reclaims_only_the_unreferenced_verified_generation(self) -> None:
        lifecycle = Lifecycle(self.repository)
        lifecycle.install(*self.v1, maintainer=True)
        lifecycle.update(*self.v2, maintainer=True)
        v3 = build_version(self.base, "core-v3")
        lifecycle.update(*v3, maintainer=True)

        active = json.loads(
            (self.repository / ".agent-skills" / "active.json").read_text(encoding="utf-8")
        )
        retained = {path.name for path in lifecycle.store.generations_root.iterdir()}
        self.assertEqual(
            retained,
            {active["generation"], active["previous"]["generation"]},
        )
        self.assertEqual(active["release"]["releaseId"], "core-v3")
        self.assertEqual(active["previous"]["release"]["releaseId"], "core-v2")



class InspectionCacheTests(LifecycleFixture, unittest.TestCase):
    """An inspection extracts a release once per content in a process: keyed on the bytes it read, never on a path."""

    def setUp(self) -> None:
        super().setUp()
        generations._INSPECTED.clear()
        self.addCleanup(generations._INSPECTED.clear)
        # One path pair, whose bytes the rows replace between two inspections.
        self.archive = self.base / "release.zip"
        self.metadata = self.base / "release.json"
        self.put(self.v1)

    def put(self, version: tuple[Path, Path], *, archive: bool = True, metadata: bool = True) -> None:
        if archive:
            self.archive.write_bytes(version[0].read_bytes())
        if metadata:
            self.metadata.write_bytes(version[1].read_bytes())

    def counted(self, side_effect=None):
        """verify_release, counted, run for real unless a side effect is given."""
        return mock.patch("agent_skills.generations.verify_release", side_effect=side_effect or verify_release)

    def test_the_same_bytes_are_verified_once_and_each_caller_gets_its_own_copy(self) -> None:
        first = inspect_release(self.archive, self.metadata)
        first["files"].clear()
        with self.counted() as verify:
            again = inspect_release(self.archive, self.metadata)
            adopted = inspect_adoption_release(self.archive, self.metadata, "compound-delivery-kernel")
        self.assertEqual(verify.call_count, 0)
        self.assertTrue(again["files"], "a caller's change never reaches the cache")
        self.assertEqual(again, adopted)
        self.assertEqual(again, inspect_release(*self.v1))
        # Nor does a change to what a cache hit returned.
        again["files"].clear()
        self.assertTrue(inspect_release(self.archive, self.metadata)["files"])

    def test_replacing_the_archive_at_one_path_is_refused_or_read_as_the_new_release(self) -> None:
        first = inspect_release(self.archive, self.metadata)
        self.put(self.v2, metadata=False)
        with self.counted() as verify, self.assertRaisesRegex(ValueError, "release.archive_checksum"):
            inspect_release(self.archive, self.metadata)
        self.assertEqual(verify.call_count, 1)
        self.put(self.v2, archive=False)
        second = inspect_release(self.archive, self.metadata)
        self.assertEqual(second["release"]["releaseId"], "core-v2")
        self.assertNotEqual(second["generation"], first["generation"])

    def test_replacing_the_metadata_at_one_path_is_refused_or_read_as_the_new_release(self) -> None:
        inspect_release(self.archive, self.metadata)
        self.put(self.v2, archive=False)
        with self.counted() as verify, self.assertRaisesRegex(ValueError, "release.archive_checksum"):
            inspect_release(self.archive, self.metadata)
        self.assertEqual(verify.call_count, 1)
        # The same release's metadata, other bytes: verified again, and recorded with the bytes it now has.
        changed = self.v1[1].read_bytes() + b"\n"
        self.metadata.write_bytes(changed)
        with self.counted() as verify:
            version = inspect_release(self.archive, self.metadata)
        self.assertEqual(verify.call_count, 1)
        self.assertEqual(version["release"]["metadataSha256"], hashlib.sha256(changed).hexdigest())

    def test_nothing_is_cached_across_a_verification_failure(self) -> None:
        self.archive.write_bytes(self.v1[0].read_bytes() + b"tampered")
        for _ in range(2):
            with self.counted() as verify, self.assertRaisesRegex(ValueError, "release.archive_checksum"):
                inspect_release(self.archive, self.metadata)
            self.assertEqual(verify.call_count, 1)
        self.assertEqual(len(generations._INSPECTED), 0)

    def test_an_extraction_altered_on_disk_is_not_trusted(self) -> None:
        def verify_then_alter(archive: Path, metadata: Path, *, extract_to: Path):
            verified = verify_release(archive, metadata, extract_to=extract_to)
            (extract_to / "catalog.json").write_bytes(b"{}\n")
            return verified

        with self.counted(verify_then_alter), self.assertRaisesRegex(GenerationError, "differs from its archive"):
            inspect_release(self.archive, self.metadata)
        self.assertEqual(len(generations._INSPECTED), 0)
        with self.counted() as verify:
            version = inspect_release(self.archive, self.metadata)
        self.assertEqual(verify.call_count, 1)
        self.assertEqual(version, inspect_release(*self.v1))

    def test_a_release_replaced_while_it_is_inspected_is_refused(self) -> None:
        def replace_then_verify(archive: Path, metadata: Path, *, extract_to: Path):
            self.put(self.v2)
            return verify_release(archive, metadata, extract_to=extract_to)

        with self.counted(replace_then_verify), self.assertRaisesRegex(GenerationError, "source-changed"):
            inspect_release(self.archive, self.metadata)
        self.assertEqual(len(generations._INSPECTED), 0)
        self.assertEqual(inspect_release(self.archive, self.metadata)["release"]["releaseId"], "core-v2")

    def test_metadata_replaced_while_it_is_inspected_is_refused(self) -> None:
        # The same archive with other valid metadata bytes: only the metadata half of the check can refuse it.
        changed = self.v1[1].read_bytes() + b"\n"

        def replace_metadata_then_verify(archive: Path, metadata: Path, *, extract_to: Path):
            self.metadata.write_bytes(changed)
            return verify_release(archive, metadata, extract_to=extract_to)

        with self.counted(replace_metadata_then_verify), self.assertRaisesRegex(GenerationError, "source-changed"):
            inspect_release(self.archive, self.metadata)
        self.assertEqual(len(generations._INSPECTED), 0)

    def test_an_entry_used_again_outlives_a_newer_one(self) -> None:
        core_v3 = build_version(self.base, "core-v3")
        with mock.patch.object(generations, "INSPECTED_LIMIT", 2):
            inspect_release(*self.v1)
            inspect_release(*self.v2)
            inspect_release(*self.v1)
            inspect_release(*core_v3)
            with self.counted() as verify:
                inspect_release(*self.v1)
            self.assertEqual(verify.call_count, 0, "the entry used last is kept")
            with self.counted() as verify:
                inspect_release(*self.v2)
            self.assertEqual(verify.call_count, 1, "the entry used least recently went first")

    def test_the_cache_keeps_only_its_newest_entries(self) -> None:
        with mock.patch.object(generations, "INSPECTED_LIMIT", 1):
            inspect_release(*self.v1)
            inspect_release(*self.v2)
            self.assertEqual(len(generations._INSPECTED), 1)
            with self.counted() as verify:
                inspect_release(*self.v1)
            self.assertEqual(verify.call_count, 1)


class ReportShapeTests(LifecycleFixture, unittest.TestCase):
    """The members of each report and record, pinned so that a change to any of them is deliberate."""

    def test_the_journal_phases_in_order(self) -> None:
        from agent_skills.journal import JOURNAL_PHASES
        from agent_skills.lifecycle import ACTIVATION_BOUNDARIES

        self.assertEqual(
            JOURNAL_PHASES,
            ("staged", "generation-ready", "exposing-codex", "exposing-claude-code", "exposing-claude-code-hooks",
             "exposure-switched", "verifying", "marker-committed", "cleanup"),
        )
        self.assertEqual(
            ACTIVATION_BOUNDARIES,
            ("staged", "generation-ready", "exposing-codex", "exposing-claude-code", "exposing-claude-code-hooks",
             "verifying", "marker-published", "marker-committed", "cleanup"),
        )

    def test_each_plan_action_has_the_same_members(self) -> None:
        lifecycle = Lifecycle(self.repository)
        members = ["action", "blockers", "current", "hooks", "schemaVersion", "target"]
        no_hooks = {"added": [], "removed": []}
        target = ["archiveSha256", "generation", "profile", "releaseId"]
        install = lifecycle.plan(*self.v1)
        self.assertEqual(sorted(install), members)
        self.assertEqual((install["action"], install["blockers"], install["current"]), ("install", [], None))
        self.assertEqual(install["schemaVersion"], "agent-skills-plan/1")
        self.assertEqual(sorted(install["target"]), target)
        self.assertEqual(install["hooks"], no_hooks)

        lifecycle.install(*self.v1, maintainer=True)
        for archive, action in ((self.v1, "no-op"), (self.v2, "update")):
            with self.subTest(action=action):
                plan = lifecycle.plan(*archive)
                self.assertEqual(sorted(plan), members)
                self.assertEqual(plan["action"], action)
                self.assertEqual(sorted(plan["current"]), target)
                self.assertEqual(sorted(plan["target"]), target)
                self.assertEqual(plan["hooks"], no_hooks)

        (self.repository / ".agent-skills" / "current").unlink()
        blocked = lifecycle.plan(*self.v2)
        self.assertEqual(sorted(blocked), members)
        self.assertEqual((blocked["action"], blocked["target"]), ("blocked", None))
        self.assertEqual(blocked["blockers"], ["exposure-conflict"])
        self.assertEqual(blocked["hooks"], no_hooks)

    def test_diff_has_its_members(self) -> None:
        lifecycle = Lifecycle(self.repository)
        install = lifecycle.diff(*self.v1)
        self.assertEqual(sorted(install), ["added", "changed", "hooks", "removed", "schemaVersion"])
        self.assertEqual(install["hooks"], {"added": [], "removed": []})
        self.assertEqual(install["schemaVersion"], "agent-skills-diff/1")
        self.assertEqual((install["changed"], install["removed"]), ([], []))
        self.assertIn("skills/deliver-work/SKILL.md", install["added"])
        lifecycle.install(*self.v1, maintainer=True)
        same = lifecycle.diff(*self.v2)
        self.assertEqual(sorted(same), ["added", "changed", "hooks", "removed", "schemaVersion"])


class KeptBuildRestoreTests(LifecycleFixture, unittest.TestCase):
    """The fixture's releases and repository are built once for the class and copied for each case: a case that breaks
    them, in whatever order the cases run, leaves the next case the ones built."""

    def built(self) -> tuple[str, str, str, str, list]:
        """The digests of the case's two releases, its repository's head and its working tree, and what identifies each
        kept build's files on disk: a build that ran again writes them anew."""
        kept = type(self).kept_lifecycle_builds
        files = sorted(path for name, folder in kept.items() if name for path in folder.rglob("*") if path.is_file()
                       and ".git" not in path.relative_to(folder).parts)
        return (
            hashlib.sha256(self.v1[0].read_bytes() + self.v1[1].read_bytes()).hexdigest(),
            hashlib.sha256(self.v2[0].read_bytes() + self.v2[1].read_bytes()).hexdigest(),
            run_git(self.repository, "rev-parse", "HEAD"),
            unrelated_digest(self.repository),
            [(str(path), path.stat().st_ino, path.stat().st_mtime_ns) for path in files],
        )

    def assert_as_built(self) -> None:
        kept = type(self).__dict__.get("kept_lifecycle_builds")
        self.assertIsNotNone(kept, "the class keeps its builds")
        # One folder for the builds, and one build each for the repository and the two releases.
        self.assertEqual(sorted(name for name in kept if name), sorted([
            "repository", repr(("release", "core-v1", "core")), repr(("release", "core-v2", "core"))]))
        first = type(self).__dict__.get("first_built")
        if first is None:
            type(self).first_built = self.built()
            self.addClassCleanup(delattr, type(self), "first_built")
        else:
            self.assertEqual(self.built(), first)
        self.assertEqual(run_git(self.repository, "status", "--porcelain"), "")
        self.assertEqual(run_git(self.repository, "rev-list", "--count", "HEAD"), "1")
        verify_release(*self.v1)
        verify_release(*self.v2)

    def test_a_case_that_breaks_its_releases_leaves_the_next_the_built_ones(self) -> None:
        self.assert_as_built()
        forge_provenance_failure(*self.v1)
        self.v2[0].write_bytes(b"not a release")
        self.v2[1].unlink()
        broken = hashlib.sha256(self.v1[0].read_bytes() + self.v1[1].read_bytes()).hexdigest()
        self.assertNotEqual(broken, type(self).first_built[0])
        self.assertFalse(self.v2[1].exists())

    def test_a_case_that_changes_its_repository_leaves_the_next_the_built_one(self) -> None:
        self.assert_as_built()
        (self.repository / "planted.txt").write_text("planted by a case\n", encoding="utf-8")
        run_git(self.repository, "add", ".")
        run_git(self.repository, "commit", "-qm", "planted")
        (self.repository / "untracked.txt").write_text("left behind\n", encoding="utf-8")
        Lifecycle(self.repository).install(*self.v1, maintainer=True)
        self.assertNotEqual(self.built()[2], type(self).first_built[2])

    def test_a_case_that_removes_its_folder_leaves_the_next_the_built_one(self) -> None:
        self.assert_as_built()
        shutil.rmtree(self.repository)
        self.v1[0].unlink()
        self.assertFalse(self.repository.exists())

    def test_the_class_cleanup_removes_what_the_class_kept(self) -> None:
        kept = []

        class Throwaway(LifecycleFixture, unittest.TestCase):
            def test_kept(case) -> None:
                kept.append(type(case).kept_lifecycle_builds[""])
                case.assertTrue(kept[0].is_dir())

        result = unittest.TestResult()
        unittest.TestSuite([Throwaway("test_kept")]).run(result)
        self.assertTrue(result.wasSuccessful(), result.errors + result.failures)
        self.assertEqual(len(kept), 1)
        self.assertFalse(kept[0].exists())
        self.assertNotIn("kept_lifecycle_builds", Throwaway.__dict__)


if __name__ == "__main__":
    unittest.main()
