from __future__ import annotations

import json
from pathlib import Path

from true_false_processor.workspace_defaults import default_responses, default_workspace
from true_false_processor.workspace_studio import (
    StudioOperation,
    StudioOperationKind,
    preview_studio_operation,
)
from true_false_processor.workspace_validation import (
    parse_workspace,
    parse_workspace_responses,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _read(path: Path) -> tuple[bytes, dict]:
    raw = path.read_bytes()
    parsed = json.loads(raw.decode("utf-8"))
    assert isinstance(parsed, dict)
    return raw, parsed


def test_v020_workspace_remains_read_only_when_used_for_studio_inspection() -> None:
    path = FIXTURES / "workspace-v020.json"
    before, raw = _read(path)

    workspace = parse_workspace(raw)
    responses = default_responses(workspace)
    preview = preview_studio_operation(
        workspace,
        responses,
        StudioOperation(
            kind=StudioOperationKind.CREATE_NODE,
            target_ids=(),
            payload={
                "id": "compatibility_studio_category",
                "kind": "category",
                "title": "Compatibility Studio Category",
                "description": "Hypothetical only.",
                "parent_id": workspace.human_id,
                "order": 900,
            },
            options={},
        ),
    )

    assert preview.hypothetical is True
    assert path.read_bytes() == before


def test_v030_responses_remain_read_only_during_studio_preview() -> None:
    workspace = default_workspace()
    path = FIXTURES / "responses-v030.json"
    before, raw = _read(path)
    responses = parse_workspace_responses(raw, workspace)
    target = next(node for node in workspace.nodes if node.kind.value == "project")

    preview = preview_studio_operation(
        workspace,
        responses,
        StudioOperation(
            kind=StudioOperationKind.CREATE_NODE,
            target_ids=(),
            payload={
                "id": "compatibility_studio_child",
                "kind": "category",
                "title": "Compatibility Studio Child",
                "description": "Hypothetical only.",
                "parent_id": target.id,
                "order": 900,
            },
            options={},
        ),
    )

    assert preview.responses_revision == responses.revision
    assert path.read_bytes() == before


def test_studio_preview_does_not_require_schema_version_bump() -> None:
    workspace = default_workspace()
    responses = default_responses(workspace)

    preview = preview_studio_operation(
        workspace,
        responses,
        StudioOperation(
            kind=StudioOperationKind.CREATE_MEASURE,
            target_ids=(),
            payload={
                "id": "compatibility_studio_measure",
                "title": "Compatibility Studio Measure",
                "description": "Explicit additive authoring without schema migration.",
                "concept_id": "compatibility_studio",
                "group": "Studio",
                "order": 900,
                "attribute_class": "operating_capacity",
                "subject_scope": "person",
                "low_label": "lower compatibility signal",
                "high_label": "higher compatibility signal",
            },
            options={},
        ),
    )

    assert workspace.to_dict()["schema_version"] == "1.0"
    assert responses.to_dict()["schema_version"] == "1.0"
    assert preview.hypothetical is True
