from __future__ import annotations

import http.client
import io
import json
import threading
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from http import HTTPStatus
from pathlib import Path
from typing import Any

from true_false_processor.workspace_follow_through_store import FollowThroughStore
from true_false_processor.workspace_server import create_workspace_server
from true_false_processor.workspace_snapshots import save_workspace_snapshot
from true_false_processor.workspace_store import WorkspaceStore


def _request(
    host: str,
    port: int,
    method: str,
    path: str,
    *,
    payload: dict[str, Any] | None = None,
    origin: str | None = None,
) -> tuple[int, dict[str, str], bytes]:
    body = None
    headers: dict[str, str] = {}
    if payload is not None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        headers["Content-Type"] = "application/json"
        headers["Content-Length"] = str(len(body))
    if origin is not None:
        headers["Origin"] = origin
    connection = http.client.HTTPConnection(host, port, timeout=5)
    try:
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        response_headers = {key.casefold(): value for key, value in response.getheaders()}
        return response.status, response_headers, response.read()
    finally:
        connection.close()


def _json(body: bytes) -> dict[str, Any]:
    value = json.loads(body.decode("utf-8"))
    assert isinstance(value, dict)
    return value


@contextmanager
def _running_server(tmp_path: Path) -> Iterator[tuple[WorkspaceStore, str, int]]:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    server = create_workspace_server(store, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host = str(server.server_address[0])
    port = int(server.server_address[1])
    try:
        yield store, host, port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_fixed_lifecycle_routes_are_integrated_into_the_real_server(tmp_path: Path) -> None:
    with _running_server(tmp_path) as (store, host, port):
        status, headers, body = _request(
            host,
            port,
            "GET",
            "/api/search?q=clarity&type=measure&type=question&archived=false",
        )
        assert status == HTTPStatus.OK
        assert headers["cache-control"] == "no-store"
        search = _json(body)
        assert search["result_count"] > 0
        assert {item["entity_type"] for item in search["results"]} <= {
            "node",
            "measure",
            "question",
        }

        operation = {
            "operation_version": "1.0",
            "kind": "update_node",
            "target_id": "first_project",
            "changes": {"title": "Lifecycle Route Project"},
            "options": {},
        }
        status, _headers, body = _request(
            host,
            port,
            "POST",
            "/api/lifecycle/preview",
            payload={"operation": operation},
        )
        assert status == HTTPStatus.OK
        preview = _json(body)
        assert len(preview["fingerprint"]) == 64

        status, _headers, body = _request(
            host,
            port,
            "POST",
            "/api/lifecycle/apply",
            payload={
                "operation": operation,
                "expected_revision": 1,
                "preview_fingerprint": preview["fingerprint"],
            },
        )
        assert status == HTTPStatus.OK
        applied = _json(body)
        assert applied["workspace_revision"] == 2
        workspace, responses = store.load()
        assert next(node for node in workspace.nodes if node.id == "first_project").title == (
            "Lifecycle Route Project"
        )
        assert responses.workspace_revision == workspace.revision

        status, _headers, body = _request(
            host,
            port,
            "POST",
            "/api/clone",
            payload={
                "node_id": "first_project",
                "parent_id": "projects",
                "title": "Cloned Route Project",
                "expected_revision": workspace.revision,
            },
        )
        assert status == HTTPStatus.CREATED
        cloned = _json(body)
        assert cloned["root_node_id"] != "first_project"

        workspace, _responses = store.load()
        status, _headers, body = _request(
            host,
            port,
            "POST",
            "/api/templates/export",
            payload={"node_id": "first_project", "title": "Reusable Route Project"},
        )
        assert status == HTTPStatus.OK
        template = _json(body)
        assert template["schema_version"] == "1.0"
        assert "responses" not in template
        assert "events" not in template
        assert "review_sessions" not in template

        status, _headers, body = _request(
            host,
            port,
            "POST",
            "/api/templates/import-preview",
            payload={"template": template, "parent_id": "projects"},
        )
        assert status == HTTPStatus.OK
        import_preview = _json(body)
        assert len(import_preview["fingerprint"]) == 64

        status, _headers, body = _request(
            host,
            port,
            "POST",
            "/api/templates/import",
            payload={
                "template": template,
                "parent_id": "projects",
                "expected_revision": workspace.revision,
                "preview_fingerprint": import_preview["fingerprint"],
            },
        )
        assert status == HTTPStatus.CREATED
        imported = _json(body)
        assert imported["root_node_id"] not in {"first_project", cloned["root_node_id"]}

        status, headers, body = _request(host, port, "GET", "/api/backup")
        assert status == HTTPStatus.OK
        assert headers["content-type"] == "application/zip"
        assert "attachment" in headers["content-disposition"]
        with zipfile.ZipFile(io.BytesIO(body), "r") as archive:
            assert {"manifest.json", "workspace.json", "responses.json"} <= set(archive.namelist())


def test_lifecycle_routes_preserve_security_and_path_free_boundaries(tmp_path: Path) -> None:
    with _running_server(tmp_path) as (store, host, port):
        workspace_before = store.workspace_path.read_bytes()
        responses_before = store.responses_path.read_bytes()
        origin = f"http://{host}:{port}"

        operation = {
            "operation_version": "1.0",
            "kind": "update_node",
            "target_id": "first_project",
            "changes": {"title": "Rejected Cross Origin"},
            "options": {},
        }
        status, headers, body = _request(
            host,
            port,
            "POST",
            "/api/lifecycle/preview",
            payload={"operation": operation},
            origin="http://example.invalid",
        )
        assert status == HTTPStatus.FORBIDDEN
        assert "access-control-allow-origin" not in headers
        assert "cross-origin" in str(_json(body)["error"]).casefold()

        status, _headers, body = _request(
            host,
            port,
            "POST",
            "/api/templates/import-preview",
            payload={"template_path": "C:\\private\\template.json", "parent_id": "projects"},
            origin=origin,
        )
        assert status == HTTPStatus.BAD_REQUEST
        assert "template" in str(_json(body)["error"]).casefold()

        status, _headers, _body = _request(
            host,
            port,
            "POST",
            "/api/restore",
            payload={"backup_path": "../backup.zip", "destination": "C:\\restore"},
            origin=origin,
        )
        assert status == HTTPStatus.NOT_FOUND

        status, _headers, _body = _request(
            host,
            port,
            "GET",
            "/api/search?node_id=..%2F&type=question",
        )
        assert status == HTTPStatus.BAD_REQUEST

        assert store.workspace_path.read_bytes() == workspace_before
        assert store.responses_path.read_bytes() == responses_before


def test_relevant_snapshot_addition_returns_409_and_preserves_owned_bytes(
    tmp_path: Path,
) -> None:
    with _running_server(tmp_path) as (store, host, port):
        workspace, _responses = store.load()
        question = next(item for item in workspace.questions if item.id == "personal_explore")
        operation = {
            "operation_version": "1.0",
            "kind": "update_question",
            "target_id": question.id,
            "changes": {"description": "Private draft description"},
            "options": {},
        }
        status, _headers, body = _request(
            host,
            port,
            "POST",
            "/api/lifecycle/preview",
            payload={"operation": operation},
        )
        assert status == HTTPStatus.OK
        preview = _json(body)
        save_workspace_snapshot(
            store,
            node_id=question.node_id,
            label="Private relevant route snapshot",
            created_at="2026-08-22T16:00:00Z",
        )
        snapshot_directory = store.directory / "snapshots"
        follow_path = FollowThroughStore(store).path
        before = (
            store.workspace_path.read_bytes(),
            store.responses_path.read_bytes(),
            follow_path.read_bytes(),
            {path.name: path.read_bytes() for path in snapshot_directory.glob("*.json")},
        )

        status, _headers, body = _request(
            host,
            port,
            "POST",
            "/api/lifecycle/apply",
            payload={
                "operation": operation,
                "expected_revision": preview["workspace_revision"],
                "preview_fingerprint": preview["fingerprint"],
            },
        )

        error = _json(body)
        assert status == HTTPStatus.CONFLICT
        assert "conflict" in str(error["error"]).casefold()
        assert "Private" not in json.dumps(error)
        assert str(store.directory) not in json.dumps(error)
        assert (
            store.workspace_path.read_bytes(),
            store.responses_path.read_bytes(),
            follow_path.read_bytes(),
            {path.name: path.read_bytes() for path in snapshot_directory.glob("*.json")},
        ) == before


def test_destination_snapshot_addition_returns_409_without_private_content(
    tmp_path: Path,
) -> None:
    with _running_server(tmp_path) as (store, host, port):
        operation = {
            "operation_version": "1.0",
            "kind": "update_question",
            "target_id": "first_project_q_clarity_next",
            "changes": {
                "node_id": "first_project_momentum",
                "description": "Private submitted destination description",
            },
            "options": {},
        }
        source_snapshot, _path = save_workspace_snapshot(
            store,
            node_id="first_project_clarity",
            label="Private source route snapshot",
            created_at="2026-08-24T14:00:00Z",
        )
        destination_snapshot, _path = save_workspace_snapshot(
            store,
            node_id="first_project_momentum",
            label="Private destination route snapshot",
            created_at="2026-08-24T14:01:00Z",
        )
        status, _headers, body = _request(
            host,
            port,
            "POST",
            "/api/lifecycle/preview",
            payload={"operation": operation},
        )
        assert status == HTTPStatus.OK
        preview = _json(body)
        assert {source_snapshot.snapshot_id, destination_snapshot.snapshot_id} <= set(
            preview["affected_snapshot_ids"]
        )
        rendered_preview = json.dumps(preview, sort_keys=True)
        assert "Private submitted destination description" not in rendered_preview
        assert "Private source route snapshot" not in rendered_preview
        assert "Private destination route snapshot" not in rendered_preview
        assert str(store.directory) not in rendered_preview

        save_workspace_snapshot(
            store,
            node_id="first_project_momentum",
            label="Private late route destination snapshot",
            created_at="2026-08-24T14:02:00Z",
        )
        snapshot_directory = store.directory / "snapshots"
        follow_path = FollowThroughStore(store).path
        before = (
            store.workspace_path.read_bytes(),
            store.responses_path.read_bytes(),
            follow_path.read_bytes(),
            {path.name: path.read_bytes() for path in snapshot_directory.glob("*.json")},
        )

        status, _headers, body = _request(
            host,
            port,
            "POST",
            "/api/lifecycle/apply",
            payload={
                "operation": operation,
                "expected_revision": preview["workspace_revision"],
                "preview_fingerprint": preview["fingerprint"],
            },
        )

        error = _json(body)
        rendered_error = json.dumps(error, sort_keys=True)
        assert status == HTTPStatus.CONFLICT
        assert "conflict" in str(error["error"]).casefold()
        assert "Private" not in rendered_error
        assert str(store.directory) not in rendered_error
        assert (
            store.workspace_path.read_bytes(),
            store.responses_path.read_bytes(),
            follow_path.read_bytes(),
            {path.name: path.read_bytes() for path in snapshot_directory.glob("*.json")},
        ) == before
