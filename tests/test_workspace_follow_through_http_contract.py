from __future__ import annotations

import http.client
import json
import socket
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from pytest import MonkeyPatch

import true_false_processor.workspace_follow_through_http as follow_http_module
from true_false_processor.workspace_follow_through import FollowThroughRecordType
from true_false_processor.workspace_follow_through_http import WorkspaceFollowThroughApi
from true_false_processor.workspace_follow_through_store import (
    FOLLOW_THROUGH_FILENAME,
    FollowThroughStore,
    WorkspaceFollowThroughService,
)
from true_false_processor.workspace_models import (
    ReviewMode,
    ReviewSession,
    ReviewSessionStatus,
)
from true_false_processor.workspace_server import create_workspace_server
from true_false_processor.workspace_snapshots import save_workspace_snapshot
from true_false_processor.workspace_store import WorkspaceStore


def _request(
    host: str,
    port: int,
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    *,
    origin: str | None = None,
    content_type: str = "application/json",
) -> tuple[int, dict[str, Any], dict[str, str]]:
    connection = http.client.HTTPConnection(host, port, timeout=5)
    body: str | None = None
    headers: dict[str, str] = {}
    if payload is not None:
        body = json.dumps(payload)
        headers["Content-Type"] = content_type
    if origin is not None:
        headers["Origin"] = origin
    connection.request(method, path, body=body, headers=headers)
    response = connection.getresponse()
    content = response.read()
    response_headers = {key.casefold(): value for key, value in response.getheaders()}
    connection.close()
    decoded = json.loads(content)
    assert isinstance(decoded, dict)
    return response.status, decoded, response_headers


def _raw_request(
    host: str,
    port: int,
    method: str,
    path: str,
    body: bytes | None = None,
    *,
    origin: str | None = None,
    content_type: str | None = None,
) -> tuple[int, bytes, dict[str, str]]:
    connection = http.client.HTTPConnection(host, port, timeout=5)
    headers: dict[str, str] = {}
    if content_type is not None:
        headers["Content-Type"] = content_type
    if origin is not None:
        headers["Origin"] = origin
    connection.request(method, path, body=body, headers=headers)
    response = connection.getresponse()
    content = response.read()
    response_headers = {key.casefold(): value for key, value in response.getheaders()}
    connection.close()
    return response.status, content, response_headers


def _authority_request(
    host: str,
    port: int,
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    headers: tuple[tuple[str, str], ...] = (),
) -> tuple[int, bytes, dict[str, str]]:
    connection = http.client.HTTPConnection(host, port, timeout=5)
    connection.putrequest(method, path, skip_host=True)
    if body is not None and not any(key.casefold() == "content-length" for key, _ in headers):
        connection.putheader("Content-Length", str(len(body)))
    for key, value in headers:
        connection.putheader(key, value)
    connection.endheaders(body)
    response = connection.getresponse()
    content = response.read()
    response_headers = {key.casefold(): value for key, value in response.getheaders()}
    status = response.status
    connection.close()
    return status, content, response_headers


