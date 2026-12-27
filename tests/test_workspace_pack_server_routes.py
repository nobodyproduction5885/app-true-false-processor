from __future__ import annotations

import http.client
import json
import threading
from pathlib import Path
from typing import Any

from true_false_processor.workspace_defaults import default_responses
from true_false_processor.workspace_packs import builtin_pack, minimal_workspace
from true_false_processor.workspace_server import create_workspace_server
from true_false_processor.workspace_store import (
    RESPONSES_FILENAME,
    WORKSPACE_FILENAME,
    WorkspaceStore,
)


def _store(directory: Path) -> WorkspaceStore:
    directory.mkdir(parents=True)
    workspace = minimal_workspace(created_at="2026-08-10T00:00:00Z")
    responses = default_responses(workspace)
    (directory / WORKSPACE_FILENAME).write_text(
        json.dumps(workspace.to_dict(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (directory / RESPONSES_FILENAME).write_text(
        json.dumps(responses.to_dict(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return WorkspaceStore(directory)


def _request(
    host: str,
    port: int,
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    *,
    origin: str | None = None,
) -> tuple[int, dict[str, Any] | bytes, dict[str, str]]:
    connection = http.client.HTTPConnection(host, port, timeout=5)
    headers: dict[str, str] = {}
    body: str | None = None
    if payload is not None:
        body = json.dumps(payload)
        headers["Content-Type"] = "application/json"
    if origin is not None:
        headers["Origin"] = origin
    connection.request(method, path, body=body, headers=headers)
    response = connection.getresponse()
    content = response.read()
    response_headers = {key.casefold(): value for key, value in response.getheaders()}
    status = response.status
    connection.close()
    if "application/json" in response_headers.get("content-type", ""):
        decoded = json.loads(content)
        assert isinstance(decoded, dict)
        return status, decoded, response_headers
    return status, content, response_headers


def test_pack_routes_cover_catalog_inspect_preview_install_and_status(tmp_path: Path) -> None:
    store = _store(tmp_path / "workspace")
    server = create_workspace_server(store, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    origin = f"http://{host}:{port}"
    pack = builtin_pack("core_meaning_workspace")
    try:
        status, catalog, _headers = _request(host, port, "GET", "/api/packs")
        assert status == 200
        assert {item["pack_id"] for item in catalog["packs"]} >= {"core_meaning_workspace"}

        status, inspection, _headers = _request(
            host,
            port,
            "POST",
            "/api/packs/inspect",
            {"pack": pack},
            origin=origin,
        )
        assert status == 200
        assert inspection["pack"]["pack_id"] == "core_meaning_workspace"

        status, preview, _headers = _request(
            host,
            port,
            "POST",
            "/api/packs/preview",
            {"pack": pack, "source_kind": "builtin", "bindings": {}},
            origin=origin,
        )
        assert status == 200
        workspace, responses = store.load()

        status, result, _headers = _request(
            host,
            port,
            "POST",
            "/api/packs/install",
            {
                "pack": pack,
                "source_kind": "builtin",
                "bindings": {},
                "expected_workspace_revision": workspace.revision,
                "expected_responses_revision": responses.revision,
                "preview_fingerprint": preview["fingerprint"],
                "installed_at": "2026-08-10T00:05:00Z",
            },
            origin=origin,
        )
        assert status == 201
        assert result["provenance"]["pack_id"] == "core_meaning_workspace"

        status, pack_status, _headers = _request(host, port, "GET", "/api/packs/status")
        assert status == 200
        assert pack_status["installed_packs"][0]["pack_id"] == "core_meaning_workspace"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_pack_routes_are_path_free_bounded_and_same_origin(tmp_path: Path) -> None:
    store = _store(tmp_path / "workspace")
    server = create_workspace_server(store, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    correct_origin = f"http://{host}:{port}"
    workspace_before = store.workspace_path.read_bytes()
    responses_before = store.responses_path.read_bytes()
    try:
        status, rejected, headers = _request(
            host,
            port,
            "POST",
            "/api/packs/inspect",
            {"pack_path": "C:\\private\\pack.json"},
            origin=correct_origin,
        )
        assert status == 400
        assert "pack" in rejected["error"]
        assert "access-control-allow-origin" not in headers

        status, rejected, _headers = _request(
            host,
            port,
            "POST",
            "/api/packs/preview",
            {"pack": builtin_pack("project_health")},
            origin="https://unexpected.example",
        )
        assert status == 403
        assert "cross-origin" in rejected["error"]

        status, rejected, _headers = _request(
            host,
            port,
            "POST",
            "/api/packs/install",
            {"pack": builtin_pack("project_health"), "expected_workspace_revision": True},
            origin=correct_origin,
        )
        assert status == 400
        assert "revision" in rejected["error"]

        status, _payload, _headers = _request(host, port, "POST", "/api/packs/restore", {})
        assert status == 404
        assert store.workspace_path.read_bytes() == workspace_before
        assert store.responses_path.read_bytes() == responses_before
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_pack_export_and_audit_routes_are_definition_only(tmp_path: Path) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    server = create_workspace_server(store, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    origin = f"http://{host}:{port}"
    try:
        status, exported, _headers = _request(
            host,
            port,
            "POST",
            "/api/packs/export",
            {
                "node_ids": ["first_project"],
                "pack_id": "browser_project_pack",
                "pack_version": "1.0.0",
                "title": "Browser Project Pack",
                "purpose": "Reuse transparent project definitions.",
                "limitations": ["Structural self-report content only."],
                "created_at": "2026-08-10T00:00:00Z",
            },
            origin=origin,
        )
        assert status == 200
        assert exported["pack_id"] == "browser_project_pack"
        rendered = json.dumps(exported)
        assert '"values"' not in rendered
        assert '"events"' not in rendered

        status, audit, _headers = _request(
            host,
            port,
            "POST",
            "/api/packs/audit",
            {"pack": exported},
            origin=origin,
        )
        assert status == 200
        assert audit["status"] == "clean"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
