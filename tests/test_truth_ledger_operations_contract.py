from __future__ import annotations

from collections.abc import Callable

import pytest

from true_false_processor.truth_operations import (
    TruthOperation,
    TruthOperationKind,
    TruthOwnerOnlyConflict,
    TruthPreviewConflict,
)
from true_false_processor.truth_service import TruthService


def test_preview_is_byte_preserving_and_apply_is_exactly_fingerprint_bound(
    truth_service: TruthService,
) -> None:
    operation = TruthOperation.create(
        TruthOperationKind.CREATE_TRUTH,
        truth_id="feature.synthetic",
        payload={"statement": "Synthetic mode is enabled.", "domain_path": ["feature"]},
    )
    before = truth_service.store.read_bytes()
    preview = truth_service.preview(operation)
    assert truth_service.store.read_bytes() == before
    with pytest.raises(TruthPreviewConflict):
        truth_service.apply(
            operation,
            expected_revision=preview.expected_revision,
            fingerprint="sha256:" + "0" * 64,
        )
    assert truth_service.store.read_bytes() == before
    result = truth_service.apply(
        operation,
        expected_revision=preview.expected_revision,
        fingerprint=preview.fingerprint,
    )
    assert result.ledger.revision == 2


def test_false_then_unset_removes_active_assignment_without_opposite(
    populated_truth_service: TruthService,
    apply_truth: Callable[[TruthService, TruthOperation], None],
) -> None:
    apply_truth(
        populated_truth_service,
        TruthOperation.create(
            TruthOperationKind.CREATE_TRUTH,
            truth_id="feature.experimental",
            payload={
                "statement": "Experimental mode is enabled.",
                "domain_path": ["feature"],
                "default_change_control": "editable",
            },
        ),
    )
    apply_truth(
        populated_truth_service,
        TruthOperation.create(
            TruthOperationKind.ASSIGN_FALSE,
            truth_id="feature.experimental",
            scope_id="project.arcade",
        ),
    )
    ledger = populated_truth_service.store.load()
    assignment = next(
        item for item in ledger.assignments if item.truth_id == "feature.experimental"
    )
    assert assignment.value is False
    assert "opposite" not in assignment.reason
    apply_truth(
        populated_truth_service,
        TruthOperation.create(
            TruthOperationKind.UNSET_ASSIGNMENT,
            truth_id="feature.experimental",
            scope_id="project.arcade",
        ),
    )
    assert all(
        item.truth_id != "feature.experimental"
        for item in populated_truth_service.store.load().assignments
    )


def test_owner_only_narrower_contradiction_is_blocked_without_bytes(
    populated_truth_service: TruthService,
) -> None:
    before = populated_truth_service.store.read_bytes()
    operation = TruthOperation.create(
        TruthOperationKind.ASSIGN_FALSE,
        truth_id="product.identity.arcade",
        scope_id="branch.snake",
    )
    with pytest.raises(TruthOwnerOnlyConflict):
        populated_truth_service.preview(operation)
    assert populated_truth_service.store.read_bytes() == before
