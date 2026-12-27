from __future__ import annotations

import subprocess
from pathlib import Path

import yaml

from true_false_processor.truth_bindings import (
    TruthBinding,
    TruthBindingStore,
    materialize_truth_binding,
)
from true_false_processor.truth_http import TruthApi
from true_false_processor.truth_models import RepositoryIdentity
from true_false_processor.truth_operations import TruthOperation, TruthOperationKind
from true_false_processor.truth_service import TruthService
from true_false_processor.truth_sync import sync_truth_binding


def _bound(
    service: TruthService, tmp_path: Path, *, materialize: bool = True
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
    bound = TruthService(service.store, bindings)
    if materialize:
        materialize_truth_binding(service.store.load(), bindings, binding)
    return bound, bindings, binding, repository / ".truth"


def _apply(service: TruthService, operation: TruthOperation) -> dict[str, object]:
    preview = service.preview(operation)
    return service.apply(
        operation,
        expected_revision=preview.expected_revision,
        fingerprint=preview.fingerprint,
    ).to_dict()


def test_apply_reports_not_configured_current_and_materialized(
    populated_truth_service: TruthService, tmp_path: Path
) -> None:
    no_bindings = _apply(
        populated_truth_service,
        TruthOperation.create(
            TruthOperationKind.CREATE_TRUTH,
            truth_id="status.not_configured",
            payload={"statement": "No bindings are configured.", "domain_path": ["status"]},
        ),
    )
    assert no_bindings["materialization"] == "not_configured"

    empty_store = TruthBindingStore(tmp_path / "empty-bindings.json")
    empty_service = TruthService(populated_truth_service.store, empty_store)
    current = _apply(
        empty_service,
        TruthOperation.create(
            TruthOperationKind.CREATE_TRUTH,
            truth_id="status.current",
            payload={"statement": "Configured files are already exact.", "domain_path": ["status"]},
        ),
    )
    assert current["materialization"] == "current"

    bound, _bindings, _binding, _path = _bound(empty_service, tmp_path / "bound")
    materialized = _apply(
        bound,
        TruthOperation.create(
            TruthOperationKind.CREATE_TRUTH,
            truth_id="status.materialized",
            payload={"statement": "Derived bytes changed.", "domain_path": ["status"]},
        ),
    )
    assert materialized["materialization"] == "materialized"


def test_rejection_returns_materialization_status_through_api(
    populated_truth_service: TruthService, tmp_path: Path
) -> None:
    service, bindings, binding, path = _bound(populated_truth_service, tmp_path)
    projection = yaml.safe_load(path.read_text(encoding="utf-8"))
    projection["scopes"]["project"]["product.identity"][0]["statement"] = (
        "This external statement will be rejected."
    )
    path.write_text(yaml.safe_dump(projection, sort_keys=False), encoding="utf-8")
    proposal_id = sync_truth_binding(service, bindings, binding).proposal_ids[0]
    decision = TruthApi(service).preview_proposal_rejection({"proposal_id": proposal_id})
    result = TruthApi(service).reject_proposal(
        {
            "proposal_id": proposal_id,
            "expected_revision": decision["expected_revision"],
            "fingerprint": decision["fingerprint"],
        }
    )
    assert result["materialization"] == "materialized"
    assert result["materialization_errors"] == []
    assert (
        yaml.safe_load(path.read_text(encoding="utf-8"))["projection_hash"]
        == (
            bindings.materialization_state(
                ledger_id=service.store.load().id, binding_id=binding.id
            )["projection_hash"]
        )
    )


def test_pending_conflict_failed_and_stale_status_documents(
    populated_truth_service: TruthService, tmp_path: Path
) -> None:
    failed_service, _failed_bindings, _failed_binding, _failed_path = _bound(
        populated_truth_service, tmp_path / "failed", materialize=False
    )
    assert TruthApi(failed_service).materialization()["materialization"] == "missing"

    service, bindings, binding, path = _bound(populated_truth_service, tmp_path / "materialized")
    path.write_text("not: [valid", encoding="utf-8")
    assert TruthApi(service).materialization()["materialization"] == "conflict"
    materialize_truth_binding(service.store.load(), bindings, binding)
    bindings.record_materialization_failure(
        ledger_id=service.store.load().id,
        binding_id=binding.id,
        ledger_revision=service.store.load().revision,
        error_code="projection_materialization_failed",
    )
    assert TruthApi(service).materialization()["materialization"] == "stale_after_commit"

    projection = yaml.safe_load(path.read_text(encoding="utf-8"))
    projection["scopes"]["project"]["product.identity"][0]["statement"] = (
        "This external statement remains pending."
    )
    path.write_text(yaml.safe_dump(projection, sort_keys=False), encoding="utf-8")
    sync_truth_binding(service, bindings, binding)
    assert TruthApi(service).materialization()["materialization"] == ("pending_external_change")
