from __future__ import annotations

import http.client
import json
import threading
from pathlib import Path
from typing import Any

from true_false_processor.workspace_follow_through import FollowThroughRecordType
from true_false_processor.workspace_follow_through_store import (
    FollowThroughStore,
    WorkspaceFollowThroughService,
)
from true_false_processor.workspace_server import create_workspace_server
from true_false_processor.workspace_store import WorkspaceStore


def _server(tmp_path: Path):
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    server = create_workspace_server(store, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    return store, server, thread, str(host), int(port)


def _request(
    host: str,
    port: int,
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    *,
    origin: str | None = None,
    content_type: str = "application/json",
) -> tuple[int, Any, dict[str, str]]:
    connection = http.client.HTTPConnection(host, port, timeout=5)
    body = json.dumps(payload) if payload is not None else None
    headers: dict[str, str] = {}
    if payload is not None:
        headers["Content-Type"] = content_type
    if origin is not None:
        headers["Origin"] = origin
    connection.request(method, path, body=body, headers=headers)
    response = connection.getresponse()
    raw = response.read()
    headers_out = {key.casefold(): value for key, value in response.getheaders()}
    status = response.status
    connection.close()
    media_type = headers_out.get("content-type", "")
    value = json.loads(raw) if raw and "json" in media_type else raw
    return status, value, headers_out


def _owned_bytes(store: WorkspaceStore) -> tuple[bytes, bytes, bytes]:
    return (
        store.workspace_path.read_bytes(),
        store.responses_path.read_bytes(),
        FollowThroughStore(store).path.read_bytes(),
    )


def _operation() -> dict[str, Any]:
    return {
        "kind": "create_node",
        "target_ids": [],
        "payload": {
            "id": "studio_security_category",
            "kind": "category",
            "title": "Studio Security Category",
            "description": "Browser-route security fixture.",
            "parent_id": "first_project",
            "order": 900,
        },
        "options": {},
    }


def _existing_question_operation(store: WorkspaceStore) -> tuple[str, dict[str, Any]]:
    workspace, _responses = store.load()
    question_id = next(
        item.id
        for record in workspace.installed_packs
        for item in record.definition_fingerprints
        if item.kind == "question"
    )
    return question_id, {
        "kind": "bulk_questions_tags",
        "target_ids": [question_id],
        "payload": {"add": ["http-impact"], "remove": []},
        "options": {},
    }


def test_studio_read_routes_are_loopback_local_and_no_store(tmp_path: Path) -> None:
    store, server, thread, host, port = _server(tmp_path)
    try:
        before = _owned_bytes(store)
        for path in ("/api/studio/state", "/api/studio/audit"):
            status, payload, headers = _request(host, port, "GET", path)
            assert status == 200
            assert isinstance(payload, dict)
            assert headers.get("cache-control") == "no-store"
            assert "*" not in headers.get("access-control-allow-origin", "")
            assert headers.get("x-content-type-options") == "nosniff"
        assert _owned_bytes(store) == before
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_studio_preview_is_same_origin_and_byte_preserving(tmp_path: Path) -> None:
    store, server, thread, host, port = _server(tmp_path)
    try:
        before = _owned_bytes(store)
        expected_origin = f"http://{host}:{port}"
        status, payload, _headers = _request(
            host,
            port,
            "POST",
            "/api/studio/preview",
            {"operation": _operation()},
            origin=expected_origin,
        )
        assert status == 200
        assert payload["hypothetical"] is True
        assert payload["fingerprint"]
        assert payload["workspace_revision"] == 1
        assert payload["created_node_ids"] == ["studio_security_category"]
        rendered = json.dumps(payload, sort_keys=True)
        assert "Studio Security Category" not in rendered
        assert "Browser-route security fixture" not in rendered
        assert _owned_bytes(store) == before
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_studio_structural_rejection_is_actionable_private_and_byte_preserving(
    tmp_path: Path,
) -> None:
    store, server, thread, host, port = _server(tmp_path)
    try:
        origin = f"http://{host}:{port}"
        invalid = _operation()
        invalid["payload"]["title"] = ""
        invalid["payload"]["description"] = "C:/Private/Synthetic/authoring.json"
        before = _owned_bytes(store)

        status, payload, _headers = _request(
            host,
            port,
            "POST",
            "/api/studio/preview",
            {"operation": invalid},
            origin=origin,
        )

        assert status == 400
        assert payload == {
            "error": "Studio request is invalid.",
            "code": "studio_field_required",
            "field": "node.title",
            "message": "Enter a title.",
            "classification": "blocker",
        }
        assert "Private" not in json.dumps(payload)
        assert _owned_bytes(store) == before
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_cross_origin_preview_is_rejected_without_mutation(tmp_path: Path) -> None:
    store, server, thread, host, port = _server(tmp_path)
    try:
        before = _owned_bytes(store)
        status, payload, headers = _request(
            host,
            port,
            "POST",
            "/api/studio/preview",
            {"operation": _operation()},
            origin="https://not-the-loopback-origin.invalid",
        )
        assert status == 403
        assert isinstance(payload, dict)
        assert "Studio Security Category" not in json.dumps(payload)
        assert "*" not in headers.get("access-control-allow-origin", "")
        assert _owned_bytes(store) == before
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_wrong_media_type_and_path_like_ids_are_rejected_without_mutation(tmp_path: Path) -> None:
    store, server, thread, host, port = _server(tmp_path)
    try:
        origin = f"http://{host}:{port}"
        before = _owned_bytes(store)
        status, _payload, _headers = _request(
            host,
            port,
            "POST",
            "/api/studio/preview",
            {"operation": _operation()},
            origin=origin,
            content_type="text/plain",
        )
        assert status == 400
        assert _owned_bytes(store) == before

        hostile = _operation()
        hostile["target_ids"] = ["../private"]
        status, payload, _headers = _request(
            host,
            port,
            "POST",
            "/api/studio/preview",
            {"operation": hostile},
            origin=origin,
        )
        assert status == 400
        assert "../private" not in json.dumps(payload)
        assert _owned_bytes(store) == before
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_invalid_studio_node_payloads_are_bounded_and_privacy_safe(tmp_path: Path) -> None:
    store, server, thread, host, port = _server(tmp_path)
    try:
        origin = f"http://{host}:{port}"
        sensitive_values = (
            "Private Browser Title",
            "C:/Samples/Demo/definitions.json",
            "private_parent_identifier",
            "private_node_kind",
        )
        invalid_operations: list[dict[str, Any]] = []

        invalid_id = _operation()
        invalid_id["payload"] = {
            **invalid_id["payload"],
            "id": sensitive_values[1],
            "title": sensitive_values[0],
        }
        invalid_operations.append(invalid_id)

        invalid_parent = _operation()
        invalid_parent["payload"] = {
            **invalid_parent["payload"],
            "parent_id": sensitive_values[2],
            "title": sensitive_values[0],
        }
        invalid_operations.append(invalid_parent)

        invalid_kind = _operation()
        invalid_kind["payload"] = {
            **invalid_kind["payload"],
            "kind": sensitive_values[3],
            "title": sensitive_values[0],
        }
        invalid_operations.append(invalid_kind)

        invalid_payload = _operation()
        invalid_payload["payload"] = {
            **invalid_payload["payload"],
            "title": sensitive_values[0],
            "local_path": sensitive_values[1],
        }
        invalid_operations.append(invalid_payload)

        before = _owned_bytes(store)
        for operation in invalid_operations:
            status, payload, _headers = _request(
                host,
                port,
                "POST",
                "/api/studio/preview",
                {"operation": operation},
                origin=origin,
            )
            rendered = json.dumps(payload, sort_keys=True)
            assert status == 400
            assert len(rendered.encode("utf-8")) <= 256
            assert all(value not in rendered for value in sensitive_values)
            assert _owned_bytes(store) == before
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_studio_apply_uses_revision_conflict_and_no_replay_mutation(tmp_path: Path) -> None:
    store, server, thread, host, port = _server(tmp_path)
    try:
        origin = f"http://{host}:{port}"
        status, preview, _headers = _request(
            host,
            port,
            "POST",
            "/api/studio/preview",
            {"operation": _operation()},
            origin=origin,
        )
        assert status == 200
        status, result, _headers = _request(
            host,
            port,
            "POST",
            "/api/studio/apply",
            {
                "operation": _operation(),
                "expected_revision": preview["workspace_revision"],
                "preview_fingerprint": preview["fingerprint"],
            },
            origin=origin,
        )
        assert status == 200
        assert result["workspace_revision"] == 2
        before_replay = _owned_bytes(store)

        status, payload, _headers = _request(
            host,
            port,
            "POST",
            "/api/studio/apply",
            {
                "operation": _operation(),
                "expected_revision": preview["workspace_revision"],
                "preview_fingerprint": preview["fingerprint"],
            },
            origin=origin,
        )
        assert status == 409
        assert "Studio Security Category" not in json.dumps(payload)
        assert _owned_bytes(store) == before_replay
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_relevant_follow_through_drift_returns_409_and_preserves_owned_bytes(
    tmp_path: Path,
) -> None:
    store, server, thread, host, port = _server(tmp_path)
    try:
        origin = f"http://{host}:{port}"
        question_id, operation = _existing_question_operation(store)
        workspace, _responses = store.load()
        question = next(item for item in workspace.questions if item.id == question_id)
        follow_store = FollowThroughStore(store)
        follow_service = WorkspaceFollowThroughService(follow_store)
        follow = follow_store.load()
        saved, record, _event = follow_service.create(
            expected_revision=follow.revision,
            record_type=FollowThroughRecordType.ACTION,
            node_id=question.node_id,
            title="Sensitive HTTP follow-through title",
            linked_question_ids=(question_id,),
            record_id="http_impact_follow",
            occurred_at="2026-08-22T15:00:00Z",
        )
        status, preview, _headers = _request(
            host,
            port,
            "POST",
            "/api/studio/preview",
            {"operation": operation},
            origin=origin,
        )
        assert status == 200
        assert "Sensitive HTTP follow-through title" not in json.dumps(preview)
        follow_service.update(
            record.id,
            expected_revision=saved.revision,
            changes={"tags": ["changed-after-http-preview"]},
            occurred_at="2026-08-22T15:01:00Z",
        )
        before_rejected_apply = _owned_bytes(store)

        status, payload, _headers = _request(
            host,
            port,
            "POST",
            "/api/studio/apply",
            {
                "operation": operation,
                "expected_revision": preview["workspace_revision"],
                "preview_fingerprint": preview["fingerprint"],
            },
            origin=origin,
        )

        assert status == 409
        assert payload == {"error": "Studio preview conflict"}
        assert _owned_bytes(store) == before_rejected_apply
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
