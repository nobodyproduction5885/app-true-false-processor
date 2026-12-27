from __future__ import annotations

from typing import Any

from .truth_models import TruthProposalOperation, TruthProposalOrigin
from .truth_plans import parse_truth_plan
from .truth_service import TruthService


def preview_truth_plan(service: TruthService, plan: dict[str, Any]) -> dict[str, Any]:
    """Prepare an exact review; this surface neither confirms nor applies owner plans."""
    return service.preview_plan(parse_truth_plan(plan)).to_dict()


def get_effective_truths(service: TruthService, scope_id: str) -> dict[str, Any]:
    resolved = service.resolved(scope_id)
    return {
        "ledger_id": resolved["ledger_id"],
        "ledger_revision": resolved["ledger_revision"],
        "target_scope_id": resolved["target_scope_id"],
        "truths": [item for item in resolved["truths"] if item["value"] is True],
    }


def get_truth(service: TruthService, truth_id: str) -> dict[str, Any] | None:
    ledger = service.store.load()
    definition = next((item for item in ledger.truths if item.id == truth_id), None)
    if definition is None:
        return None
    return {
        "ledger_id": ledger.id,
        "ledger_revision": ledger.revision,
        "truth": definition.to_dict(),
        "assignments": [item.to_dict() for item in ledger.assignments if item.truth_id == truth_id],
    }


def get_truth_history(service: TruthService, truth_id: str) -> dict[str, Any]:
    return service.history(truth_id=truth_id)


def propose_truth_change(
    service: TruthService,
    *,
    operation: TruthProposalOperation | str,
    truth_id: str | None,
    scope_id: str | None,
    projection_hash: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> dict[str, Any]:
    proposal = service.create_proposal(
        operation=TruthProposalOperation(operation),
        truth_id=truth_id,
        scope_id=scope_id,
        projection_hash=projection_hash,
        before=before,
        after=after,
        origin=TruthProposalOrigin.MCP,
    )
    return {
        "proposal_id": proposal.id,
        "status": proposal.status.value,
        "base_revision": proposal.base_revision,
    }
