"""Temporary ledger fixtures for the public contract tests."""

from pathlib import Path

import pytest

from true_false_processor.truth_operations import TruthOperation, TruthOperationKind
from true_false_processor.truth_service import TruthService
from true_false_processor.truth_store import TruthLedgerStore


@pytest.fixture
def truth_service(tmp_path: Path) -> TruthService:
    store = TruthLedgerStore(tmp_path / "ledger")
    store.initialize("example.ledger")
    return TruthService(store)


@pytest.fixture
def apply_truth():
    def apply(service: TruthService, operation: TruthOperation):
        preview = service.preview(operation)
        return service.apply(
            operation,
            expected_revision=preview.expected_revision,
            fingerprint=preview.fingerprint,
        )

    return apply


@pytest.fixture
def populated_truth_service(truth_service: TruthService, apply_truth) -> TruthService:
    project = {
        "kind": "project",
        "parent_id": "global",
        "title": "Arcade",
        "repository": {"provider": "local", "full_name": "synthetic/repository"},
    }
    branch = {
        "kind": "branch",
        "parent_id": "project.arcade",
        "title": "Snake",
        "ref": "refs/heads/feat/snake",
    }
    for scope_id, payload in (("project.arcade", project), ("branch.snake", branch)):
        operation = TruthOperation.create(
            TruthOperationKind.CREATE_SCOPE, scope_id=scope_id, payload=payload
        )
        apply_truth(truth_service, operation)
    return truth_service
