from __future__ import annotations

from true_false_processor.truth_models import (
    TruthProposalOperation,
    TruthProposalOrigin,
    TruthProposalPlan,
    TruthProposalPlanStep,
)
from true_false_processor.truth_service import TruthService


def _preview(service: TruthService, plan: TruthProposalPlan) -> dict[str, object]:
    first = plan.steps[0] if plan.steps else None
    proposal = service.create_proposal(
        operation=(first.operation if first is not None else TruthProposalOperation.REAFFIRM),
        truth_id=(first.truth_id if first is not None else "product.identity.arcade"),
        scope_id=(first.scope_id if first is not None else "project.arcade"),
        projection_hash="sha256:" + "A" * 64,
        before=None,
        after={"plan": "scope-impact-preview"},
        origin=TruthProposalOrigin.API,
        plan=plan,
    )
    before = service.store.read_bytes()
    preview = service.proposal_preview(proposal.id)
    assert service.store.read_bytes() == before
    return preview


def test_project_to_branch_move_reports_qualified_removal_addition_and_provenance(
    populated_truth_service: TruthService,
) -> None:
    assignment = next(
        item
        for item in populated_truth_service.store.load().assignments
        if item.truth_id == "product.identity.arcade" and item.scope_id == "project.arcade"
    )
    preview = _preview(
        populated_truth_service,
        TruthProposalPlan(
            (
                TruthProposalPlanStep(
                    TruthProposalOperation.UNSET_ASSIGNMENT,
                    "product.identity.arcade",
                    "project.arcade",
                    {},
                    before=assignment.to_dict(),
                ),
                TruthProposalPlanStep(
                    TruthProposalOperation.ASSIGN_TRUE,
                    "product.identity.arcade",
                    "branch.snake",
                    {},
                ),
            )
        ),
    )
    assert "project.arcade:product.identity.arcade" in preview["effective_context_removals"]
    assert "branch.snake:product.identity.arcade" in preview["effective_context_additions"]
    branch = next(
        item for item in preview["effective_context_changes"] if item["scope_id"] == "branch.snake"
    )
    assert branch["prior_origin_scope"] == "project.arcade"
    assert branch["candidate_origin_scope"] == "branch.snake"
    assert "scope-qualified" in preview["plain_language_impact"]
    branch_review = next(
        item for item in preview["review_changes"] if item["scope_id"] == "branch.snake"
    )
    assert branch_review["changes"] == {
        "origin_scope": {"before": "project.arcade", "after": "branch.snake"}
    }
    assert "origin scope changed" in preview["plain_language_impact"]


def test_false_true_and_definition_only_edits_remain_scope_exact(
    populated_truth_service: TruthService,
) -> None:
    assignment = next(iter(populated_truth_service.store.load().assignments))
    false_preview = _preview(
        populated_truth_service,
        TruthProposalPlan(
            (
                TruthProposalPlanStep(
                    TruthProposalOperation.ASSIGN_FALSE,
                    assignment.truth_id,
                    assignment.scope_id,
                    {},
                    before=assignment.to_dict(),
                ),
            )
        ),
    )
    assert any(
        item["prior_resolved_value"] is True and item["candidate_resolved_value"] is False
        for item in false_preview["effective_context_changes"]
    )

    definition = next(
        item
        for item in populated_truth_service.store.load().truths
        if item.id == "product.identity.arcade"
    )
    changed = definition.to_dict()
    changed["domain_path"] = ["product", "identity", "moved"]
    changed["order"] = definition.order + 1
    definition_preview = _preview(
        populated_truth_service,
        TruthProposalPlan(
            (
                TruthProposalPlanStep(
                    TruthProposalOperation.UPDATE_TRUTH,
                    definition.id,
                    None,
                    changed,
                    before=definition.to_dict(),
                    after=changed,
                ),
            )
        ),
    )
    assert definition_preview["effective_context_changes"]
    assert all(
        item["prior_resolved_value"] == item["candidate_resolved_value"]
        for item in definition_preview["effective_context_changes"]
    )


