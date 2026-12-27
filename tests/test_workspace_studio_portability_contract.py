from __future__ import annotations

import json
from pathlib import Path

from true_false_processor.workspace_backup import (
    create_workspace_backup,
    restore_workspace_backup,
)
from true_false_processor.workspace_defaults import default_responses, default_workspace
from true_false_processor.workspace_packs import export_workspace_pack
from true_false_processor.workspace_store import WorkspaceStore
from true_false_processor.workspace_studio import (
    StudioOperation,
    StudioOperationKind,
    apply_studio_operation,
    preview_studio_operation,
)
from true_false_processor.workspace_templates import export_workspace_template


def _apply(workspace, responses, operation):
    preview = preview_studio_operation(workspace, responses, operation)
    return apply_studio_operation(
        workspace,
        responses,
        operation,
        expected_revision=workspace.revision,
        preview_fingerprint=preview.fingerprint,
    ).workspace


def _studio_workspace():
    workspace = default_workspace()
    responses = default_responses(workspace)
    workspace = _apply(
        workspace,
        responses,
        StudioOperation(
            kind=StudioOperationKind.CREATE_NODE,
            target_ids=(),
            payload={
                "id": "studio_portable_project",
                "kind": "project",
                "title": "Studio Portable Project",
                "description": "Definition-only portability fixture.",
                "parent_id": "projects",
                "order": 980,
            },
            options={},
        ),
    )
    responses = default_responses(workspace)
    workspace = _apply(
        workspace,
        responses,
        StudioOperation(
            kind=StudioOperationKind.CREATE_NODE,
            target_ids=(),
            payload={
                "id": "studio_portable_category",
                "kind": "category",
                "title": "Studio Portable Category",
                "description": "Definition-only portability category.",
                "parent_id": "studio_portable_project",
                "order": 10,
            },
            options={},
        ),
    )
    responses = default_responses(workspace)
    workspace = _apply(
        workspace,
        responses,
        StudioOperation(
            kind=StudioOperationKind.CREATE_MEASURE,
            target_ids=(),
            payload={
                "id": "studio_portable_measure",
                "title": "Studio Portable Measure",
                "description": "A reusable project measure.",
                "concept_id": "studio_portable",
                "group": "Studio",
                "order": 980,
                "attribute_class": "project_health",
                "subject_scope": "project",
                "low_label": "lower portable signal",
                "high_label": "higher portable signal",
            },
            options={},
        ),
    )
    responses = default_responses(workspace)
    workspace = _apply(
        workspace,
        responses,
        StudioOperation(
            kind=StudioOperationKind.CREATE_QUESTION,
            target_ids=(),
            payload={
                "id": "studio_portable_question",
                "node_id": "studio_portable_category",
                "text": "The Studio portability definition is explicit.",
                "description": "Reusable definition-only Studio question.",
                "order": 10,
                "active": True,
                "tags": ["studio", "portable"],
                "subject_scope": "project",
                "temporal_class": "current_state",
                "review_cadence_days": 30,
                "true_answer_text": "Yes",
                "false_answer_text": "No",
                "contributions": [
                    {
                        "attribute_id": "studio_portable_measure",
                        "true_points": 2,
                        "false_points": -2,
                        "role": "primary",
                        "rationale": "Direct reusable Studio definition.",
                        "true_explanation": "True supports the reusable signal.",
                        "false_explanation": "False constrains the reusable signal.",
                    }
                ],
            },
            options={},
        ),
    )
    return workspace, default_responses(workspace)


def test_studio_definitions_export_through_existing_template_contract() -> None:
    workspace, _responses = _studio_workspace()

    template = export_workspace_template(
        workspace,
        node_id="studio_portable_project",
        title="Studio Portable Template",
        created_at="2026-08-14T00:00:00Z",
    )
    serialized = json.dumps(template, sort_keys=True).casefold()

    assert template["root_node_id"] == "studio_portable_project"
    assert any(item["id"] == "studio_portable_question" for item in template["questions"])
    assert any(item["id"] == "studio_portable_measure" for item in template["attributes"])
    for forbidden in (
        "responses",
        "response_events",
        "review_sessions",
        "snapshots",
        "follow-through",
        "follow_through",
        "observations",
    ):
        assert forbidden not in serialized


def test_studio_definitions_export_through_existing_pack_contract() -> None:
    workspace, _responses = _studio_workspace()

    pack = export_workspace_pack(
        workspace,
        node_ids=("studio_portable_project",),
        pack_id="studio_portable_pack",
        pack_version="1.0.0",
        title="Studio Portable Pack",
        purpose="Definition-only Studio portability contract.",
        limitations=("Not psychometric validation.",),
        created_at="2026-08-14T00:00:00Z",
    )
    serialized = json.dumps(pack, sort_keys=True).casefold()

    assert pack["pack_id"] == "studio_portable_pack"
    assert "studio_portable_question" in serialized
    assert "studio_portable_measure" in serialized
    for forbidden in (
        "responses",
        "response_events",
        "review_sessions",
        "snapshots",
        "follow-through",
        "follow_through",
        "observations",
    ):
        assert forbidden not in serialized


def test_studio_definitions_round_trip_through_complete_backup(tmp_path: Path) -> None:
    workspace, responses = _studio_workspace()
    source = WorkspaceStore(tmp_path / "source")
    source.directory.mkdir(parents=True, exist_ok=True)
    source.workspace_path.write_text(
        json.dumps(workspace.to_dict(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    source.responses_path.write_text(
        json.dumps(responses.to_dict(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    from true_false_processor.workspace_follow_through_store import FollowThroughStore

    FollowThroughStore(source).initialize(updated_at=workspace.updated_at)
    backup = tmp_path / "studio.tfp-backup.zip"

    inspection = create_workspace_backup(source, backup, created_at="2026-08-14T00:00:00Z")
    restored = restore_workspace_backup(backup, tmp_path / "restored")
    restored_workspace, _restored_responses = restored.load()

    assert inspection.workspace_revision == workspace.revision
    assert any(item.id == "studio_portable_project" for item in restored_workspace.nodes)
    assert any(item.id == "studio_portable_measure" for item in restored_workspace.attributes)
    assert any(item.id == "studio_portable_question" for item in restored_workspace.questions)
