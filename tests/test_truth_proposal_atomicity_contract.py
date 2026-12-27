from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from true_false_processor.truth_bindings import TruthBindingStore
from true_false_processor.truth_models import (
    TruthProposalOperation,
    TruthProposalOrigin,
    TruthProposalPlan,
    TruthProposalPlanStep,
)
from true_false_processor.truth_operations import (
    TruthOperation,
    TruthOperationKind,
    TruthPreviewConflict,
)
from true_false_processor.truth_service import TruthService


def test_proposal_plan_and_acceptance_share_one_canonical_revision(
    populated_truth_service: TruthService,
    apply_truth: Callable[[TruthService, TruthOperation], None],
) -> None:
    apply_truth(
        populated_truth_service,
        TruthOperation.create(
            TruthOperationKind.CREATE_TRUTH,
            truth_id="feature.atomic",
            payload={
                "statement": "Atomic proposal support is enabled.",
                "domain_path": ["feature"],
                "default_change_control": "editable",
            },
        ),
    )
    base = populated_truth_service.store.load()
    plan = TruthProposalPlan(
        (
            TruthProposalPlanStep(
                operation=TruthProposalOperation.ASSIGN_TRUE,
                truth_id="feature.atomic",
                scope_id="project.arcade",
                payload={},
                before=None,
                after=None,
            ),
        )
    )
    proposal = populated_truth_service.create_proposal(
        operation=TruthProposalOperation.ASSIGN_TRUE,
        truth_id="feature.atomic",
        scope_id="project.arcade",
        projection_hash="sha256:" + "A" * 64,
        before=None,
        after={"value": True},
        origin=TruthProposalOrigin.API,
        base_revision=base.revision,
        plan=plan,
    )
    proposal_head = populated_truth_service.store.load()
    decision = populated_truth_service.proposal_preview(proposal.id)
    result = populated_truth_service.accept_proposal(
        proposal.id,
        expected_revision=proposal_head.revision,
        fingerprint=str(decision["fingerprint"]),
    )
    assert result.ledger.revision == proposal_head.revision + 1
    revision_events = [
        event for event in result.ledger.events if event.revision == result.ledger.revision
    ]
    assert [event.kind.value for event in revision_events] == [
        "assigned_true",
        "proposal_accepted",
    ]
    assert next(
        item for item in result.ledger.proposals if item.id == proposal.id
    ).status.value == ("accepted")

    committed = populated_truth_service.store.read_bytes()
    with pytest.raises((TruthPreviewConflict, ValueError)):
        populated_truth_service.accept_proposal(
            proposal.id,
            expected_revision=result.ledger.revision,
            fingerprint=str(decision["fingerprint"]),
        )
    assert populated_truth_service.store.read_bytes() == committed


def test_newer_canonical_mutation_makes_proposal_a_no_op(
    populated_truth_service: TruthService,
    apply_truth: Callable[[TruthService, TruthOperation], None],
) -> None:
    proposal = populated_truth_service.create_proposal(
        operation=TruthProposalOperation.UPDATE_TRUTH,
        truth_id="product.identity.arcade",
        scope_id=None,
        projection_hash="sha256:" + "B" * 64,
        before=None,
        after={"statement": "A changed statement."},
        origin=TruthProposalOrigin.API,
    )
    apply_truth(
        populated_truth_service,
        TruthOperation.create(
            TruthOperationKind.CREATE_TRUTH,
            truth_id="feature.newer",
            payload={"statement": "A newer truth exists.", "domain_path": ["feature"]},
        ),
    )
    before = populated_truth_service.store.read_bytes()
    current = populated_truth_service.store.load()
    fingerprint = populated_truth_service._proposal_fingerprint(
        current, proposal, withdrawal_choice=None, plan=proposal.plan
    )
    with pytest.raises(TruthPreviewConflict):
        populated_truth_service.accept_proposal(
            proposal.id,
            expected_revision=current.revision,
            fingerprint=fingerprint,
        )
    assert populated_truth_service.store.read_bytes() == before


def test_post_commit_projection_failure_reports_stale_without_rolling_back_ledger(
    populated_truth_service: TruthService,
    apply_truth: Callable[[TruthService, TruthOperation], None],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    apply_truth(
        populated_truth_service,
        TruthOperation.create(
            TruthOperationKind.CREATE_TRUTH,
            truth_id="feature.projection_failure",
            payload={
                "statement": "Projection failures remain derived-state failures.",
                "domain_path": ["feature"],
                "default_change_control": "editable",
            },
        ),
    )
    service = TruthService(
        populated_truth_service.store,
        TruthBindingStore(tmp_path / "truth-bindings.local.json"),
    )
    proposal = service.create_proposal(
        operation=TruthProposalOperation.ASSIGN_TRUE,
        truth_id="feature.projection_failure",
        scope_id="project.arcade",
        projection_hash="sha256:" + "C" * 64,
        before=None,
        after={"value": True},
        origin=TruthProposalOrigin.API,
    )
    decision = service.proposal_preview(proposal.id)

    monkeypatch.setattr(
        service,
        "_refresh_materializations",
        lambda _ledger, **_kwargs: (
            "stale_after_commit",
            ("projection_materialization_failed",),
        ),
    )
    result = service.accept_proposal(
        proposal.id,
        expected_revision=int(decision["expected_revision"]),
        fingerprint=str(decision["fingerprint"]),
    )
    assert result.to_dict()["materialization"] == "stale_after_commit"
    assert any(
        item.truth_id == "feature.projection_failure" for item in service.store.load().assignments
    )
    assert next(
        item for item in service.store.load().proposals if item.id == proposal.id
    ).status.value == ("accepted")
