from __future__ import annotations

import pytest

from true_false_processor.workspace_studio_ids import (
    STUDIO_ID_MAX_LENGTH,
    next_available_studio_id,
    normalize_studio_id_source,
    validate_studio_id,
)


def test_studio_id_normalization_is_deterministic_and_path_free() -> None:
    assert (
        normalize_studio_id_source(
            "  Café / Project: First Pass  ",
            fallback="project",
        )
        == "cafe_project_first_pass"
    )
    assert (
        normalize_studio_id_source(
            "  Café / Project: First Pass  ",
            fallback="project",
        )
        == "cafe_project_first_pass"
    )


def test_studio_id_normalization_uses_a_safe_fallback() -> None:
    assert normalize_studio_id_source("— / —", fallback="question") == "question"


def test_studio_id_normalization_respects_the_existing_length_contract() -> None:
    candidate = normalize_studio_id_source("A" * 200, fallback="measure")

    assert len(candidate) == STUDIO_ID_MAX_LENGTH
    assert candidate == "a" * STUDIO_ID_MAX_LENGTH


def test_studio_id_collision_suffixes_are_deterministic_and_non_overwriting() -> None:
    existing = {"project_readiness", "project_readiness_2", "project_readiness_3"}

    assert (
        next_available_studio_id(
            "Project Readiness",
            existing,
            fallback="project",
        )
        == "project_readiness_4"
    )


def test_studio_id_collision_suffix_stays_within_the_length_contract() -> None:
    source = "A" * 200
    first = normalize_studio_id_source(source, fallback="question")
    second = next_available_studio_id(source, {first}, fallback="question")

    assert len(first) == STUDIO_ID_MAX_LENGTH
    assert len(second) == STUDIO_ID_MAX_LENGTH
    assert second.endswith("_2")
    assert first != second


@pytest.mark.parametrize(
    "value",
    [
        "",
        "Uppercase",
        "contains.dot",
        "contains space",
        "../path",
        "slash/path",
        "_leading",
        "-leading",
        "a" * 65,
    ],
)
def test_manual_studio_id_validation_rejects_values_outside_the_existing_contract(
    value: str,
) -> None:
    with pytest.raises(ValueError, match="path-free structured identifier"):
        validate_studio_id(value)


def test_manual_studio_id_validation_returns_the_exact_valid_value() -> None:
    assert validate_studio_id("project_readiness-2") == "project_readiness-2"
