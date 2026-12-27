from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from .models import GovernanceReview, HumanOverride, OverrideDecision
from .schema import SchemaError, validate_override_document


def parse_governance_review(document: Any) -> GovernanceReview | None:
    """Convert validated questionnaire governance metadata into a typed record."""

    if document is None:
        return None
    if not isinstance(document, Mapping):
        raise SchemaError("questionnaire.governance_review must be an object")
    return GovernanceReview(
        reviewer_id=str(document["reviewer_id"]),
        reviewed_at=str(document["reviewed_at"]),
        protected_attribute_reviewed=bool(document["protected_attribute_reviewed"]),
        proxy_discrimination_reviewed=bool(document["proxy_discrimination_reviewed"]),
        data_minimization_reviewed=bool(document["data_minimization_reviewed"]),
        automatic_action_prohibited=bool(document["automatic_action_prohibited"]),
        retention_policy=str(document["retention_policy"]),
        notes=str(document.get("notes", "")),
    )


def parse_override(
    document: HumanOverride | Mapping[str, Any],
    *,
    allowed_outcome_ids: set[str] | None = None,
) -> HumanOverride:
    """Validate and normalize one accountable human review decision."""

    raw = document.to_dict() if isinstance(document, HumanOverride) else dict(document)
    validate_override_document(raw)
    outcome_id = str(raw["outcome_id"])
    if allowed_outcome_ids is not None and outcome_id not in allowed_outcome_ids:
        raise SchemaError(
            f"override.outcome_id references outcome {outcome_id!r} that was not produced"
        )
    return HumanOverride(
        outcome_id=outcome_id,
        decision=OverrideDecision(str(raw["decision"])),
        reviewer_id=str(raw["reviewer_id"]),
        reviewed_at=str(raw["reviewed_at"]),
        reason=str(raw["reason"]),
    )


def parse_overrides(
    documents: Iterable[HumanOverride | Mapping[str, Any]],
    *,
    allowed_outcome_ids: set[str] | None = None,
) -> tuple[HumanOverride, ...]:
    """Validate a sequence of human review decisions without changing engine outcomes."""

    return tuple(
        parse_override(document, allowed_outcome_ids=allowed_outcome_ids) for document in documents
    )
