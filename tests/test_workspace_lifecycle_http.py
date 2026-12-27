from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from true_false_processor.workspace_lifecycle_http import WorkspaceLifecycleApi
from true_false_processor.workspace_lifecycle_service import WorkspaceLifecycleService
from true_false_processor.workspace_store import WorkspaceStore


def _api(tmp_path: Path) -> WorkspaceLifecycleApi:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    return WorkspaceLifecycleApi(WorkspaceLifecycleService(store))


def test_search_and_preview_are_read_only(tmp_path: Path) -> None:
    api = _api(tmp_path)
    store = api.service.store
    workspace_before = store.workspace_path.read_bytes()
    responses_before = store.responses_path.read_bytes()

    search = api.search({"q": ["clarity"], "type": ["measure", "question"]})
    preview = api.preview(
        {
            "operation": {
                "operation_version": "1.0",
                "kind": "update_node",
                "target_id": "first_project",
                "changes": {"title": "Renamed Project"},
                "options": {},
            }
        }
    )

    assert search["result_count"] > 0
    assert len(preview["fingerprint"]) == 64
    assert store.workspace_path.read_bytes() == workspace_before
    assert store.responses_path.read_bytes() == responses_before


def test_apply_requires_exact_preview_and_revision(tmp_path: Path) -> None:
    api = _api(tmp_path)
    operation = {
        "operation_version": "1.0",
        "kind": "update_node",
        "target_id": "first_project",
        "changes": {"title": "Renamed Project"},
        "options": {},
    }
    preview = api.preview({"operation": operation})
    result = api.apply(
        {
            "operation": operation,
            "expected_revision": 1,
            "preview_fingerprint": preview["fingerprint"],
        }
    )
    workspace, responses = api.service.store.load()

    assert result["workspace_revision"] == 2
    assert (
        next(node for node in workspace.nodes if node.id == "first_project").title
        == "Renamed Project"
    )
    assert responses.workspace_revision == workspace.revision

    with pytest.raises(ValueError, match="revision conflict"):
        api.apply(
            {
                "operation": operation,
                "expected_revision": 1,
                "preview_fingerprint": preview["fingerprint"],
            }
        )


def test_template_import_uses_inline_content_not_a_server_path(tmp_path: Path) -> None:
    api = _api(tmp_path)
    template = api.template_export({"node_id": "first_project", "title": "Reusable Project"})
    preview = api.template_import_preview({"template": template, "parent_id": "projects"})
    result = api.template_import(
        {
            "template": template,
            "parent_id": "projects",
            "expected_revision": 1,
            "preview_fingerprint": preview["fingerprint"],
        }
    )

    assert result["root_node_id"] != "first_project"
    with pytest.raises(ValueError, match="template must be a JSON object"):
        api.template_import_preview(
            {"template_path": "C:\\secret\\template.json", "parent_id": "projects"}
        )


def test_browser_backup_is_download_only_and_contains_no_unrelated_files(tmp_path: Path) -> None:
    api = _api(tmp_path)
    (api.service.store.directory / "owner-notes.txt").write_text("preserve", encoding="utf-8")

    content, report = api.backup_bytes()
    with zipfile.ZipFile(io.BytesIO(content), "r") as archive:
        names = set(archive.namelist())

    assert {"manifest.json", "workspace.json", "responses.json"} <= names
    assert "owner-notes.txt" not in names
    assert len(report["archive_sha256"]) == 64


def test_api_rejects_client_file_path_and_invalid_revision_shapes(tmp_path: Path) -> None:
    api = _api(tmp_path)
    with pytest.raises(ValueError, match="expected_revision"):
        api.clone({"node_id": "first_project", "expected_revision": True})
    with pytest.raises(ValueError, match="operation must be a JSON object"):
        api.preview({"operation_path": "../operation.json"})
