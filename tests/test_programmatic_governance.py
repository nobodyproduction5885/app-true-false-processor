from __future__ import annotations

from dataclasses import replace

import pytest

from true_false_processor.engine import evaluate
from true_false_processor.loader import parse_questionnaire
from true_false_processor.schema import SchemaError


def questionnaire_data() -> dict:
    return {
        "schema_version": "1.0",
        "id": "programmatic-review",
        "version": "1.0.0",
        "rules_version": "2026-07-22",
        "title": "Programmatic governance review",
        "purpose": "Verify programmatic callers cannot bypass high-stakes governance.",
        "high_stakes": True,
        "decision_support_notice": "Decision support only; human review is required.",
        "governance_review": {
            "reviewer_id": "policy-owner",
            "reviewed_at": "2026-07-22T12:00:00Z",
            "protected_attribute_reviewed": True,
            "proxy_discrimination_reviewed": True,
            "data_minimization_reviewed": True,
            "automatic_action_prohibited": True,
            "retention_policy": "Delete local artifacts after 30 days.",
        },
        "questions": [
            {
                "id": "evidence_available",
                "text": "Is the required evidence available?",
            }
        ],
        "outcomes": [
            {
                "id": "ready",
                "title": "Ready for human review",
                "summary": "Evidence is reported as available.",
            }
        ],
        "rules": [
            {
                "id": "R-READY",
                "description": "Evidence is available.",
                "outcome_id": "ready",
                "conditions": [{"question_id": "evidence_available", "equals": "true"}],
            }
        ],
    }


def test_evaluate_revalidates_programmatically_modified_questionnaire() -> None:
    questionnaire = parse_questionnaire(questionnaire_data())
    bypass_attempt = replace(questionnaire, governance_review=None)

    with pytest.raises(SchemaError):
        evaluate(bypass_attempt, {"evidence_available": True})
