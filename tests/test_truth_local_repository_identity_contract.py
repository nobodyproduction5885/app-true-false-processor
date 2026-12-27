from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

from true_false_processor.cli import main
from true_false_processor.truth_bindings import (
    TruthBinding,
    TruthBindingStore,
    inspect_repository_context,
    inspect_truth_working_copy,
    materialize_truth_binding,
    preview_repository_rebinding,
)
from true_false_processor.truth_models import RepositoryIdentity
from true_false_processor.truth_service import TruthService


def _git(repository: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repository), *arguments],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _repository(path: Path) -> Path:
    subprocess.run(["git", "init", "-b", "feat/snake", str(path)], check=True)
    _git(path, "config", "user.name", "Synthetic")
    _git(path, "config", "user.email", "synthetic@example.invalid")
    (path / "README.md").write_text("repository\n", encoding="utf-8")
    _git(path, "add", "README.md")
    _git(path, "commit", "-m", "test: initialize")
    return path


def test_local_identity_persists_detects_replacement_and_legacy_requires_upgrade(
    populated_truth_service: TruthService, tmp_path: Path
) -> None:
    repository = _repository(tmp_path / "repository")
    bindings = TruthBindingStore(tmp_path / "truth-bindings.local.json")
    binding = TruthBinding(
        "arcade",
        "project.arcade",
        repository,
        RepositoryIdentity("local", "synthetic/repository"),
    )
    bindings.add(populated_truth_service.store.load(), binding)
    stored = bindings.bindings(ledger_id=populated_truth_service.store.load().id)[0]
    assert stored.repository_stable_id is not None
    assert stored.git_common_dir_hash is not None
    materialize_truth_binding(populated_truth_service.store.load(), bindings, stored)

    before_git = (_git(repository, "status", "--porcelain"), _git(repository, "rev-parse", "HEAD"))
    inspection = inspect_truth_working_copy(populated_truth_service.store.load(), bindings, stored)
    assert inspection.status == "current"
    assert (_git(repository, "status", "--porcelain"), _git(repository, "rev-parse", "HEAD")) == (
        before_git
    )

    def remove_readonly(function: object, path: str, _error: object) -> None:
        os.chmod(path, stat.S_IWRITE)
        function(path)  # type: ignore[operator]

    shutil.rmtree(repository / ".git", onerror=remove_readonly)
    subprocess.run(["git", "init", "-b", "feat/snake", str(repository)], check=True)
    replaced = inspect_truth_working_copy(populated_truth_service.store.load(), bindings, stored)
    assert replaced.status == "repository_rebind_required"

    legacy_repository = _repository(tmp_path / "legacy")
    legacy_store = TruthBindingStore(tmp_path / "legacy-bindings.json")
    legacy_store.add(
        populated_truth_service.store.load(),
        TruthBinding(
            "legacy",
            "project.arcade",
            legacy_repository,
            RepositoryIdentity("local", "synthetic/legacy"),
        ),
    )
    document = legacy_store.load_document(ledger_id=populated_truth_service.store.load().id)
    document["bindings"][0].pop("repository_stable_id")
    document["bindings"][0].pop("git_common_dir_hash")
    legacy_store.save_document(document)
    legacy_bytes = legacy_store.path.read_bytes()
    legacy_binding = legacy_store.bindings(ledger_id=populated_truth_service.store.load().id)[0]
    assert legacy_store.path.read_bytes() == legacy_bytes
    assert (
        inspect_truth_working_copy(
            populated_truth_service.store.load(), legacy_store, legacy_binding
        ).status
        == "repository_rebind_required"
    )
    upgrade = preview_repository_rebinding(
        legacy_store,
        ledger_id=populated_truth_service.store.load().id,
        binding_id="legacy",
    )
    assert upgrade.repository_stable_id is not None


def test_linked_worktrees_share_common_identity_and_generic_host_cli_is_usable(
    populated_truth_service: TruthService, tmp_path: Path, capsys: object
) -> None:
    repository = _repository(tmp_path / "repository")
    linked = tmp_path / "linked"
    _git(repository, "worktree", "add", "-b", "linked-test", str(linked))
    primary_context = inspect_repository_context(repository)
    linked_context = inspect_repository_context(linked)
    assert primary_context.stable_id == linked_context.stable_id
    assert primary_context.git_common_dir_hash == linked_context.git_common_dir_hash

    generic = _repository(tmp_path / "generic")
    _git(generic, "remote", "add", "origin", "ssh://git@git.example/Example/Arcade.git")
    bindings_path = tmp_path / "cli-bindings.json"
    assert (
        main(
            [
                "truth",
                "bind",
                str(populated_truth_service.store.directory),
                str(bindings_path),
                "generic",
                "project.arcade",
                str(generic),
            ]
        )
        == 0
    )
    capsys.readouterr()  # type: ignore[attr-defined]
    document = json.loads(bindings_path.read_text(encoding="utf-8"))
    assert document["bindings"][0]["repository"] == {
        "provider": "git",
        "full_name": "Example/Arcade",
        "hostname": "git.example",
    }
    assert document["bindings"][0]["repository_stable_id"].startswith("sha256:")
