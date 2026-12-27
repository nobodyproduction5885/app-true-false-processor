from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from true_false_processor.schema import SchemaError, load_workspace_pack_schema
from true_false_processor.workspace_defaults import default_responses, default_workspace
from true_false_processor.workspace_models import MeaningWorkspace, WorkspaceAnswer
from true_false_processor.workspace_pack_io import load_assessment_pack, save_assessment_pack
from true_false_processor.workspace_packs import (
    WORKSPACE_PACK_SCHEMA_VERSION,
    apply_pack_install,
    audit_assessment_pack,
    builtin_pack,
    builtin_pack_catalog,
    builtin_pack_documents,
    export_workspace_pack,
    minimal_workspace,
    parse_assessment_pack,
    preview_pack_install,
)


def _definition_snapshot(workspace: MeaningWorkspace) -> dict[str, object]:
    document = workspace.to_dict()
    return {
        "human_id": document["human_id"],
        "nodes": document["nodes"],
        "attributes": document["attributes"],
        "questions": document["questions"],
    }


def test_pack_schema_is_draft_2020_12() -> None:
    schema = load_workspace_pack_schema()
    Draft202012Validator.check_schema(schema)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert WORKSPACE_PACK_SCHEMA_VERSION == "1.0"


def test_builtin_catalog_is_local_deterministic_and_transparent() -> None:
    first = builtin_pack_catalog()
    second = builtin_pack_catalog()

    assert first == second
    assert {item["pack_id"] for item in first} == {
        "core_meaning_workspace",
        "personal_operating_profile",
        "portfolio_fit",
        "project_health",
    }
    assert all(item["content_sha256"] and len(item["content_sha256"]) == 64 for item in first)
    assert all(item["question_count"] > 0 for item in first)


def test_builtin_packs_validate_hash_and_audit_cleanly() -> None:
    for pack in builtin_pack_documents():
        parsed = parse_assessment_pack(pack)
        audit = audit_assessment_pack(parsed)
        assert parsed["content_sha256"] == pack["content_sha256"]
        assert audit.warning_count == 0
        assert audit.to_dict()["limitations"]


def test_pack_tampering_is_rejected() -> None:
    pack = json.loads(json.dumps(builtin_pack("project_health")))
    pack["title"] = "Tampered title"

    with pytest.raises(SchemaError, match="content_sha256"):
        parse_assessment_pack(pack)


def test_minimal_workspace_contains_only_protected_structure() -> None:
    workspace = minimal_workspace(created_at="2026-08-10T00:00:00Z")

    assert [node.id for node in workspace.nodes] == ["human", "projects"]
    assert workspace.attributes == ()
    assert workspace.questions == ()


def test_core_pack_reproduces_v050_default_definitions() -> None:
    minimal = minimal_workspace(created_at="2026-08-10T00:00:00Z")
    responses = default_responses(minimal)
    pack = builtin_pack("core_meaning_workspace")
    preview = preview_pack_install(minimal, responses, pack, source_kind="builtin")
    installed = apply_pack_install(
        minimal,
        responses,
        pack,
        expected_workspace_revision=minimal.revision,
        expected_responses_revision=responses.revision,
        preview_fingerprint=preview.fingerprint,
        source_kind="builtin",
        installed_at="2026-08-10T00:05:00Z",
    )

    assert _definition_snapshot(installed.workspace) == _definition_snapshot(default_workspace())
    assert installed.provenance.pack_id == "core_meaning_workspace"
    assert installed.provenance.root_node_ids == (
        "personal_profile",
        "portfolio_review",
        "first_project",
    )


def test_pack_preview_is_bound_to_response_revision() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)
    pack = builtin_pack("project_health")
    preview = preview_pack_install(workspace, responses, pack, source_kind="builtin")
    newer = replace(responses, revision=responses.revision + 1)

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


def test_pack_install_is_definition_only() -> None:
    workspace = default_workspace()
    responses = replace(
        default_responses(workspace),
        values={"personal_explore": WorkspaceAnswer.TRUE},
        revision=9,
    )
    original = responses.to_dict()
    pack = builtin_pack("project_health")
    preview = preview_pack_install(workspace, responses, pack, source_kind="builtin")
    result = apply_pack_install(
        workspace,
        responses,
        pack,
        expected_workspace_revision=workspace.revision,
        expected_responses_revision=responses.revision,
        preview_fingerprint=preview.fingerprint,
        source_kind="builtin",
    )

    assert responses.to_dict() == original
    assert result.workspace.questions
    assert result.preview.new_question_count > 0


def test_exported_pack_contains_definitions_only() -> None:
    workspace = default_workspace()
    pack = export_workspace_pack(
        workspace,
        node_ids=("first_project",),
        pack_id="local_project_pack",
        pack_version="1.0.0",
        title="Local Project Pack",
        purpose="Reuse a transparent project-health definition.",
        limitations=("Structural self-report content only.",),
        created_at="2026-08-10T00:00:00Z",
    )
    rendered = json.dumps(pack, sort_keys=True)

    for forbidden in (
        '"values"',
        '"events"',
        '"review_sessions"',
        '"snapshots"',
        '"scorecard"',
    ):
        assert forbidden not in rendered
    assert parse_assessment_pack(pack) == pack


def test_pack_io_is_canonical_and_round_trips(tmp_path: Path) -> None:
    pack = builtin_pack("personal_operating_profile")
    path = save_assessment_pack(pack, tmp_path / "personal.pack.json")

    assert path.read_text(encoding="utf-8") == json.dumps(pack, indent=2, sort_keys=True) + "\n"
    assert load_assessment_pack(path) == pack
