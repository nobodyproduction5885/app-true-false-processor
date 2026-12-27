from __future__ import annotations

import json
from pathlib import Path

import pytest

from true_false_processor.workspace_follow_through_store import FollowThroughStore
from true_false_processor.workspace_store import RevisionConflict, WorkspaceStore
from true_false_processor.workspace_studio import StudioValidationError
from true_false_processor.workspace_studio_http import StudioRequestError, WorkspaceStudioApi
from true_false_processor.workspace_studio_service import WorkspaceStudioService


def _api(tmp_path: Path) -> tuple[WorkspaceStore, WorkspaceStudioApi]:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    return store, WorkspaceStudioApi(WorkspaceStudioService(store))


def _create_node_operation() -> dict:
    return {
        "kind": "create_node",
        "target_ids": [],
        "payload": {
            "id": "studio_http_project",
            "kind": "project",
            "title": "Studio HTTP Project",
            "description": "Previewed through the path-free adapter.",
            "parent_id": "projects",
            "order": 900,
        },
        "options": {},
    }


def test_studio_state_is_read_only_and_discloses_authoring_boundaries(tmp_path: Path) -> None:
    store, api = _api(tmp_path)
    workspace_before = store.workspace_path.read_bytes()
    responses_before = store.responses_path.read_bytes()
    follow_before = FollowThroughStore(store).path.read_bytes()

    state = api.state()

    assert state["workspace_revision"] == 1
    assert state["responses_revision"] == 1
    assert state["studio_boundaries"] == {
        "drafts_persist_automatically": False,
        "psychometric_validation": False,
        "scientific_validity": False,
        "population_norms": False,
        "automatic_scoring_generation": False,
    }
    assert store.workspace_path.read_bytes() == workspace_before
    assert store.responses_path.read_bytes() == responses_before
    assert FollowThroughStore(store).path.read_bytes() == follow_before


def test_preview_does_not_persist_and_apply_aligns_owned_revisions(tmp_path: Path) -> None:
    store, api = _api(tmp_path)
    workspace_before = store.workspace_path.read_bytes()
    responses_before = store.responses_path.read_bytes()
    follow_before = FollowThroughStore(store).path.read_bytes()

    preview = api.preview({"operation": _create_node_operation()})

    assert preview["hypothetical"] is True
    assert preview["workspace_revision"] == 1
    assert preview["created_node_ids"] == ["studio_http_project"]
    assert store.workspace_path.read_bytes() == workspace_before
    assert store.responses_path.read_bytes() == responses_before
    assert FollowThroughStore(store).path.read_bytes() == follow_before

    result = api.apply(
        {
            "operation": _create_node_operation(),
            "expected_revision": 1,
            "preview_fingerprint": preview["fingerprint"],
        }
    )

    workspace, responses = store.load()
    follow = FollowThroughStore(store).load()
    assert result["workspace_revision"] == workspace.revision == 2
    assert responses.workspace_revision == 2
    assert follow.workspace_revision == 2
    assert any(node.id == "studio_http_project" for node in workspace.nodes)


def test_adapter_generates_missing_id_and_returns_safe_field_diagnostic(
    tmp_path: Path,
) -> None:
    store, api = _api(tmp_path)
    automatic = _create_node_operation()
    del automatic["payload"]["id"]

    preview = api.preview({"operation": automatic})

    assert preview["created_node_ids"] == ["studio_http_project"]
    assert preview["operation"]["id_mode"] == "automatic"

    invalid = _create_node_operation()
    invalid["payload"]["title"] = ""
    before = store.workspace_path.read_bytes()
    with pytest.raises(StudioValidationError) as captured:
        api.preview({"operation": invalid})

    assert captured.value.to_dict() == {
        "error": "Studio request is invalid.",
        "code": "studio_field_required",
        "field": "node.title",
        "message": "Enter a title.",
        "classification": "blocker",
    }
    assert store.workspace_path.read_bytes() == before


def test_stale_apply_preserves_exact_owned_bytes(tmp_path: Path) -> None:
    store, api = _api(tmp_path)
    preview = api.preview({"operation": _create_node_operation()})

    first = api.apply(
        {
            "operation": _create_node_operation(),
            "expected_revision": 1,
            "preview_fingerprint": preview["fingerprint"],
        }
    )
    assert first["workspace_revision"] == 2

    workspace_before = store.workspace_path.read_bytes()
    responses_before = store.responses_path.read_bytes()
    follow_before = FollowThroughStore(store).path.read_bytes()

    with pytest.raises((ValueError, RevisionConflict), match="revision|stale"):
        api.apply(
            {
                "operation": {
                    **_create_node_operation(),
                    "payload": {
                        **_create_node_operation()["payload"],
                        "id": "another_studio_http_project",
                    },
                },
                "expected_revision": 1,
                "preview_fingerprint": preview["fingerprint"],
            }
        )

    assert store.workspace_path.read_bytes() == workspace_before
    assert store.responses_path.read_bytes() == responses_before
    assert FollowThroughStore(store).path.read_bytes() == follow_before


def test_adapter_rejects_paths_unknown_fields_and_bad_fingerprints(tmp_path: Path) -> None:
    _store, api = _api(tmp_path)

    with pytest.raises(StudioRequestError, match="unsupported fields"):
        api.preview({"operation": _create_node_operation(), "workspace_path": "C:/private"})

    path_operation = _create_node_operation()
    path_operation["target_ids"] = ["../private"]
    with pytest.raises(StudioRequestError, match="path-free structured identifier"):
        api.preview({"operation": path_operation})

    with pytest.raises(StudioRequestError, match="supported Studio operation"):
        api.preview(
            {
                "operation": {
                    "kind": "generate_scoring",
                    "target_ids": [],
                    "payload": {},
                    "options": {},
                }
            }
        )

    with pytest.raises(StudioRequestError, match="SHA-256"):
        api.apply(
            {
                "operation": _create_node_operation(),
                "expected_revision": 1,
                "preview_fingerprint": "not-a-fingerprint",
            }
        )


def test_studio_payload_round_trip_is_json_only() -> None:
    operation = _create_node_operation()
    encoded = json.dumps({"operation": operation}, allow_nan=False)
    decoded = json.loads(encoded)

    assert decoded["operation"] == operation


def test_production_server_declares_fixed_studio_routes() -> None:
    source = (
        Path(__file__).resolve().parents[1] / "src" / "true_false_processor" / "workspace_server.py"
    ).read_text(encoding="utf-8")

    for route in (
        "/api/studio/state",
        "/api/studio/audit",
        "/api/studio/preview",
        "/api/studio/apply",
    ):
        assert route in source
    assert "WorkspaceStudioApi" in source
    assert "WorkspaceStudioService" in source
