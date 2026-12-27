from __future__ import annotations

from collections.abc import Callable

from true_false_processor.truth_models import TruthProposalOperation, TruthProposalOrigin
from true_false_processor.truth_operations import TruthOperation, TruthOperationKind
from true_false_processor.truth_service import TruthService


def test_editable_proposal_accept_and_reject_are_explicit_revisions(
    populated_truth_service: TruthService,
    apply_truth: Callable[[TruthService, TruthOperation], None],
) -> None:
    apply_truth(
        populated_truth_service,
        TruthOperation.create(
            TruthOperationKind.CREATE_TRUTH,
            truth_id="feature.editable",
            payload={
                "statement": "Editable feature is enabled.",
                "domain_path": ["feature"],
                "default_change_control": "editable",
            },
        ),
    )
    proposal = populated_truth_service.create_proposal(
        operation=TruthProposalOperation.ASSIGN_TRUE,
        truth_id="feature.editable",
        scope_id="project.arcade",
        projection_hash="sha256:" + "0" * 64,
        before=None,
        after={"value": True},
        origin=TruthProposalOrigin.API,
    )
    proposal_revision = populated_truth_service.store.load().revision
    result = populated_truth_service.accept_proposal(
        proposal.id,
        expected_revision=proposal_revision,
        fingerprint=populated_truth_service.proposal_preview(proposal.id)["fingerprint"],
    )
    assert result.ledger.revision == proposal_revision + 1
    assert (
        next(item for item in result.ledger.proposals if item.id == proposal.id).status.value
        == "accepted"
    )
    assert any(item.truth_id == "feature.editable" for item in result.ledger.assignments)

    rejected = populated_truth_service.create_proposal(
        operation=TruthProposalOperation.ASSIGN_FALSE,
        truth_id="feature.editable",
        scope_id="project.arcade",
        projection_hash="sha256:" + "0" * 64,
        before={"value": True},
        after={"value": False},
        origin=TruthProposalOrigin.API,
    )
    before_assignments = populated_truth_service.store.load().assignments
    rejection = populated_truth_service.proposal_rejection_preview(rejected.id)
    decided = populated_truth_service.reject_proposal(
        rejected.id,
        expected_revision=int(rejection["expected_revision"]),
        fingerprint=str(rejection["fingerprint"]),
    )
    assert decided.ledger.assignments == before_assignments
    assert decided.materialization_status == "not_configured"