def _server(tmp_path: Path) -> tuple[WorkspaceStore, object, threading.Thread, str, int]:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    server = create_workspace_server(store, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    return store, server, thread, host, port


def _install_review_sessions(store: WorkspaceStore) -> tuple[str, str]:
    workspace, responses = store.load()
    question_id = workspace.questions[0].id
    sessions = tuple(
        ReviewSession(
            id=session_id,
            node_id=workspace.human_id,
            node_path=(workspace.human_id,),
            mode=ReviewMode.ALL,
            question_ids=(question_id,),
            started_at=f"2026-08-{day:02d}T00:00:00Z",
            start_response_revision=1,
            status=ReviewSessionStatus.COMPLETED,
            completed_at=f"2026-08-{day:02d}T01:00:00Z",
            end_response_revision=2,
            unanswered_count=1,
        )
        for session_id, day in (("review_one", 10), ("review_two", 11))
    )
    store.save_responses(
        replace(responses, review_sessions=sessions),
        expected_revision=responses.revision,
    )
    return "review_one", "review_two"


def test_list_and_export_use_one_follow_through_revision(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    workspace_store = WorkspaceStore(tmp_path / "workspace")
    workspace_store.initialize()
    workspace = workspace_store.load()[0]
    follow_store = FollowThroughStore(workspace_store)
    service = WorkspaceFollowThroughService(follow_store)
    service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.ACTION,
        node_id=workspace.human_id,
        title="Single-read response",
        occurred_at="2026-08-12T00:00:00Z",
        record_id="follow_consistent",
    )
    api = WorkspaceFollowThroughApi(service)
    original_load = follow_store.load
    load_count = 0

    def counted_load() -> Any:
        nonlocal load_count
        load_count += 1
        return original_load()

    monkeypatch.setattr(follow_store, "load", counted_load)
    listed = api.list({})
    assert load_count == 1
    assert listed["follow_through_revision"] == 2
    assert listed["record_count"] == 1
    assert listed["status_counts"]["planned"] == 1
    assert [item["id"] for item in listed["records"]] == ["follow_consistent"]

    original_context_load = follow_store.load_with_context

    def counted_context_load() -> Any:
        nonlocal load_count
        load_count += 1
        return original_context_load()

    monkeypatch.setattr(follow_store, "load_with_context", counted_context_load)
    load_count = 0
    exported = api.export({"record_id": ["follow_consistent"], "format": ["json"]})
    assert load_count == 1
    assert exported["follow_through_revision"] == 2
    assert exported["record_count"] == 1
    assert [item["id"] for item in exported["records"]] == ["follow_consistent"]
    assert len(exported["events"]) == 1


def test_direct_export_rejects_invalid_or_duplicate_format_without_loading(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    workspace_store = WorkspaceStore(tmp_path / "workspace")
    workspace_store.initialize()
    follow_store = FollowThroughStore(workspace_store)
    api = WorkspaceFollowThroughApi(WorkspaceFollowThroughService(follow_store))
    load_count = 0

    def unexpected_load() -> Any:
        nonlocal load_count
        load_count += 1
        raise AssertionError("invalid format must be rejected before loading")

    monkeypatch.setattr(follow_store, "load_with_context", unexpected_load)
    with pytest.raises(ValueError, match="format must be json or html"):
        api.export({"format": ["private-marker"]})
    with pytest.raises(ValueError, match="format must be supplied at most once"):
        api.export({"format": ["json", "html"]})
    assert load_count == 0


def test_export_with_project_matrix_uses_one_workspace_response_context(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    workspace_store = WorkspaceStore(tmp_path / "workspace")
    workspace_store.initialize()
    expected_workspace, expected_responses = workspace_store.load()
    service = WorkspaceFollowThroughService(FollowThroughStore(workspace_store))
    api = WorkspaceFollowThroughApi(service)
    original_load = workspace_store.load
    original_scorecard = follow_http_module.build_workspace_scorecard
    load_count = 0
    scorecard_contexts: list[tuple[int, int]] = []

    def changing_load() -> Any:
        nonlocal load_count
        load_count += 1
        workspace, responses = original_load()
        if load_count == 1:
            return workspace, responses
        mixed_revision = workspace.revision + 100
        return (
            replace(workspace, revision=mixed_revision),
            replace(
                responses,
                workspace_revision=mixed_revision,
                revision=responses.revision + 100,
            ),
        )

    def captured_scorecard(workspace: Any, responses: Any, **kwargs: Any) -> Any:
        scorecard_contexts.append((workspace.revision, responses.revision))
        return original_scorecard(workspace, responses, **kwargs)

    monkeypatch.setattr(workspace_store, "load", changing_load)
    monkeypatch.setattr(follow_http_module, "build_workspace_scorecard", captured_scorecard)

    exported = api.export(
        {
            "include_project_matrix": ["true"],
            "format": ["json"],
        }
    )

    assert load_count == 1
    assert exported["workspace_revision"] == expected_workspace.revision
    assert exported["responses_revision"] == expected_responses.revision
    assert exported["project_matrix"] is not None
    assert scorecard_contexts
    assert set(scorecard_contexts) == {(expected_workspace.revision, expected_responses.revision)}


def test_longitudinal_uses_one_workspace_response_snapshot_context(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    workspace_store = WorkspaceStore(tmp_path / "workspace")
    workspace_store.initialize()
    expected_workspace, expected_responses = workspace_store.load()
    save_workspace_snapshot(
        workspace_store,
        node_id="first_project",
        label="Single-context longitudinal point",
        created_at="2026-08-12T01:00:00Z",
    )
    service = WorkspaceFollowThroughService(FollowThroughStore(workspace_store))
    api = WorkspaceFollowThroughApi(service)
    original_load = workspace_store.load
    load_count = 0

    def changing_load() -> Any:
        nonlocal load_count
        load_count += 1
        workspace, responses = original_load()
        if load_count == 1:
            return workspace, responses
        mixed_revision = workspace.revision + 100
        return (
            replace(workspace, revision=mixed_revision),
            replace(
                responses,
                workspace_revision=mixed_revision,
                revision=responses.revision + 100,
            ),
        )

    monkeypatch.setattr(workspace_store, "load", changing_load)

    result = api.longitudinal({"attribute_id": ["project_clarity"]})

    assert load_count == 1
    assert result["workspace_revision"] == expected_workspace.revision
    assert result["responses_revision"] == expected_responses.revision
    assert len(result["series"]["points"]) == 1


def test_follow_through_routes_cover_complete_human_authorized_lifecycle(tmp_path: Path) -> None:
    store, server, thread, host, port = _server(tmp_path)
    origin = f"http://{host}:{port}"
    workspace = store.load()[0]
    node = next(item for item in workspace.nodes if item.id != workspace.human_id)
    try:
        status, initial, _headers = _request(host, port, "GET", "/api/follow-through")
        assert status == 200
        assert initial["follow_through_revision"] == 1
        assert initial["records"] == []

        status, created, _headers = _request(
            host,
            port,
            "POST",
            "/api/follow-through/create",
            {
                "expected_revision": 1,
                "record_id": "follow_001",
                "record_type": "action",
                "node_id": node.id,
                "title": "Clarify the next decision",
                "description": "A human-authored action linked to reviewed evidence.",
                "occurred_at": "2026-08-12T01:00:00Z",
                "linked_attribute_ids": [workspace.attributes[0].id],
                "linked_question_ids": [workspace.questions[0].id],
                "tags": ["clarity"],
            },
            origin=origin,
        )
        assert status == 201
        assert created["record"]["status"] == "planned"
        assert created["event"]["kind"] == "created"
        assert created["event"]["origin"] == "browser"

        status, activated, _headers = _request(
            host,
            port,
            "POST",
            "/api/follow-through/activate",
            {
                "expected_revision": 2,
                "record_id": "follow_001",
                "occurred_at": "2026-08-12T02:00:00Z",
                "note": "Begin deliberately.",
            },
            origin=origin,
        )
        assert status == 200
        assert activated["record"]["status"] == "active"
        assert activated["event"]["kind"] == "activated"

        status, observation, _headers = _request(
            host,
            port,
            "POST",
            "/api/follow-through/observe",
            {
                "expected_revision": 3,
                "record_id": "follow_001",
                "occurred_at": "2026-08-12T03:00:00Z",
                "note": "The first attempt exposed a missing dependency.",
            },
            origin=origin,
        )
        assert status == 200
        assert observation["event"]["kind"] == "observation_added"

        status, completed, _headers = _request(
            host,
            port,
            "POST",
            "/api/follow-through/complete",
            {
                "expected_revision": 4,
                "record_id": "follow_001",
                "occurred_at": "2026-08-12T04:00:00Z",
                "note": "Completed without claiming that it caused a score change.",
            },
            origin=origin,
        )
        assert status == 200
        assert completed["record"]["status"] == "completed"

        status, shown, _headers = _request(
            host,
            port,
            "GET",
            "/api/follow-through/record?record_id=follow_001",
        )
        assert status == 200
        assert [event["kind"] for event in shown["events"]] == [
            "created",
            "activated",
            "observation_added",
            "completed",
        ]

        status, timeline, _headers = _request(
            host,
            port,
            "GET",
            "/api/follow-through/timeline?record_id=follow_001",
        )
        assert status == 200
        assert timeline["event_count"] == 4
        assert timeline["events"][0]["kind"] == "completed"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_missing_origin_local_api_is_distinguished_from_browser_origin(tmp_path: Path) -> None:
    store, server, thread, host, port = _server(tmp_path)
    workspace = store.load()[0]
    try:
        status, created, _headers = _request(
            host,
            port,
            "POST",
            "/api/follow-through/create",
            {
                "expected_revision": 1,
                "record_id": "follow_api",
                "record_type": "goal",
                "node_id": workspace.human_id,
                "title": "An explicit local API goal",
                "occurred_at": "2026-08-12T01:00:00Z",
            },
        )
        assert status == 201
        assert created["event"]["origin"] == "api"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_rejected_follow_through_requests_mutate_nothing(tmp_path: Path) -> None:
    store, server, thread, host, port = _server(tmp_path)
    origin = f"http://{host}:{port}"
    workspace = store.load()[0]
    follow_path = store.directory / FOLLOW_THROUGH_FILENAME
    before = follow_path.read_bytes()
    try:
        status, _rejected, _headers = _request(
            host,
            port,
            "POST",
            "/api/follow-through/create",
            {
                "expected_revision": 1,
                "record_type": "action",
                "node_id": workspace.human_id,
                "title": "Cross-origin request",
            },
            origin="https://unexpected.example",
        )
        assert status == 403
        assert follow_path.read_bytes() == before

        status, _rejected, _headers = _request(
            host,
            port,
            "POST",
            "/api/follow-through/create",
            {
                "expected_revision": True,
                "record_type": "action",
                "node_id": workspace.human_id,
                "title": "Invalid revision",
            },
            origin=origin,
        )
        assert status == 400
        assert follow_path.read_bytes() == before

        status, _rejected, _headers = _request(
            host,
            port,
            "POST",
            "/api/follow-through/create",
            {
                "expected_revision": 1,
                "record_type": "action",
                "node_id": workspace.human_id,
                "title": "Path injection",
                "follow_through_path": "C:\\private\\follow-through.json",
            },
            origin=origin,
        )
        assert status == 400
        assert follow_path.read_bytes() == before
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_untrusted_follow_through_authority_errors_disclose_no_revision_or_state(
    tmp_path: Path,
) -> None:
    store, server, thread, host, port = _server(tmp_path)
    trusted_host = f"{host}:{port}"
    follow_path = store.directory / FOLLOW_THROUGH_FILENAME
    before_bytes = follow_path.read_bytes()
    before_entries = {path.name for path in store.directory.iterdir()}
    try:
        cases = (
            ("GET", (), None, "request Host is not allowed"),
            ("GET", (("Host", f"evil.example:{port}"),), None, "request Host is not allowed"),
            (
                "GET",
                (("Host", trusted_host), ("Host", trusted_host)),
                None,
                "request Host is not allowed",
            ),
            (
                "POST",
                (
                    ("Host", trusted_host),
                    ("Content-Type", "application/json"),
                    ("Origin", "https://evil.example"),
                ),
                b"{}",
                "cross-origin workspace writes are not allowed",
            ),
            (
                "POST",
                (
                    ("Host", trusted_host),
                    ("Content-Type", "application/json"),
                    ("Origin", f"http://{trusted_host}"),
                    ("Origin", f"http://{trusted_host}"),
                ),
                b"{}",
                "cross-origin workspace writes are not allowed",
            ),
            (
                "POST",
                (("Host", f"evil.example:{port}"), ("Content-Type", "text/plain")),
                b"{}",
                "mutating requests require application/json",
            ),
            (
                "POST",
                (("Host", f"evil.example:{port}"), ("Content-Type", "application/json")),
                b"\xff",
                "request body must be valid UTF-8",
            ),
        )
        for method, headers, body, message in cases:
            status, content, _response_headers = _authority_request(
                host,
                port,
                method,
                "/api/follow-through",
                body=body,
                headers=headers,
            )
            payload = json.loads(content)
            assert status in {400, 403}
            assert payload == {"error": message}
            assert follow_path.read_bytes() == before_bytes
            assert {path.name for path in store.directory.iterdir()} == before_entries
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_follow_through_head_and_options_validate_authority_and_return_structured_405(
    tmp_path: Path,
) -> None:
    store, server, thread, host, port = _server(tmp_path)
    trusted_host = f"{host}:{port}"
    follow_path = store.directory / FOLLOW_THROUGH_FILENAME
    before_bytes = follow_path.read_bytes()
    before_entries = {path.name for path in store.directory.iterdir()}
    try:
        for method in ("HEAD", "OPTIONS", "PUT", "PATCH", "DELETE", "TRACE", "CONNECT"):
            status, content, response_headers = _authority_request(
                host,
                port,
                method,
                "/api/follow-through",
            )
            assert status == 403
            if method == "HEAD":
                assert content == b""
            else:
                assert json.loads(content) == {"error": "request Host is not allowed"}
            assert "follow_through_revision" not in content.decode("utf-8", errors="ignore")
            assert "content-security-policy" in response_headers

        status, content, response_headers = _authority_request(
            host,
            port,
            "OPTIONS",
            "/api/follow-through",
            headers=(("Host", trusted_host), ("Origin", "https://evil.example")),
        )
        assert status == 403
        assert json.loads(content) == {"error": "cross-origin workspace writes are not allowed"}
        assert "access-control-allow-origin" not in response_headers

        for method in ("HEAD", "OPTIONS", "PUT", "PATCH", "DELETE", "TRACE", "CONNECT"):
            status, content, response_headers = _authority_request(
                host,
                port,
                method,
                "/api/follow-through",
                headers=(("Host", trusted_host),),
            )
            assert status == 405
            assert response_headers["allow"] == "GET, POST"
            assert "content-security-policy" in response_headers
            if method == "HEAD":
                assert content == b""
            else:
                assert json.loads(content) == {"error": "method not allowed"}

        assert follow_path.read_bytes() == before_bytes
        assert {path.name for path in store.directory.iterdir()} == before_entries
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_stale_follow_through_revision_is_atomic(tmp_path: Path) -> None:
    store, server, thread, host, port = _server(tmp_path)
    origin = f"http://{host}:{port}"
    workspace = store.load()[0]
    try:
        status, _created, _headers = _request(
            host,
            port,
            "POST",
            "/api/follow-through/create",
            {
                "expected_revision": 1,
                "record_id": "follow_001",
                "record_type": "action",
                "node_id": workspace.human_id,
                "title": "A valid record",
                "occurred_at": "2026-08-12T01:00:00Z",
            },
            origin=origin,
        )
        assert status == 201
        follow_path = store.directory / FOLLOW_THROUGH_FILENAME
        before = follow_path.read_bytes()

        status, rejected, _headers = _request(
            host,
            port,
            "POST",
            "/api/follow-through/activate",
            {
                "expected_revision": 1,
                "record_id": "follow_001",
                "occurred_at": "2026-08-12T02:00:00Z",
            },
            origin=origin,
        )
        assert status == 409
        assert "revision conflict" in rejected["error"]
        assert follow_path.read_bytes() == before
        assert len(FollowThroughStore(store).load().events) == 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_http_review_session_links_are_plural_canonical_and_atomic(tmp_path: Path) -> None:
    store, server, thread, host, port = _server(tmp_path)
    review_one, review_two = _install_review_sessions(store)
    origin = f"http://{host}:{port}"
    workspace = store.load()[0]
    follow_path = store.directory / FOLLOW_THROUGH_FILENAME
    try:
        status, created, _headers = _request(
            host,
            port,
            "POST",
            "/api/follow-through/create",
            {
                "expected_revision": 1,
                "record_id": "follow_reviews",
                "record_type": "action",
                "node_id": workspace.human_id,
                "title": "Review history",
                "linked_review_session_ids": [review_one, review_two, review_one],
                "occurred_at": "2026-08-12T02:00:00Z",
            },
            origin=origin,
        )
        assert status == 201
        assert created["record"]["linked_review_session_ids"] == [review_one, review_two]
        assert "linked_review_session_id" not in created["record"]

        status, updated, _headers = _request(
            host,
            port,
            "POST",
            "/api/follow-through/update",
            {
                "expected_revision": 2,
                "record_id": "follow_reviews",
                "changes": {"linked_review_session_id": review_one},
                "occurred_at": "2026-08-12T03:00:00Z",
            },
            origin=origin,
        )
        assert status == 200
        assert updated["record"]["linked_review_session_ids"] == [review_one]
        assert updated["event"]["changed_fields"] == ["linked_review_session_ids"]

        status, exported, _headers = _request(
            host,
            port,
            "GET",
            "/api/follow-through/export?record_id=follow_reviews&format=json",
        )
        assert status == 200
        assert exported["records"][0]["linked_review_session_ids"] == [review_one]
        assert "linked_review_session_id" not in exported["records"][0]

        before = follow_path.read_bytes()
        invalid_payloads = (
            {
                "linked_review_session_id": review_one,
                "linked_review_session_ids": [review_two],
            },
            {"linked_review_session_ids": ["../private"]},
            {"linked_review_session_ids": ["review_missing"]},
            {"linked_review_session_ids": [""]},
            {"linked_attribute_ids": [" "]},
            {"linked_question_ids": [""]},
        )
        for index, links in enumerate(invalid_payloads):
            status, rejected, _headers = _request(
                host,
                port,
                "POST",
                "/api/follow-through/create",
                {
                    "expected_revision": 3,
                    "record_id": f"follow_invalid_{index}",
                    "record_type": "action",
                    "node_id": workspace.human_id,
                    "title": "Rejected links",
                    **links,
                },
                origin=origin,
            )
            assert status == 400
            assert len(json.dumps(rejected)) < 512
            assert "private" not in json.dumps(rejected)
            assert "review_missing" not in json.dumps(rejected)
            assert follow_path.read_bytes() == before

        blank_updates = (
            {"linked_review_session_ids": [""]},
            {"linked_attribute_ids": [" "]},
            {"linked_question_ids": [""]},
        )
        for changes in blank_updates:
            status, rejected, _headers = _request(
                host,
                port,
                "POST",
                "/api/follow-through/update",
                {
                    "expected_revision": 3,
                    "record_id": "follow_reviews",
                    "changes": changes,
                },
                origin=origin,
            )
            assert status == 400
            assert len(json.dumps(rejected)) < 512
            assert follow_path.read_bytes() == before
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_no_arbitrary_path_or_automatic_action_route_exists(tmp_path: Path) -> None:
    _store, server, thread, host, port = _server(tmp_path)
    try:
        for path in (
            "/api/follow-through/restore",
            "/api/follow-through/execute",
            "/api/follow-through/generate-plan",
            "/api/follow-through/notify",
        ):
            status, _payload, headers = _request(host, port, "POST", path, {})
            assert status == 404
            assert "access-control-allow-origin" not in headers
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_follow_through_reports_and_exports_are_fixed_safe_and_source_linked(
    tmp_path: Path,
) -> None:
    store, server, thread, host, port = _server(tmp_path)
    origin = f"http://{host}:{port}"
    workspace = store.load()[0]
    attribute_id = workspace.attributes[0].id
    record_node_id = next(item.id for item in workspace.nodes if item.id != workspace.human_id)
    baseline, _path = save_workspace_snapshot(
        store,
        created_at="2026-08-12T00:00:00Z",
        label="Baseline <evidence>",
    )
    follow_up, _path = save_workspace_snapshot(
        store,
        created_at="2026-08-12T02:00:00Z",
        label="Follow-up evidence",
    )
    try:
        mutation_payloads = (
            (
                "/api/follow-through/create",
                {
                    "expected_revision": 1,
                    "record_id": "follow_report",
                    "record_type": "experiment",
                    "node_id": record_node_id,
                    "title": "Review <script>alert(1)</script> evidence",
                    "linked_attribute_ids": [attribute_id],
                    "occurred_at": "2026-08-12T01:00:00Z",
                },
            ),
            (
                "/api/follow-through/link-snapshot",
                {
                    "expected_revision": 2,
                    "record_id": "follow_report",
                    "snapshot_id": baseline.snapshot_id,
                    "slot": "baseline",
                    "occurred_at": "2026-08-12T01:10:00Z",
                },
            ),
            (
                "/api/follow-through/link-snapshot",
                {
                    "expected_revision": 3,
                    "record_id": "follow_report",
                    "snapshot_id": follow_up.snapshot_id,
                    "slot": "follow_up",
                    "occurred_at": "2026-08-12T02:10:00Z",
                },
            ),
        )
        for path, payload in mutation_payloads:
            status, _response, _headers = _request(
                host,
                port,
                "POST",
                path,
                payload,
                origin=origin,
            )
            assert status in {200, 201}

        status, series, _headers = _request(
            host,
            port,
            "GET",
            "/api/follow-through/longitudinal?record_id=follow_report",
        )
        assert status == 200
        assert series["series"]["point_count"] == 2
        assert series["series"]["follow_through_record_ids"] == ["follow_report"]
        assert [item["overlay_type"] for item in series["series"]["overlays"]] == [
            "record_creation",
            "baseline_snapshot",
            "follow_up_snapshot",
        ]
        assert all(item["record_id"] == "follow_report" for item in series["series"]["overlays"])

        status, matrix, _headers = _request(
            host,
            port,
            "GET",
            f"/api/follow-through/project-matrix?attribute_id={attribute_id}",
        )
        assert status == 200
        assert matrix["matrix"]["combined_scores"] is None

        status, exported, headers = _raw_request(
            host,
            port,
            "GET",
            "/api/follow-through/export?record_id=follow_report&format=json",
        )
        assert status == 200
        export_document = json.loads(exported)
        assert export_document["records"][0]["linked_measures"][0]["id"] == attribute_id
        comparison = export_document["records"][0]["comparisons"][0]
        assert comparison["attribute_id"] == attribute_id
        assert comparison["direction"] in {
            "rising",
            "falling",
            "stable",
            "insufficient_comparable_evidence",
        }
        assert "does not establish causation" in comparison["notice"]
        assert headers["content-disposition"] == 'attachment; filename="follow-through.json"'

        status, filtered_export, _headers = _request(
            host,
            port,
            "GET",
            "/api/follow-through/export?record_id=follow_report&status=abandoned&format=json",
        )
        assert status == 200
        assert filtered_export["record_count"] == 0
        assert filtered_export["records"] == []

        status, rendered, headers = _raw_request(
            host,
            port,
            "GET",
            "/api/follow-through/export?record_id=follow_report&format=html",
        )
        assert status == 200
        html_report = rendered.decode("utf-8")
        assert "<script>" not in html_report
        assert "&lt;script&gt;" in html_report
        assert "does not establish causation" in html_report
        assert headers["content-type"] == "text/html; charset=utf-8"
        assert headers["content-disposition"] == 'attachment; filename="follow-through.html"'
        assert headers["cache-control"] == "no-store"
        assert "access-control-allow-origin" not in headers
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_follow_through_security_rejects_unknown_fields_bad_ids_and_bad_json(
    tmp_path: Path,
) -> None:
    store, server, thread, host, port = _server(tmp_path)
    origin = f"http://{host}:{port}"
    workspace = store.load()[0]
    follow_path = store.directory / FOLLOW_THROUGH_FILENAME
    before = follow_path.read_bytes()
    try:
        invalid_payloads = (
            {
                "expected_revision": 1,
                "record_type": "action",
                "node_id": workspace.human_id,
                "title": "Client origin",
                "origin": "browser",
            },
            {
                "expected_revision": 1,
                "record_id": "../private",
                "record_type": "action",
                "node_id": workspace.human_id,
                "title": "Path ID",
            },
            {
                "expected_revision": 1,
                "record_type": "action",
                "node_id": "C:\\private",
                "title": "Path node",
            },
            {
                "expected_revision": 1,
                "record_type": "action",
                "node_id": workspace.human_id,
                "title": "Generic snapshot link",
                "baseline_snapshot_id": "snapshot_001",
            },
        )
        for payload in invalid_payloads:
            status, rejected, headers = _request(
                host,
                port,
                "POST",
                "/api/follow-through/create",
                payload,
                origin=origin,
            )
            assert status == 400
            assert rejected["status"] == 400
            assert rejected["follow_through_revision"] == 1
            assert "traceback" not in json.dumps(rejected).casefold()
            assert "access-control-allow-origin" not in headers
            assert follow_path.read_bytes() == before

        private_marker = "SECRET_MARKER_" + ("x" * 32768)
        status, rejected, headers = _request(
            host,
            port,
            "POST",
            "/api/follow-through/create",
            {
                "expected_revision": 1,
                "record_type": "action",
                "node_id": workspace.human_id,
                "title": "Oversized private description",
                "description": private_marker,
            },
            origin=origin,
        )
        rendered_error = json.dumps(rejected)
        assert status == 400
        assert rejected["status"] == 400
        assert "SECRET_MARKER_" not in rendered_error
        assert len(rendered_error) < 512
        assert rejected["error"] == "follow-through request is invalid"
        assert "access-control-allow-origin" not in headers
        assert follow_path.read_bytes() == before

        status, content, _headers = _raw_request(
            host,
            port,
            "POST",
            "/api/follow-through/create",
            b"not json",
            origin=origin,
            content_type="text/plain",
        )
        assert status == 400
        assert b"application/json" in content
        assert follow_path.read_bytes() == before

        status, content, _headers = _raw_request(
            host,
            port,
            "POST",
            "/api/follow-through/create",
            b'{"expected_revision": 1, "value": NaN}',
            origin=origin,
            content_type="application/json",
        )
        assert status == 400
        assert b"non-finite" in content
        assert follow_path.read_bytes() == before

        status, content, _headers = _raw_request(
            host,
            port,
            "POST",
            "/api/follow-through/create",
            b"\xff",
            origin=origin,
            content_type="application/json",
        )
        assert status == 400
        assert b"UTF-8" in content
        assert follow_path.read_bytes() == before

        status, rejected, _headers = _request(
            host,
            port,
            "GET",
            "/api/follow-through/record?record_id=..%2Fprivate",
        )
        assert status == 400
        assert rejected["status"] == 400
        assert follow_path.read_bytes() == before

        invalid_export_queries = (
            "record_id=follow_missing&attribute_id=..%2Fprivate"
            "&include_project_matrix=true&format=json",
            "record_id=follow_missing&status=not-a-status&format=json",
            "record_id=follow_missing&type=not-a-type&format=json",
            "record_id=follow_missing&node_id=C%3A%5Cprivate&format=json",
            "record_id=follow_missing&question_id=..%2Fprivate&format=json",
            "record_id=follow_missing&attribute_id=first&attribute_id=second&format=json",
            "record_id=follow_missing&q=first&q=second&format=json",
        )
        for query in invalid_export_queries:
            status, rejected, _headers = _request(
                host,
                port,
                "GET",
                f"/api/follow-through/export?{query}",
            )
            assert status == 400
            assert rejected["status"] == 400
            assert rejected["follow_through_revision"] == 1
            assert follow_path.read_bytes() == before
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_follow_through_privacy_boundary_never_reflects_values_paths_or_logs(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    store, server, thread, host, port = _server(tmp_path)
    trusted_host = f"{host}:{port}"
    origin = f"http://{trusted_host}"
    workspace = store.load()[0]
    follow_path = store.directory / FOLLOW_THROUGH_FILENAME
    original_bytes = follow_path.read_bytes()
    markers = (
        "secret_enum_marker",
        "secret_type_marker",
        "secret_field_marker",
        "secret_record_marker",
        "secret_node_marker",
        "secret_snapshot_marker",
        "SECRET_METHOD_MARKER",
        "SECRET_PATH_MARKER",
        "SECRET_TARGET_MARKER",
        "SECRET_PERMISSION_MARKER",
    )
    try:
        requests = (
            ("GET", "/api/follow-through?status=secret_enum_marker", None),
            ("GET", "/api/follow-through?type=secret_type_marker", None),
            ("GET", "/api/follow-through?secret_field_marker=value", None),
            (
                "GET",
                "/api/follow-through/record?record_id=secret_record_marker",
                None,
            ),
            (
                "POST",
                "/api/follow-through/create",
                {
                    "expected_revision": 1,
                    "record_type": "secret_type_marker",
                    "node_id": workspace.human_id,
                    "title": "Rejected",
                },
            ),
            (
                "POST",
                "/api/follow-through/create",
                {
                    "expected_revision": 1,
                    "record_type": "action",
                    "node_id": workspace.human_id,
                    "title": "Rejected",
                    "secret_field_marker": "value",
                },
            ),
            (
                "POST",
                "/api/follow-through/create",
                {
                    "expected_revision": 1,
                    "record_type": "action",
                    "node_id": "secret_node_marker",
                    "title": "Rejected",
                },
            ),
        )
        for method, path, payload in requests:
            status, rejected, _headers = _request(
                host,
                port,
                method,
                path,
                payload,
                origin=origin if method == "POST" else None,
            )
            rendered = json.dumps(rejected)
            assert status == 400
            assert len(rendered) < 512
            assert not any(marker in rendered for marker in markers)
            assert follow_path.read_bytes() == original_bytes

        status, created, _headers = _request(
            host,
            port,
            "POST",
            "/api/follow-through/create",
            {
                "expected_revision": 1,
                "record_id": "follow_privacy",
                "record_type": "action",
                "node_id": workspace.human_id,
                "title": "Privacy probe",
                "occurred_at": "2026-08-12T00:00:00Z",
            },
            origin=origin,
        )
        assert status == 201
        assert created["follow_through_revision"] == 2
        before_unknown_snapshot = follow_path.read_bytes()
        status, snapshot_error, _headers = _request(
            host,
            port,
            "POST",
            "/api/follow-through/link-snapshot",
            {
                "expected_revision": 2,
                "record_id": "follow_privacy",
                "snapshot_id": "secret_snapshot_marker",
                "slot": "baseline",
                "occurred_at": "2026-08-12T01:00:00Z",
            },
            origin=origin,
        )
        assert status == 400
        assert "secret_snapshot_marker" not in json.dumps(snapshot_error)
        assert len(json.dumps(snapshot_error)) < 512
        assert follow_path.read_bytes() == before_unknown_snapshot

        huge_revision = int("9" * 512)
        status, conflict, _headers = _request(
            host,
            port,
            "POST",
            "/api/follow-through/create",
            {
                "expected_revision": huge_revision,
                "record_type": "action",
                "node_id": workspace.human_id,
                "title": "Rejected stale revision",
            },
            origin=origin,
        )
        rendered_conflict = json.dumps(conflict)
        assert status == 409
        assert conflict["error"] == "follow-through revision conflict"
        assert conflict["follow_through_revision"] == 2
        assert "9" * 64 not in rendered_conflict
        assert len(rendered_conflict) < 512
        assert follow_path.read_bytes() == before_unknown_snapshot

        status, custom_body, custom_headers = _authority_request(
            host,
            port,
            "SECRET_METHOD_MARKER",
            "/api/follow-through?q=secret_enum_marker",
            headers=(("Host", trusted_host),),
        )
        assert status == 405
        assert json.loads(custom_body) == {"error": "method not allowed"}
        assert "content-security-policy" in custom_headers

        status, unknown_body, _headers = _raw_request(
            host,
            port,
            "GET",
            "/SECRET_PATH_MARKER?q=secret_enum_marker",
        )
        assert status == 404
        assert b"SECRET" not in unknown_body

        with socket.create_connection((host, port), timeout=5) as raw_socket:
            raw_socket.sendall(
                (
                    "GET http://[SECRET_TARGET_MARKER HTTP/1.1\r\n"
                    f"Host: {trusted_host}\r\nConnection: close\r\n\r\n"
                ).encode("ascii")
            )
            target_response = b""
            while True:
                chunk = raw_socket.recv(4096)
                if not chunk:
                    break
                target_response += chunk
        assert b" 400 " in target_response.split(b"\r\n", 1)[0]
        assert b"SECRET_TARGET_MARKER" not in target_response
        assert b"Content-Security-Policy" in target_response

        def denied_load(_self: FollowThroughStore) -> Any:
            raise PermissionError(r"C:\private\SECRET_PERMISSION_MARKER\follow-through.json")

        with monkeypatch.context() as scoped:
            scoped.setattr(FollowThroughStore, "load", denied_load)
            status, denied, _headers = _request(
                host,
                port,
                "GET",
                "/api/follow-through",
            )
        assert status == 500
        assert denied["error"] == "workspace operation failed"
        assert denied["status"] == 500
        assert "follow_through_revision" not in denied
        assert "SECRET_PERMISSION_MARKER" not in json.dumps(denied)
        assert str(follow_path) not in json.dumps(denied)

        follow_path.write_text("[]\n", encoding="utf-8")
        status, corrupt, _headers = _request(
            host,
            port,
            "GET",
            "/api/follow-through",
        )
        assert status == 400
        assert corrupt["error"] == "follow-through request is invalid"
        assert str(follow_path) not in json.dumps(corrupt)
        follow_path.write_bytes(before_unknown_snapshot)

        status, health, _headers = _request(host, port, "GET", "/api/health")
        assert status == 200
        assert health == {"status": "ok"}
        captured = capsys.readouterr().err
        assert not any(marker in captured for marker in markers)
        assert str(follow_path) not in captured
        assert "Traceback" not in captured
    finally:
        if follow_path.exists():
            follow_path.write_bytes(original_bytes)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
