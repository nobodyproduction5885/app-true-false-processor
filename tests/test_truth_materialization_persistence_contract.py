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
from true_false_processor.truth_http import TruthApi
from true_false_processor.truth_models import RepositoryIdentity
from true_false_processor.truth_operations import TruthOperation, TruthOperationKind
from true_false_processor.truth_service import TruthService


def test_stale_after_commit_survives_new_service_and_reconciles(
    populated_truth_service: TruthService,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = tmp_path / "repository"
    subprocess.run(["git", "init", "-b", "feat/snake", str(repository)], check=True)
    bindings = TruthBindingStore(tmp_path / "truth-bindings.local.json")
    binding = TruthBinding(
        "arcade",
        "project.arcade",
        repository,
        RepositoryIdentity("local", "synthetic/repository"),
    )
    bindings.add(populated_truth_service.store.load(), binding)
    service = TruthService(populated_truth_service.store, bindings)
    materialize_truth_binding(service.store.load(), bindings, binding)

    operation = TruthOperation.create(
        TruthOperationKind.CREATE_TRUTH,
        truth_id="status.persists",
        payload={"statement": "Stale status persists.", "domain_path": ["status"]},
    )
    preview = service.preview(operation)

    def fail_projection(*_args: object, **_kwargs: object):
        raise OSError("private path must never escape")

    monkeypatch.setattr(truth_service_module, "materialize_truth_binding", fail_projection)
    result = service.apply(
        operation,
        expected_revision=preview.expected_revision,
        fingerprint=preview.fingerprint,
    )
    assert result.materialization_status == "stale_after_commit"
    assert result.materialization_errors == ("projection_materialization_failed",)

    restarted = TruthService(service.store, TruthBindingStore(bindings.path))
    status = TruthApi(restarted).materialization()
    assert status["materialization"] == "stale_after_commit"
    assert status["bindings"][0]["state"]["error_code"] == ("projection_materialization_failed")
    assert "private path" not in str(status)

    monkeypatch.setattr(
        truth_service_module,
        "materialize_truth_binding",
        materialize_truth_binding,
    )
    assert restarted.reconcile_startup()["arcade"] in {"current", "rematerialized"}
    assert TruthApi(
        TruthService(service.store, TruthBindingStore(bindings.path))
    ).materialization()["materialization"] in {"current", "materialized"}
