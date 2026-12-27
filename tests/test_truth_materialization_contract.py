from __future__ import annotations

import subprocess
from pathlib import Path

from true_false_processor.truth_bindings import (
    TruthBinding,
    TruthBindingStore,
    materialize_truth_binding,
)
from true_false_processor.truth_models import RepositoryIdentity
from true_false_processor.truth_service import TruthService


def test_materialization_is_deterministic_unstaged_and_does_not_edit_gitignore(
    populated_truth_service: TruthService,
    tmp_path: Path,
) -> None:
    repository = tmp_path / "repository"
    subprocess.run(["git", "init", "-b", "feat/snake", str(repository)], check=True)
    gitignore = repository / ".gitignore"
    gitignore.write_text("# owned\n", encoding="utf-8")
    binding_store = TruthBindingStore(tmp_path / "truth-bindings.local.json")
    binding = TruthBinding(
        "arcade",
        "project.arcade",
        repository,
        RepositoryIdentity("local", "synthetic/repository"),
    )
    binding_store.add(populated_truth_service.store.load(), binding)
    first = materialize_truth_binding(populated_truth_service.store.load(), binding_store, binding)
    content = (repository / ".truth").read_bytes()
    second = materialize_truth_binding(populated_truth_service.store.load(), binding_store, binding)
    assert (repository / ".truth").read_bytes() == content
    assert first.projection_hash == second.projection_hash
    assert gitignore.read_text(encoding="utf-8") == "# owned\n"
    status = subprocess.run(
        ["git", "-C", str(repository), "status", "--porcelain"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert "?? .truth" in status
    assert not subprocess.run(
        ["git", "-C", str(repository), "diff", "--cached", "--quiet"], check=False
    ).returncode
