from __future__ import annotations

from collections.abc import Callable

from true_false_processor.truth_operations import TruthOperation, TruthOperationKind
from true_false_processor.truth_service import TruthService


def test_revert_uses_structured_inverse_and_appends_a_new_event(
    populated_truth_service: TruthService,
    apply_truth: Callable[[TruthService, TruthOperation], None],
) -> None:
    ledger = populated_truth_service.store.load()
    assignment_event = next(
        event for event in reversed(ledger.events) if event.kind.value == "assigned_true"
    )
    assert assignment_event.after is not None
    prior_event_count = len(ledger.events)
    apply_truth(
        populated_truth_service,
        TruthOperation.create(
            TruthOperationKind.REVERT,
            target_event_id=assignment_event.id,
        ),
    )
    reverted = populated_truth_service.store.load()
    assert len(reverted.events) == prior_event_count + 1
    assert reverted.events[-1].kind.value == "truth_reverted"
    assert assignment_event in reverted.events
    assert not reverted.assignments


def test_archive_scope_bundle_revert_restores_descendants_and_assignments(
    populated_truth_service: TruthService,
    apply_truth: Callable[[TruthService, TruthOperation], None],
) -> None:
    apply_truth(
        populated_truth_service,
        TruthOperation.create(
            TruthOperationKind.ARCHIVE_SCOPE,
            scope_id="project.arcade",
        ),
    )
    archived = populated_truth_service.store.load()
    archive_event = archived.events[-1]
    assert archive_event.before is not None
    assert archive_event.before["entity"] == "scope_bundle"
    assert all(scope.archived for scope in archived.scopes if scope.id != "global")
    assert not archived.assignments
    apply_truth(
        populated_truth_service,
        TruthOperation.create(
            TruthOperationKind.REVERT,
            target_event_id=archive_event.id,
        ),
    )
    restored = populated_truth_service.store.load()
    assert all(not scope.archived for scope in restored.scopes)
    assert len(restored.assignments) == 1
