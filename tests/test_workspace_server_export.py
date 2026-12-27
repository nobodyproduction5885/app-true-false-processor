from __future__ import annotations

import http.client
import json
import threading
from http.server import ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path

import pytest

from true_false_processor.workspace_export import (
    export_scorecard,
    render_scorecard_html,
    render_scorecard_json,
)
from true_false_processor.workspace_scoring import build_workspace_scorecard
from true_false_processor.workspace_server import (
    MAX_JSON_BODY,
    create_workspace_server,
    is_loopback_host,
)
from true_false_processor.workspace_service import WorkspaceService
from true_false_processor.workspace_store import WorkspaceStore


def _request(
    host: str,
    port: int,
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    connection = http.client.HTTPConnection(host, port, timeout=5)
    connection.request(method, path, body=body, headers=headers or {})
    response = connection.getresponse()
    payload = response.read()
    result_headers = {key.lower(): value for key, value in response.getheaders()}
    connection.close()
    return response.status, result_headers, payload


def _assert_security_headers(headers: dict[str, str], *, user_data: bool = True) -> None:
    assert headers["cache-control"] == ("no-store" if user_data else "no-cache")
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "DENY"
    assert headers["referrer-policy"] == "no-referrer"
    assert headers["cross-origin-resource-policy"] == "same-origin"
    assert "default-src 'self'" in headers["content-security-policy"]
    assert "access-control-allow-origin" not in headers


@pytest.fixture
def running_server(tmp_path: Path):
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    server = create_workspace_server(store, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    try:
        yield store, str(host), int(port)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_server_is_loopback_only_by_default(tmp_path: Path) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    assert is_loopback_host("127.0.0.1")
    assert is_loopback_host("::1")
    assert is_loopback_host("localhost")
    assert not is_loopback_host("0.0.0.0")
    with pytest.raises(ValueError, match="only binds to loopback"):
        create_workspace_server(store, host="0.0.0.0", port=0)


def test_workspace_listen_backlog_is_configured_before_activation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize(profile="minimal")
    observed_backlogs: list[int] = []
    original_activate = ThreadingHTTPServer.server_activate

    def observe_activation(server: ThreadingHTTPServer) -> None:
        observed_backlogs.append(server.request_queue_size)
        original_activate(server)

    monkeypatch.setattr(ThreadingHTTPServer, "server_activate", observe_activation)
    server = create_workspace_server(store, host="127.0.0.1", port=0)
    try:
        assert observed_backlogs == [64]
        assert server.request_queue_size == 64
        assert server.server_address[0] == "127.0.0.1"
    finally:
        server.server_close()


def test_server_state_static_assets_and_security_headers(running_server) -> None:
    _store, host, port = running_server
    status, headers, body = _request(host, port, "GET", "/api/state?node_id=human")
    assert status == 200
    payload = json.loads(body)
    assert payload["workspace"]["human_id"] == "human"
    assert payload["scorecard"]["node_id"] == "human"
    assert payload["scorecard"]["concept_groups"]
    assert payload["scorecard"]["insights"]
    _assert_security_headers(headers)

    for path in ("/", "/app.js", "/errors.js", "/styles.css"):
        status, asset_headers, asset = _request(host, port, "GET", path)
        assert status == 200
        assert asset
        _assert_security_headers(asset_headers, user_data=False)

    status, _, error_body = _request(host, port, "GET", "/api/state?node_id=missing")
    assert status == 400
    assert "unknown workspace node" in json.loads(error_body)["error"]


def test_server_route_and_security_matrix(running_server) -> None:
    store, host, port = running_server
    for path in (
        "/api/state",
        "/api/scorecard?node_id=human",
        "/api/history",
        "/api/export?node_id=human&format=json",
        "/api/export?node_id=human&format=html",
    ):
        status, headers, body = _request(host, port, "GET", path)
        assert status == 200
        assert body
        _assert_security_headers(headers)

    workspace, _ = store.load()
    status, headers, node_body = _request(
        host,
        port,
        "POST",
        "/api/nodes",
        body=json.dumps(
            {
                "parent_id": "first_project",
                "kind": "category",
                "title": "HTTP Category",
                "expected_revision": workspace.revision,
            }
        ).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    assert status == 201
    assert json.loads(node_body)["title"] == "HTTP Category"
    _assert_security_headers(headers)

    workspace, _ = store.load()
    status, headers, project_body = _request(
        host,
        port,
        "POST",
        "/api/projects/template",
        body=json.dumps(
            {
                "title": "HTTP Project",
                "expected_revision": workspace.revision,
            }
        ).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    assert status == 201
    assert json.loads(project_body)["kind"] == "project"
    _assert_security_headers(headers)


def test_server_persists_answers_and_rejects_cross_origin_writes(running_server) -> None:
    store, host, port = running_server
    _, _, state_body = _request(host, port, "GET", "/api/state")
    state = json.loads(state_body)
    request_body = json.dumps(
        {
            "question_id": "personal_explore",
            "value": "true",
            "expected_revision": state["responses"]["revision"],
        }
    ).encode()
    host_header = f"{host}:{port}"

    status, _, _ = _request(
        host,
        port,
        "POST",
        "/api/responses",
        body=request_body,
        headers={
            "Content-Type": "application/json",
            "Origin": "https://example.invalid",
            "Host": host_header,
        },
    )
    assert status == 403

    status, _, saved_body = _request(
        host,
        port,
        "POST",
        "/api/responses",
        body=request_body,
        headers={
            "Content-Type": "application/json",
            "Origin": f"http://{host_header}",
            "Host": host_header,
        },
    )
    assert status == 200
    assert json.loads(saved_body)["values"]["personal_explore"] == "true"
    _, responses = store.load()
    assert responses.values["personal_explore"].value == "true"


def test_server_rejects_non_json_and_oversized_mutations(running_server) -> None:
    store, host, port = running_server
    workspace_before = store.workspace_path.read_bytes()
    responses_before = store.responses_path.read_bytes()
    status, _, _ = _request(
        host,
        port,
        "POST",
        "/api/responses",
        body=b"question=true",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert status == 400
    assert store.workspace_path.read_bytes() == workspace_before
    assert store.responses_path.read_bytes() == responses_before

    connection = http.client.HTTPConnection(host, port, timeout=5)
    connection.putrequest("POST", "/api/responses")
    connection.putheader("Content-Type", "application/json")
    connection.putheader("Content-Length", str(MAX_JSON_BODY + 1))
    connection.endheaders()
    response = connection.getresponse()
    response.read()
    connection.close()
    assert response.status == 400
    assert store.workspace_path.read_bytes() == workspace_before
    assert store.responses_path.read_bytes() == responses_before


@pytest.mark.parametrize(
    "content_type",
    ("application/jsonp", "application/json-seq", "text/json"),
)
def test_server_requires_exact_json_media_type_without_mutation(
    running_server,
    content_type: str,
) -> None:
    store, host, port = running_server
    workspace_before = store.workspace_path.read_bytes()
    responses_before = store.responses_path.read_bytes()
    _, responses = store.load()
    body = json.dumps(
        {
            "question_id": "personal_explore",
            "value": "true",
            "expected_revision": responses.revision,
        }
    ).encode("utf-8")

    status, _, response_body = _request(
        host,
        port,
        "POST",
        "/api/responses",
        body=body,
        headers={"Content-Type": content_type},
    )

    assert status == 400
    assert "require application/json" in json.loads(response_body)["error"]
    assert store.workspace_path.read_bytes() == workspace_before
    assert store.responses_path.read_bytes() == responses_before


@pytest.mark.parametrize("invalid_number", ("NaN", "Infinity", "1e309"))
def test_server_rejects_non_finite_json_numbers_without_mutation(
    running_server,
    invalid_number: str,
) -> None:
    store, host, port = running_server
    workspace, _ = store.load()
    workspace_before = store.workspace_path.read_bytes()
    responses_before = store.responses_path.read_bytes()
    body = (
        "{"
        '"node_id":"first_project_clarity",'
        '"text":"Non-finite evidence must be rejected.",'
        f'"expected_revision":{workspace.revision},'
        '"contributions":[{'
        '"attribute_id":"project_clarity",'
        f'"true_points":{invalid_number},'
        '"false_points":-1'
        "}]}"
    ).encode()

    status, _, response_body = _request(
        host,
        port,
        "POST",
        "/api/questions",
        body=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
    )

    assert status == 400
    assert "finite" in json.loads(response_body)["error"]
    assert store.workspace_path.read_bytes() == workspace_before
    assert store.responses_path.read_bytes() == responses_before


@pytest.mark.parametrize(
    ("path", "payload", "message"),
    (
        (
            "/api/attributes",
            {"title": 7, "group": "Custom", "subject_scope": "person"},
            "title must be a string",
        ),
        (
            "/api/questions",
            {
                "node_id": "first_project_clarity",
                "text": "Boolean points are not numeric evidence.",
                "contributions": [
                    {
                        "attribute_id": "project_clarity",
                        "true_points": True,
                        "false_points": -1,
                    }
                ],
            },
            "true_points must be a finite number",
        ),
        (
            "/api/questions",
            {
                "node_id": "first_project_clarity",
                "text": "Scope must be a scalar string.",
                "subject_scope": ["project"],
                "contributions": [
                    {
                        "attribute_id": "project_clarity",
                        "true_points": 2,
                        "false_points": -1,
                    }
                ],
            },
            "subject_scope must be a string or null",
        ),
    ),
)
def test_server_rejects_invalid_semantic_field_types_without_mutation(
    running_server,
    path: str,
    payload: dict[str, object],
    message: str,
) -> None:
    store, host, port = running_server
    workspace, _ = store.load()
    payload["expected_revision"] = workspace.revision
    workspace_before = store.workspace_path.read_bytes()
    responses_before = store.responses_path.read_bytes()

    status, _, response_body = _request(
        host,
        port,
        "POST",
        path,
        body=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )

    assert status == 400
    assert message in json.loads(response_body)["error"]
    assert store.workspace_path.read_bytes() == workspace_before
    assert store.responses_path.read_bytes() == responses_before


def test_server_rejects_untrusted_host_for_reads_and_writes(running_server) -> None:
    store, host, port = running_server
    workspace_before = store.workspace_path.read_bytes()
    responses_before = store.responses_path.read_bytes()
    _, responses = store.load()
    body = json.dumps(
        {
            "question_id": "personal_explore",
            "value": "true",
            "expected_revision": responses.revision,
        }
    ).encode("utf-8")
    hostile_hosts = (
        f"evil.example:{port}",
        f"user@127.0.0.1:{port}",
        f"127.0.0.1:{port}/path",
        f"127.0.0.1:{port}?query=yes",
        f"127.0.0.1:{port}#fragment",
    )
    for hostile_host in hostile_hosts:
        status, _, response_body = _request(
            host,
            port,
            "GET",
            "/api/state",
            headers={"Host": hostile_host},
        )
        assert status == 403
        assert json.loads(response_body) == {"error": "request Host is not allowed"}

        status, _, response_body = _request(
            host,
            port,
            "POST",
            "/api/responses",
            body=body,
            headers={
                "Content-Type": "application/json",
                "Host": hostile_host,
                "Origin": f"http://{hostile_host}",
            },
        )
        assert status == 403
        assert "Traceback" not in response_body.decode("utf-8")
    assert store.workspace_path.read_bytes() == workspace_before
    assert store.responses_path.read_bytes() == responses_before


@pytest.mark.parametrize(
    "origin_template",
    (
        "http://user@{authority}",
        "http://{authority}/path",
        "http://{authority}?query=yes",
        "http://{authority}#fragment",
        "https://{authority}",
    ),
)
def test_server_rejects_noncanonical_origins_without_mutation(
    running_server,
    origin_template: str,
) -> None:
    store, host, port = running_server
    _, responses = store.load()
    before = store.responses_path.read_bytes()
    authority = f"{host}:{port}"

    status, _, response_body = _request(
        host,
        port,
        "POST",
        "/api/responses",
        body=json.dumps(
            {
                "question_id": "personal_explore",
                "value": "true",
                "expected_revision": responses.revision,
            }
        ).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Host": authority,
            "Origin": origin_template.format(authority=authority),
        },
    )

    assert status == 403
    assert "Traceback" not in response_body.decode("utf-8")
    assert store.responses_path.read_bytes() == before


def test_stale_response_revision_returns_conflict_without_second_mutation(
    running_server,
) -> None:
    store, host, port = running_server
    _, responses = store.load()
    body = json.dumps(
        {
            "question_id": "personal_explore",
            "value": "true",
            "expected_revision": responses.revision,
        }
    ).encode("utf-8")
    status, _, _ = _request(
        host,
        port,
        "POST",
        "/api/responses",
        body=body,
        headers={"Content-Type": "application/json"},
    )
    assert status == 200
    workspace_after_first = store.workspace_path.read_bytes()
    responses_after_first = store.responses_path.read_bytes()

    status, _, response_body = _request(
        host,
        port,
        "POST",
        "/api/responses",
        body=body,
        headers={"Content-Type": "application/json"},
    )
    assert status == 409
    assert "revision conflict" in json.loads(response_body)["error"]
    assert store.workspace_path.read_bytes() == workspace_after_first
    assert store.responses_path.read_bytes() == responses_after_first


def test_non_integer_revision_does_not_mutate_responses(running_server) -> None:
    store, host, port = running_server
    responses_before = store.responses_path.read_bytes()
    body = json.dumps(
        {
            "question_id": "personal_explore",
            "value": "true",
            "expected_revision": "0",
        }
    ).encode("utf-8")

    status, _, response_body = _request(
        host,
        port,
        "POST",
        "/api/responses",
        body=body,
        headers={"Content-Type": "application/json"},
    )

    assert status == 400
    assert "expected_revision must be an integer" in json.loads(response_body)["error"]
    assert store.responses_path.read_bytes() == responses_before


def test_malformed_question_contributions_do_not_mutate_workspace(running_server) -> None:
    store, host, port = running_server
    workspace_before = store.workspace_path.read_bytes()
    workspace, _ = store.load()
    body = json.dumps(
        {
            "node_id": "personal_profile",
            "text": "Malformed contribution should not be stored.",
            "expected_revision": workspace.revision,
            "contributions": [
                {
                    "attribute_id": "personal_curiosity_tendency",
                    "true_points": 2,
                    "false_points": -1,
                    "role": "primary",
                    "rationale": "Test contribution.",
                },
                "not-an-object",
            ],
        }
    ).encode("utf-8")

    status, _, response_body = _request(
        host,
        port,
        "POST",
        "/api/questions",
        body=body,
        headers={"Content-Type": "application/json"},
    )
    assert status == 400
    assert "every contribution must be a JSON object" in json.loads(response_body)["error"]
    assert store.workspace_path.read_bytes() == workspace_before


def test_server_rejects_cross_scope_authoring_without_mutation(running_server) -> None:
    store, host, port = running_server
    workspace, _ = store.load()
    workspace_before = store.workspace_path.read_bytes()
    responses_before = store.responses_path.read_bytes()
    requests = (
        (
            "/api/questions",
            {
                "node_id": "first_project_clarity",
                "text": "Project evidence must not change a personal measure.",
                "expected_revision": workspace.revision,
                "contributions": [
                    {
                        "attribute_id": "personal_agency_capacity",
                        "true_points": 2,
                        "false_points": -1,
                    }
                ],
            },
        ),
        (
            "/api/questions",
            {
                "node_id": "first_project_clarity",
                "text": "A project question must not declare person scope.",
                "subject_scope": "person",
                "expected_revision": workspace.revision,
                "contributions": [
                    {
                        "attribute_id": "personal_agency_capacity",
                        "true_points": 2,
                        "false_points": -1,
                    }
                ],
            },
        ),
        (
            "/api/attributes",
            {
                "title": "Mismatched Capacity",
                "group": "Custom",
                "subject_scope": "project",
                "attribute_class": "operating_capacity",
                "expected_revision": workspace.revision,
            },
        ),
    )

    for path, payload in requests:
        status, _, response_body = _request(
            host,
            port,
            "POST",
            path,
            body=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        assert status == 400
        assert "scope" in json.loads(response_body)["error"]
        assert store.workspace_path.read_bytes() == workspace_before
        assert store.responses_path.read_bytes() == responses_before


def test_server_creates_scoped_measure_and_question(running_server) -> None:
    store, host, port = running_server
    workspace, _ = store.load()
    attribute_body = json.dumps(
        {
            "title": "Acceptance Confidence",
            "concept_id": "confidence",
            "group": "Acceptance",
            "subject_scope": "project",
            "attribute_class": "project_health",
            "low_label": "limited acceptance confidence",
            "high_label": "strong acceptance confidence",
            "expected_revision": workspace.revision,
        }
    ).encode("utf-8")
    status, _, attribute_response = _request(
        host,
        port,
        "POST",
        "/api/attributes",
        body=attribute_body,
        headers={"Content-Type": "application/json"},
    )
    assert status == 201
    attribute = json.loads(attribute_response)
    assert attribute["subject_scope"] == "project"
    assert attribute["attribute_class"] == "project_health"
    assert attribute["concept_id"] == "confidence"

    workspace, _ = store.load()
    question_body = json.dumps(
        {
            "node_id": "first_project_clarity",
            "text": "The acceptance state is explainable.",
            "temporal_class": "current_state",
            "review_cadence_days": 14,
            "true_answer_text": "The acceptance state is currently explainable.",
            "false_answer_text": "The acceptance state is not yet explainable.",
            "expected_revision": workspace.revision,
            "contributions": [
                {
                    "attribute_id": attribute["id"],
                    "true_points": 2,
                    "false_points": -1,
                    "role": "primary",
                    "rationale": "Directly measures whether acceptance is explainable.",
                    "true_explanation": "Acceptance is currently explainable.",
                    "false_explanation": "Acceptance is not yet explainable.",
                }
            ],
        }
    ).encode("utf-8")
    status, _, question_response = _request(
        host,
        port,
        "POST",
        "/api/questions",
        body=question_body,
        headers={"Content-Type": "application/json"},
    )
    assert status == 201
    question = json.loads(question_response)
    assert question["subject_scope"] == "project"
    assert question["temporal_class"] == "current_state"
    assert question["contributions"][0]["role"] == "primary"
    assert question["contributions"][0]["rationale"]


def test_server_snapshot_history_and_comparison_routes(running_server) -> None:
    store, host, port = running_server
    service = WorkspaceService(store)
    _, responses = store.load()
    service.set_response(
        question_id="personal_plan",
        value="false",
        expected_revision=responses.revision,
    )

    body = json.dumps({"node_id": "personal_profile", "label": "Before change"}).encode("utf-8")
    status, _, snapshot_response = _request(
        host,
        port,
        "POST",
        "/api/snapshots",
        body=body,
        headers={"Content-Type": "application/json"},
    )
    assert status == 201
    snapshot = json.loads(snapshot_response)
    assert snapshot["label"] == "Before change"
    assert snapshot["node_id"] == "personal_profile"

    status, _, history_response = _request(
        host,
        port,
        "GET",
        "/api/history?node_id=personal_profile",
    )
    assert status == 200
    history = json.loads(history_response)["snapshots"]
    assert [item["snapshot_id"] for item in history] == [snapshot["snapshot_id"]]

    _, responses = store.load()
    service.set_response(
        question_id="personal_plan",
        value="true",
        expected_revision=responses.revision,
    )
    status, _, comparison_response = _request(
        host,
        port,
        "GET",
        f"/api/compare-snapshot?snapshot_id={snapshot['snapshot_id']}",
    )
    assert status == 200
    comparison = json.loads(comparison_response)
    structure = next(
        item
        for item in comparison["measure_deltas"]
        if item["attribute_id"] == "personal_structure_capacity"
    )
    assert structure["score_delta"] == 100.0

    protected_bytes = {
        store.workspace_path: store.workspace_path.read_bytes(),
        store.responses_path: store.responses_path.read_bytes(),
    }
    protected_bytes.update(
        {path: path.read_bytes() for path in (store.directory / "snapshots").glob("*.json")}
    )
    for hostile_id in (
        "unknown",
        "../workspace.json",
        "..%2Fworkspace.json",
        "..%5Cworkspace.json",
        "%2Fetc%2Fpasswd",
        "C:%5CWindows%5Cwin.ini",
        "%5C%5Cserver%5Cshare%5Csnapshot.json",
        "%252e%252e%255cworkspace.json",
    ):
        status, _, error_response = _request(
            host,
            port,
            "GET",
            f"/api/compare-snapshot?snapshot_id={hostile_id}",
        )
        assert status == 400
        assert "unknown workspace snapshot" in json.loads(error_response)["error"]
        assert "Traceback" not in error_response.decode("utf-8")
        assert {path: path.read_bytes() for path in protected_bytes} == protected_bytes


def test_scorecard_exports_present_meaning_before_technical_ledger(tmp_path: Path) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    service = WorkspaceService(store)
    _, responses = store.load()
    session = service.start_review(
        node_id="personal_profile",
        mode="unanswered",
        expected_revision=responses.revision,
        as_of="2025-01-01T00:00:00+00:00",
    )
    assert "personal_explore" in session.question_ids
    service.set_response(
        question_id="personal_explore",
        value="true",
        expected_revision=store.load()[1].revision,
        session_id=session.id,
        reviewed_at="2025-01-01T01:00:00+00:00",
    )
    service.set_response(
        question_id="personal_explore",
        value="true",
        expected_revision=store.load()[1].revision,
        session_id=session.id,
        reviewed_at="2025-01-02T01:00:00+00:00",
    )
    service.complete_review(
        session_id=session.id,
        expected_revision=store.load()[1].revision,
        completed_at="2025-01-03T00:00:00+00:00",
    )
    for index, (question_id, answer) in enumerate(
        (
            ("personal_novelty", "true"),
            ("personal_plan", "true"),
            ("personal_permission", "false"),
            ("first_project_q_clarity_next", "false"),
            ("first_project_q_clarity_success", "true"),
        ),
        start=1,
    ):
        _, responses = store.load()
        service.set_response(
            question_id=question_id,
            value=answer,
            expected_revision=responses.revision,
            reviewed_at=f"2025-02-{index:02d}T00:00:00+00:00",
        )
    workspace, responses = store.load()
    scorecard = build_workspace_scorecard(
        workspace,
        responses,
        generated_at="2026-08-01T00:00:00+00:00",
    )
    json_text = render_scorecard_json(scorecard)
    html_text = render_scorecard_html(scorecard)

    document = json.loads(json_text)
    assert document["workspace_id"] == workspace.id
    assert document["concept_groups"]
    assert document["insights"]
    assert document["summary"]["review"]["due_count"] > 0
    assert document["summary"]["review"]["freshness"] is not None
    personal_explore_evidence = next(
        evidence
        for attribute in document["attributes"]
        for evidence in attribute["evidence"]
        if evidence["question_id"] == "personal_explore"
    )
    assert personal_explore_evidence["review_status"] == "due"
    assert personal_explore_evidence["latest_event_kind"] == "reaffirmed"
    assert personal_explore_evidence["last_reviewed_at"] == "2025-01-02T01:00:00+00:00"
    assert personal_explore_evidence["due_at"] is not None
    assert personal_explore_evidence["session_id"] == session.id
    assert any(
        attribute["review_summary"]["due_count"] > 0
        and attribute["source_breakdown"][0]["review_summary"]["due_count"] > 0
        for attribute in document["attributes"]
        if attribute["source_breakdown"]
    )
    assert "<svg" in html_text
    assert "Meaning summary" in html_text
    assert "Concept families" in html_text
    assert "Review freshness and evidence state" in html_text
    assert "Scoped measures" in html_text
    assert "Source breakdown" in html_text
    assert "Strongest support" in html_text
    assert "Largest constraints" in html_text
    assert "Recently changed or reaffirmed evidence" in html_text
    assert "Full technical evidence ledger" in html_text
    assert "Review status" in html_text
    assert "Last reviewed" in html_text
    assert "Due date" in html_text
    assert "Latest event" in html_text
    assert "Session" in html_text
    assert "Reaffirmed" in html_text
    assert session.id in html_text
    assert "Freshness describes scheduled review recency, not truth or accuracy." in html_text
    assert (
        html_text.index("Meaning summary")
        < html_text.index("Review freshness and evidence state")
        < html_text.index("Scoped measures")
        < html_text.index("Recently changed or reaffirmed evidence")
        < html_text.index("Full technical evidence ledger")
    )
    assert (
        "You indicate that you generally act without unnecessary permission-seeking." in html_text
    )
    assert "+1 point" in html_text
    assert "<script" not in html_text
    assert "http://" not in html_text
    assert "https://" not in html_text

    json_path = export_scorecard(scorecard, tmp_path / "scorecard.json", format="json")
    html_path = export_scorecard(scorecard, tmp_path / "scorecard.html", format="html")
    assert json_path.read_text(encoding="utf-8") == json_text
    assert html_path.read_text(encoding="utf-8") == html_text


def test_packaged_web_assets_have_no_external_dependencies() -> None:
    package = files("true_false_processor.web")
    for name in ("index.html", "app.js", "errors.js", "styles.css"):
        text = package.joinpath(name).read_text(encoding="utf-8")
        if name == "app.js":
            assert 'createElementNS("http://www.w3.org/2000/svg", name)' in text
            text = text.replace("http://www.w3.org/2000/svg", "")
            assert ".innerHTML" not in text
            for route in (
                "/api/review-sessions",
                "/api/response-history",
                "/api/reviews/start",
                "/api/reviews/complete",
                "/api/reviews/abandon",
            ):
                assert route in text
            assert "session_id" in text
        if name == "index.html":
            for element_id in (
                'id="review-dashboard"',
                'id="start-review-combined"',
                'id="active-review"',
                'id="response-history"',
                'id="recent-review-evidence"',
            ):
                assert element_id in text
        assert "https://" not in text
        assert "http://" not in text
        assert "cdn." not in text.casefold()
        assert "google-analytics" not in text.casefold()
