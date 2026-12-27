from __future__ import annotations

from collections.abc import Callable

import pytest

from true_false_processor.truth_operations import (
    TruthOperation,
    TruthOperationKind,
    TruthPreviewConflict,
)
from true_false_processor.truth_service import TruthService


def test_reverting_older_event_cannot_overwrite_newer_entity_state(
    populated_truth_service: TruthService,
    apply_truth: Callable[[TruthService, TruthOperation], None],
) -> None:
    first = TruthOperation.create(
        TruthOperationKind.UPDATE_TRUTH,
        truth_id="product.identity.arcade",
        payload={"statement": "This repository is the first broad arcade."},
    )
    apply_truth(populated_truth_service, first)
    first_event = populated_truth_service.store.load().events[-1]
    apply_truth(
        populated_truth_service,
        TruthOperation.create(
            TruthOperationKind.UPDATE_TRUTH,
            truth_id="product.identity.arcade",
            payload={"statement": "This repository is the current broad arcade."},
        ),
    )
    before = populated_truth_service.store.read_bytes()
    with pytest.raises(TruthPreviewConflict):
        populated_truth_service.preview(
            TruthOperation.create(
                TruthOperationKind.REVERT,
                target_event_id=first_event.id,
            )
        )
    assert populated_truth_service.store.read_bytes() == before


def test_revert_succeeds_only_when_current_state_matches_exact_event_after(
    populated_truth_service: TruthService,
    apply_truth: Callable[[TruthService, TruthOperation], None],
) -> None:
    apply_truth(
        populated_truth_service,
        TruthOperation.create(
            TruthOperationKind.UPDATE_TRUTH,
            truth_id="product.identity.arcade",
            payload={"statement": "This repository is an exactly reversible arcade."},
        ),
    )
    target = populated_truth_service.store.load().events[-1]
    apply_truth(
        populated_truth_service,
        TruthOperation.create(TruthOperationKind.REVERT, target_event_id=target.id),
    )
    assert (
        next(
            item
            for item in populated_truth_service.store.load().truths
            if item.id == "product.identity.arcade"
        ).statement
        == "This repository is a multi-game arcade."
    )
