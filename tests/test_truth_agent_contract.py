from __future__ import annotations

from true_false_processor.truth_agent import (
    get_effective_truths,
    get_truth,
    get_truth_history,
    propose_truth_change,
)
from true_false_processor.truth_models import TruthProposalOperation
from true_false_processor.truth_service import TruthService


def test_agent_surface_is_read_or_proposal_only_and_path_free(
    populated_truth_service: TruthService,
) -> None:
    effective = get_effective_truths(populated_truth_service, "branch.snake")
    assert [item["id"] for item in effective["truths"]] == ["product.identity.arcade"]
    rendered = str(effective).casefold()
    assert "repository_path" not in rendered and "local_path" not in rendered
    assert "c:\\" not in rendered
    assert get_truth(populated_truth_service, "product.identity.arcade") is not None
    assert get_truth_history(populated_truth_service, "product.identity.arcade")["events"]
    proposal = propose_truth_change(
        populated_truth_service,
        operation=TruthProposalOperation.ASSIGN_FALSE,
        truth_id="product.identity.arcade",
        scope_id="project.arcade",
        projection_hash="sha256:" + "0" * 64,
        before={"value": True},
        after={"value": False},
    )
    assert proposal["status"] == "pending"
    assert populated_truth_service.store.load().assignments[-1].value is True
