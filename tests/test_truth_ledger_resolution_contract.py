from __future__ import annotations

from collections.abc import Callable

from true_false_processor.truth_operations import TruthOperation, TruthOperationKind
from true_false_processor.truth_resolution import resolve_truths
from true_false_processor.truth_service import TruthService


def test_resolution_is_global_project_branch_and_false_is_not_effective(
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
                "default_change_control": "scope_override",
            },
        ),
    )
    apply_truth(
        populated_truth_service,
        TruthOperation.create(
            TruthOperationKind.ASSIGN_TRUE,
            truth_id="feature.experimental",
            scope_id="global",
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
    resolution = resolve_truths(populated_truth_service.store.load(), "branch.snake")
    assert resolution.scope_chain == ("global", "project.arcade", "branch.snake")
    values = {item.truth_id: item.value for item in resolution.truths}
    assert values["feature.experimental"] is False
    assert "feature.experimental" not in {
        item.truth_id for item in resolution.effective_true_truths
    }
