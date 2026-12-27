from __future__ import annotations

import json
from dataclasses import replace

import pytest

from true_false_processor.schema import SchemaError
from true_false_processor.workspace_defaults import default_responses, default_workspace
from true_false_processor.workspace_models import ReviewMode, ReviewSession, ReviewSessionStatus
from true_false_processor.workspace_packs import (
    MAX_PACK_JSON_BYTES,
    apply_pack_install,
    builtin_pack,
    parse_assessment_pack,
    preview_pack_install,
)


def _rehash(pack: dict[str, object]) -> dict[str, object]:
    # Contract fixture helper: production code owns the canonical hash function.
    import hashlib

    def normalize_numbers(value: object) -> object:
        if isinstance(value, dict):
            return {key: normalize_numbers(item) for key, item in value.items()}
        if isinstance(value, list):
            return [normalize_numbers(item) for item in value]
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return value

    payload = json.loads(json.dumps(pack))
    payload.pop("content_sha256", None)
    rendered = json.dumps(
        normalize_numbers(payload),
        separators=(",", ":"),
        sort_keys=True,
        ensure_ascii=False,
    )
    pack["content_sha256"] = hashlib.sha256(rendered.encode("utf-8")).hexdigest().upper()
    return pack


def test_pack_rejects_forbidden_personal_and_path_fields() -> None:
    for key, value in (
        ("values", {"q": "true"}),
        ("events", []),
        ("review_sessions", []),
        ("scorecard", {}),
        ("local_path", "C:\\private\\workspace"),
        ("api_key", "not-a-real-key"),
    ):
        pack = json.loads(json.dumps(builtin_pack("project_health")))
        pack["components"][0]["template"][key] = value
        _rehash(pack["components"][0]["template"])
        _rehash(pack)
        with pytest.raises((SchemaError, ValueError)):
            parse_assessment_pack(pack)


def test_pack_rejects_duplicate_component_ids() -> None:
    pack = json.loads(json.dumps(builtin_pack("core_meaning_workspace")))
    pack["components"][1]["component_id"] = pack["components"][0]["component_id"]
    _rehash(pack)

    with pytest.raises(SchemaError, match="duplicate component"):
        parse_assessment_pack(pack)


def test_pack_rejects_quality_count_tampering() -> None:
    pack = json.loads(json.dumps(builtin_pack("project_health")))
    pack["quality"]["question_count"] += 1
    _rehash(pack)

    with pytest.raises(SchemaError, match="question_count"):
        parse_assessment_pack(pack)


def test_pack_rejects_oversized_content() -> None:
    pack = json.loads(json.dumps(builtin_pack("project_health")))
    pack["description"] = "x" * MAX_PACK_JSON_BYTES
    _rehash(pack)

    with pytest.raises(SchemaError, match="encoded bytes"):
        parse_assessment_pack(pack)


def test_preview_reports_active_session_without_rewriting_queue() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)
    session = ReviewSession(
        id="review_contract",
        node_id="personal_profile",
        node_path=("My Human Profile", "Personal Profile"),
        mode=ReviewMode.ALL,
        question_ids=("personal_explore",),
        started_at="2026-08-10T00:00:00Z",
        start_response_revision=responses.revision,
        status=ReviewSessionStatus.ACTIVE,
        unanswered_count=1,
    )
    responses = replace(
        responses,
        revision=responses.revision + 1,
        review_sessions=(session,),
    )
    pack = builtin_pack("project_health")

    preview = preview_pack_install(workspace, responses, pack, source_kind="builtin")

    assert any("active review session" in warning.casefold() for warning in preview.warnings)
    assert responses.review_sessions[0].question_ids == ("personal_explore",)


def test_preview_becomes_stale_when_session_state_changes() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)
    pack = builtin_pack("project_health")
    preview = preview_pack_install(workspace, responses, pack, source_kind="builtin")
    session = ReviewSession(
        id="review_contract",
        node_id="personal_profile",
        node_path=("My Human Profile", "Personal Profile"),
        mode=ReviewMode.ALL,
        question_ids=("personal_explore",),
        started_at="2026-08-10T00:00:00Z",
        start_response_revision=responses.revision,
        unanswered_count=1,
    )
    newer = replace(
        responses,
        revision=responses.revision + 1,
        review_sessions=(session,),
    )

    with pytest.raises(ValueError, match="responses revision conflict"):
        apply_pack_install(
            workspace,
            newer,
            pack,
            expected_workspace_revision=workspace.revision,
            expected_responses_revision=responses.revision,
            preview_fingerprint=preview.fingerprint,
            source_kind="builtin",
        )


def test_incompatible_measure_collision_is_remapped_not_overwritten() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)
    pack = json.loads(json.dumps(builtin_pack("project_health")))
    first_measure = pack["components"][0]["template"]["attributes"][0]
    first_measure["title"] = "Incompatible Pack Measure"
    _rehash(pack["components"][0]["template"])
    _rehash(pack)
    parsed = parse_assessment_pack(pack)

    preview = preview_pack_install(workspace, responses, parsed, source_kind="local")
    original_ids = {item.id for item in workspace.attributes}

    assert preview.new_measure_count > 0
    assert set(preview.reused_measure_ids) < original_ids
    assert any("remapped" in warning.casefold() for warning in preview.warnings)


def test_project_title_binding_is_explicit_and_hash_preserving() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)
    pack = builtin_pack("project_health")
    preview = preview_pack_install(
        workspace,
        responses,
        pack,
        source_kind="builtin",
        bindings={"project_health": {"parent_id": "projects", "root_title": "Second Project"}},
    )

    component = preview.component_previews[0]
    assert component["root_node_id"] != "first_project"
    assert component["parent_id"] == "projects"
    assert len(preview.pack_hash) == 64


def test_pack_hash_survives_browser_json_number_normalization() -> None:
    pack = json.loads(json.dumps(builtin_pack("project_health")))

    def browser_numbers(value: object) -> object:
        if isinstance(value, dict):
            return {key: browser_numbers(item) for key, item in value.items()}
        if isinstance(value, list):
            return [browser_numbers(item) for item in value]
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return value

    browser_round_trip = browser_numbers(pack)
    assert isinstance(browser_round_trip, dict)
    assert parse_assessment_pack(browser_round_trip) == browser_round_trip