def test_statement_and_context_edits_have_human_review_differences(
    populated_truth_service: TruthService,
) -> None:
    definition = next(
        item
        for item in populated_truth_service.store.load().truths
        if item.id == "product.identity.arcade"
    )
    changed = definition.to_dict()
    changed["statement"] = "This repository is a multi-game arcade with an explicit owner review."
    changed["context"] = [
        *definition.context,
        "The owner can inspect this context change before confirming.",
    ]

    preview = _preview(
        populated_truth_service,
        TruthProposalPlan(
            (
                TruthProposalPlanStep(
                    TruthProposalOperation.UPDATE_TRUTH,
                    definition.id,
                    None,
                    changed,
                    before=definition.to_dict(),
                    after=changed,
                ),
            )
        ),
    )

    assert "True to True" not in preview["plain_language_impact"]
    assert "statement" in preview["plain_language_impact"].casefold()
    review_changes = preview["review_changes"]
    assert review_changes
    project_change = next(item for item in review_changes if item["scope_id"] == "project.arcade")
    assert project_change["truth_id"] == definition.id
    assert project_change["changes"]["statement"] == {
        "before": definition.statement,
        "after": changed["statement"],
    }
    assert project_change["changes"]["context"] == {
        "before": list(definition.context),
        "after": changed["context"],
    }
    assert "value" not in project_change["changes"]
    assert set(project_change["changes"]) == {"statement", "context"}
    assert {item["scope_id"] for item in review_changes} == {
        "global",
        "project.arcade",
        "branch.snake",
    }
    assert all(item["changes"] == project_change["changes"] for item in review_changes)


def test_archive_reaches_descendants_and_noop_has_no_impact(
    populated_truth_service: TruthService,
) -> None:
    archive = _preview(
        populated_truth_service,
        TruthProposalPlan(
            (
                TruthProposalPlanStep(
                    TruthProposalOperation.ARCHIVE_TRUTH,
                    "product.identity.arcade",
                    None,
                    {},
                ),
            )
        ),
    )
    impacted = {item["scope_id"] for item in archive["effective_context_changes"]}
    assert {"project.arcade", "branch.snake"}.issubset(impacted)

    assignment = next(iter(populated_truth_service.store.load().assignments))
    noop = _preview(
        populated_truth_service,
        TruthProposalPlan(
            (
                TruthProposalPlanStep(
                    TruthProposalOperation.REAFFIRM,
                    assignment.truth_id,
                    assignment.scope_id,
                    {},
                    before=assignment.to_dict(),
                ),
            )
        ),
    )
    assert noop["review_changes"] == []
    assert noop["effective_context_changes"] == []
    assert noop["plain_language_impact"] == "No resolved context changes."


def test_control_only_review_omits_unchanged_value_and_authored_text(
    populated_truth_service: TruthService,
) -> None:
    preview = _preview(
        populated_truth_service,
        TruthProposalPlan(
            (
                TruthProposalPlanStep(
                    TruthProposalOperation.CHANGE_CONTROL,
                    "product.identity.arcade",
                    "project.arcade",
                    {"change_control": "scope_override"},
                ),
            )
        ),
    )
    assert preview["requires_owner_authorization"] is True
    assert {item["scope_id"] for item in preview["review_changes"]} == {
        "project.arcade",
        "branch.snake",
    }
    assert all(
        item["changes"] == {"change_control": {"before": "owner_only", "after": "scope_override"}}
        for item in preview["review_changes"]
    )
    assert "change control changed" in preview["plain_language_impact"]
    assert "True to True" not in preview["plain_language_impact"]


def test_unset_review_distinguishes_missing_assignment_from_false(
    populated_truth_service: TruthService,
) -> None:
    preview = _preview(
        populated_truth_service,
        TruthProposalPlan(
            (
                TruthProposalPlanStep(
                    TruthProposalOperation.UNSET_ASSIGNMENT,
                    "product.identity.arcade",
                    "project.arcade",
                    {},
                ),
            )
        ),
    )
    assert all(
        item["changes"]
        == {
            "value": {"before": True, "after": None},
            "origin_scope": {"before": "project.arcade", "after": None},
        }
        for item in preview["review_changes"]
    )
    assert "value True to Unset" in preview["plain_language_impact"]
