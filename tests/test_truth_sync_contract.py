from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

from true_false_processor.truth_bindings import (
    TruthBinding,
    TruthBindingStore,
    materialize_truth_binding,
)
from true_false_processor.truth_models import RepositoryIdentity
from true_false_processor.truth_service import TruthService
from true_false_processor.truth_sync import TruthProjectionConflict, sync_truth_binding


def _bound(
    service: TruthService, tmp_path: Path
) -> tuple[TruthService, TruthBindingStore, TruthBinding, Path]:
    repository = tmp_path / "repository"
    subprocess.run(["git", "init", "-b", "feat/snake", str(repository)], check=True)
    bindings = TruthBindingStore(tmp_path / "truth-bindings.local.json")
    binding = TruthBinding(
        "arcade",
        "project.arcade",
        repository,
        RepositoryIdentity("local", "synthetic/repository"),
    )
    bindings.add(service.store.load(), binding)
    bound_service = TruthService(service.store, bindings)
    materialize_truth_binding(service.store.load(), bindings, binding)
    return bound_service, bindings, binding, repository / ".truth"


def test_self_write_missing_projection_and_external_edit_are_distinct(
    populated_truth_service: TruthService,
    tmp_path: Path,
) -> None:
    service, bindings, binding, projection_path = _bound(populated_truth_service, tmp_path)
    assert sync_truth_binding(service, bindings, binding).status == "self_write"
    projection = yaml.safe_load(projection_path.read_text(encoding="utf-8"))
    projection["scopes"]["project"]["product.identity"][0]["statement"] = (
        "This repository is a broad synthetic arcade."
    )
    projection_path.write_text(yaml.safe_dump(projection, sort_keys=False), encoding="utf-8")
    result = sync_truth_binding(service, bindings, binding)
    assert result.status == "proposals_created"
    assert len(result.proposal_ids) == 1
    projection_path.unlink()
    assert sync_truth_binding(service, bindings, binding).status == "rematerialized"


def test_tampered_instruction_changes_no_canonical_bytes(
    populated_truth_service: TruthService,
    tmp_path: Path,
) -> None:
    service, bindings, binding, projection_path = _bound(populated_truth_service, tmp_path)
    projection = yaml.safe_load(projection_path.read_text(encoding="utf-8"))
    projection["instructions"][0] = "Tampered instruction"
    projection_path.write_text(yaml.safe_dump(projection, sort_keys=False), encoding="utf-8")
    before = service.store.read_bytes()
    with pytest.raises(TruthProjectionConflict, match="application-owned"):
        sync_truth_binding(service, bindings, binding)
    assert service.store.read_bytes() == before
