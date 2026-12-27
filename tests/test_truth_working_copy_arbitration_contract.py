from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import true_false_processor.truth_service as truth_service_module
from true_false_processor.truth_bindings import (
    TruthBinding,
    TruthBindingStore,
    materialize_truth_binding,
)
from true_false_processor.truth_models import RepositoryIdentity
from true_false_processor.truth_operations import (
    TruthOperation,
    TruthOperationKind,
    TruthPreviewConflict,
)
from true_false_processor.truth_service import TruthService


def _bound(
    service: TruthService, tmp_path: Path
) -> tuple[TruthService, TruthBindingStore, Path, Path]:
    repository = tmp_path / "repository"
    subprocess.run(["git", "init", "-b", "feat/snake", str(repository)], check=True)
    workspace = repository / "workspace-owned.txt"
    workspace.write_text("preserve me\n", encoding="utf-8")
    bindings = TruthBindingStore(tmp_path / "truth-bindings.local.json")
    binding = TruthBinding(
        "arcade",
        "project.arcade",
        repository,
        RepositoryIdentity("local", "synthetic/repository"),
    )
    bindings.add(service.store.load(), binding)
    bound = TruthService(service.store, bindings)
    materialize_truth_binding(bound.store.load(), bindings, binding)
    return bound, bindings, repository / ".truth", workspace


def _operation(identifier: str) -> TruthOperation:
    return TruthOperation.create(
        TruthOperationKind.CREATE_TRUTH,
        truth_id=identifier,
        payload={"statement": f"{identifier} is exact.", "domain_path": ["arbitration"]},
    )


def test_unsynced_external_edit_blocks_ordinary_preview_without_mutation(
    populated_truth_service: TruthService, tmp_path: Path
) -> None:
    service, bindings, truth_path, workspace = _bound(populated_truth_service, tmp_path)
    truth_path.write_bytes(truth_path.read_bytes() + b"# external edit\n")
    before = (service.store.read_bytes(), bindings.path.read_bytes(), truth_path.read_bytes())
    with pytest.raises(TruthPreviewConflict, match="working copy"):
        service.preview(_operation("arbitration.before-preview"))
    assert (
        service.store.read_bytes(),
        bindings.path.read_bytes(),
        truth_path.read_bytes(),
    ) == before
    assert workspace.read_text(encoding="utf-8") == "preserve me\n"


def test_external_edit_after_preview_makes_apply_stale_without_mutation(
    populated_truth_service: TruthService, tmp_path: Path
) -> None:
    service, bindings, truth_path, workspace = _bound(populated_truth_service, tmp_path)
    operation = _operation("arbitration.after-preview")
    preview = service.preview(operation)
    truth_path.write_bytes(truth_path.read_bytes() + b"# changed after preview\n")
    before = (service.store.read_bytes(), bindings.path.read_bytes(), truth_path.read_bytes())
    with pytest.raises(TruthPreviewConflict, match="working copy"):
        service.apply(
            operation,
            expected_revision=preview.expected_revision,
            fingerprint=preview.fingerprint,
        )
    assert (
        service.store.read_bytes(),
        bindings.path.read_bytes(),
        truth_path.read_bytes(),
    ) == before
    assert workspace.read_text(encoding="utf-8") == "preserve me\n"


def test_postcommit_file_change_is_preserved_and_reports_stale_after_commit(
    populated_truth_service: TruthService,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, bindings, truth_path, workspace = _bound(populated_truth_service, tmp_path)
    operation = _operation("arbitration.postcommit")
    preview = service.preview(operation)
    original = truth_service_module.materialize_truth_binding
    external_bytes = truth_path.read_bytes() + b"# raced after canonical commit\n"
    invoked = False

    def raced(*args: object, **kwargs: object):
        nonlocal invoked
        if not invoked:
            invoked = True
            truth_path.write_bytes(external_bytes)
        return original(*args, **kwargs)

    monkeypatch.setattr(truth_service_module, "materialize_truth_binding", raced)
    before_revision = service.store.load().revision
    result = service.apply(
        operation,
        expected_revision=preview.expected_revision,
        fingerprint=preview.fingerprint,
    )
    assert result.ledger.revision == before_revision + 1
    assert result.materialization_status == "stale_after_commit"
    assert truth_path.read_bytes() == external_bytes
    assert workspace.read_text(encoding="utf-8") == "preserve me\n"
    state = bindings.materialization_state(ledger_id=result.ledger.id, binding_id="arcade")
    assert state is not None
    assert state["status"] == "stale_after_commit"
    assert state["error_code"] == "projection_materialization_failed"
