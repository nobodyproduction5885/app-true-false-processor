from __future__ import annotations

import hashlib
import http.client
import json
import threading
from pathlib import Path
from urllib.parse import unquote

import pytest

from true_false_processor.cli import main
from true_false_processor.workspace_models import ReviewQuestionStatus, WorkspaceAnswer
from true_false_processor.workspace_review import build_question_review_states
from true_false_processor.workspace_scoring import build_workspace_scorecard
from true_false_processor.workspace_server import MAX_JSON_BODY, create_workspace_server
from true_false_processor.workspace_service import WorkspaceService
from true_false_processor.workspace_store import WorkspaceStore


def _raw_request(
    host: str,
    port: int,
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    skip_host: bool = False,
) -> tuple[int, dict[str, str], bytes]:
    connection = http.client.HTTPConnection(host, port, timeout=5)
    request_headers = dict(headers or {})
    if skip_host:
        connection.putrequest(method, path, skip_host=True)
        if body is not None and not any(
            key.casefold() == "content-length" for key in request_headers
        ):
            request_headers["Content-Length"] = str(len(body))
        for key, value in request_headers.items():
            connection.putheader(key, value)
        connection.endheaders(body)
    else:
        connection.request(method, path, body=body, headers=request_headers)
    response = connection.getresponse()
    raw = response.read()
    result_headers = {key.casefold(): value for key, value in response.getheaders()}
    status = response.status
    connection.close()
    return status, result_headers, raw


def _request(
    host: str,
    port: int,
    method: str,
    path: str,
    *,
    payload: dict[str, object] | None = None,
    origin: str | None = None,
) -> tuple[int, dict[str, object]]:
    body = None
    headers: dict[str, str] = {}
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if origin is not None:
        headers["Origin"] = origin
    status, _response_headers, raw = _raw_request(
        host,
        port,
        method,
        path,
        body=body,
        headers=headers,
    )
    assert "access-control-allow-origin" not in _response_headers
    document = json.loads(raw) if raw else {}
    assert isinstance(document, dict)
    return status, document


@pytest.fixture
def running_review_server(tmp_path: Path):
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


REVIEW_ROUTES = (
    ("GET", "/api/review-status"),
    ("GET", "/api/response-history"),
    ("GET", "/api/review-sessions"),
    ("POST", "/api/reviews/start"),
    ("POST", "/api/reviews/complete"),
    ("POST", "/api/reviews/abandon"),
    ("POST", "/api/responses"),
)
REVIEW_WRITE_ROUTES = (
    "/api/reviews/start",
    "/api/reviews/complete",
    "/api/reviews/abandon",
    "/api/responses",
)
PATH_LIKE_IDS = (
    "../",
    "..%2F",
    "C:%5CWindows%5Cwin.ini",
    "%2Fabsolute",
    "%5C",
)


def _protected_bytes(store: WorkspaceStore) -> dict[Path, bytes]:
    protected = {
        store.workspace_path: store.workspace_path.read_bytes(),
        store.responses_path: store.responses_path.read_bytes(),
    }
    snapshot_directory = store.directory / "snapshots"
    if snapshot_directory.exists():
        protected.update({path: path.read_bytes() for path in snapshot_directory.glob("*.json")})
    return protected


def _assert_unchanged(protected: dict[Path, bytes]) -> None:
    assert {path: path.read_bytes() for path in protected} == protected


def test_cli_review_lifecycle_is_canonical_json(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    directory = tmp_path / "meaning"
    assert main(["workspace", "init", str(directory)]) == 0
    capsys.readouterr()

    assert (
        main(
            [
                "workspace",
                "review-status",
                str(directory),
                "--node",
                "personal_profile",
                "--as-of",
                "2026-08-01T12:00:00+00:00",
            ]
        )
        == 0
    )
    status = json.loads(capsys.readouterr().out)
    assert status["summary"]["unanswered_count"] > 0

    assert (
        main(
            [
                "workspace",
                "review-start",
                str(directory),
                "--node",
                "personal_profile",
                "--mode",
                "unanswered",
                "--as-of",
                "2026-08-01T12:00:00+00:00",
            ]
        )
        == 0
    )
    session = json.loads(capsys.readouterr().out)
    question_id = session["question_ids"][0]

    assert (
        main(
            [
                "workspace",
                "answer",
                str(directory),
                question_id,
                "true",
                "--session",
                session["id"],
                "--reviewed-at",
                "2026-08-01T12:05:00+00:00",
            ]
        )
        == 0
    )
    answer = json.loads(capsys.readouterr().out)
    assert answer["event"]["kind"] == "changed"
    assert answer["event"]["origin"] == "cli"
    assert answer["event"]["session_id"] == session["id"]

    assert (
        main(
            [
                "workspace",
                "answer",
                str(directory),
                question_id,
                "true",
                "--session",
                session["id"],
                "--reviewed-at",
                "2026-08-01T12:10:00+00:00",
            ]
        )
        == 0
    )
    reaffirmed = json.loads(capsys.readouterr().out)
    assert reaffirmed["event"]["kind"] == "reaffirmed"

    assert (
        main(
            [
                "workspace",
                "review-complete",
                str(directory),
                session["id"],
                "--completed-at",
                "2026-08-01T12:30:00+00:00",
            ]
        )
        == 0
    )
    completed = json.loads(capsys.readouterr().out)
    assert completed["status"] == "completed"
    assert completed["changed_count"] == 1
    assert completed["reaffirmed_count"] == 1

    assert (
        main(
            [
                "workspace",
                "response-history",
                str(directory),
                "--question",
                question_id,
            ]
        )
        == 0
    )
    history = json.loads(capsys.readouterr().out)
    assert [item["kind"] for item in history["events"]] == [
        "reaffirmed",
        "changed",
    ]


def test_http_review_routes_preserve_origin_and_session(running_review_server) -> None:
    store, host, port = running_review_server
    authority = f"http://{host}:{port}"
    _, responses = store.load()

    status, session = _request(
        host,
        port,
        "POST",
        "/api/reviews/start",
        payload={
            "node_id": "personal_profile",
            "mode": "unanswered",
            "as_of": "2026-08-01T12:00:00+00:00",
            "expected_revision": responses.revision,
        },
        origin=authority,
    )
    assert status == 201
    question_id = session["question_ids"][0]

    _, started = store.load()
    status, result = _request(
        host,
        port,
        "POST",
        "/api/responses",
        payload={
            "question_id": question_id,
            "value": "false",
            "session_id": session["id"],
            "origin": "cli",
            "reviewed_at": "2026-08-01T12:05:00+00:00",
            "expected_revision": started.revision,
        },
        origin=authority,
    )
    assert status == 200
    assert result["event"]["origin"] == "browser"
    assert result["event"]["session_id"] == session["id"]

    status, review = _request(
        host,
        port,
        "GET",
        "/api/review-status?node_id=personal_profile&as_of=2026-08-01T12%3A06%3A00%2B00%3A00",
    )
    assert status == 200
    state = next(item for item in review["questions"] if item["question_id"] == question_id)
    assert state["last_reviewed_at"] == "2026-08-01T12:05:00+00:00"

    status, history = _request(
        host,
        port,
        "GET",
        f"/api/response-history?question_id={question_id}",
    )
    assert status == 200
    assert history["events"][0]["session_id"] == session["id"]

    status, sessions = _request(host, port, "GET", "/api/review-sessions")
    assert status == 200
    assert sessions["active_session_id"] == session["id"]

    _, answered = store.load()
    status, completed = _request(
        host,
        port,
        "POST",
        "/api/reviews/complete",
        payload={
            "session_id": session["id"],
            "completed_at": "2026-08-01T12:10:00+00:00",
            "expected_revision": answered.revision,
        },
        origin=authority,
    )
    assert status == 200
    assert completed["status"] == "completed"

    _, closed = store.load()
    status, second_session = _request(
        host,
        port,
        "POST",
        "/api/reviews/start",
        payload={
            "node_id": "personal_profile",
            "mode": "unanswered",
            "as_of": "2026-08-01T12:15:00+00:00",
            "expected_revision": closed.revision,
        },
    )
    assert status == 201

    _, restarted = store.load()
    status, abandoned = _request(
        host,
        port,
        "POST",
        "/api/reviews/abandon",
        payload={
            "session_id": second_session["id"],
            "completed_at": "2026-08-01T12:20:00+00:00",
            "expected_revision": restarted.revision,
        },
    )
    assert status == 200
    assert abandoned["status"] == "abandoned"


def test_cross_origin_review_start_is_rejected_without_mutation(running_review_server) -> None:
    store, host, port = running_review_server
    before = store.responses_path.read_bytes()
    _, responses = store.load()

    status, body = _request(
        host,
        port,
        "POST",
        "/api/reviews/start",
        payload={
            "node_id": "human",
            "mode": "all",
            "expected_revision": responses.revision,
        },
        origin="https://example.invalid",
    )

    assert status == 403
    assert "cross-origin" in str(body["error"])
    assert store.responses_path.read_bytes() == before


def test_all_review_routes_reject_missing_and_invalid_host_without_mutation(
    running_review_server,
) -> None:
    store, host, port = running_review_server
    protected = _protected_bytes(store)
    for method, path in REVIEW_ROUTES:
        body = b"{}" if method == "POST" else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        status, response_headers, raw = _raw_request(
            host,
            port,
            method,
            path,
            body=body,
            headers=headers,
            skip_host=True,
        )
        assert status == 403, path
        assert json.loads(raw) == {"error": "request Host is not allowed"}
        assert "access-control-allow-origin" not in response_headers
        _assert_unchanged(protected)

        hostile_headers = dict(headers)
        hostile_headers["Host"] = f"evil.example:{port}"
        status, response_headers, raw = _raw_request(
            host,
            port,
            method,
            path,
            body=body,
            headers=hostile_headers,
        )
        assert status == 403, path
        assert json.loads(raw) == {"error": "request Host is not allowed"}
        assert "access-control-allow-origin" not in response_headers
        _assert_unchanged(protected)


def test_all_review_write_routes_reject_transport_and_json_errors_without_mutation(
    running_review_server,
) -> None:
    store, host, port = running_review_server
    protected = _protected_bytes(store)
    invalid_requests = (
        (
            b"{}",
            {
                "Content-Type": "application/json",
                "Origin": "https://example.invalid",
            },
            403,
        ),
        (b"{}", {"Content-Type": "application/json-seq"}, 400),
        (b"\xff", {"Content-Type": "application/json"}, 400),
        (b'{"expected_revision":NaN}', {"Content-Type": "application/json"}, 400),
        (
            b"",
            {
                "Content-Type": "application/json",
                "Content-Length": str(MAX_JSON_BODY + 1),
            },
            400,
        ),
        (
            b'{"expected_revision":"1"}',
            {"Content-Type": "application/json"},
            400,
        ),
    )
    for path in REVIEW_WRITE_ROUTES:
        for body, headers, expected_status in invalid_requests:
            status, response_headers, raw = _raw_request(
                host,
                port,
                "POST",
                path,
                body=body,
                headers=headers,
            )
            assert status == expected_status, (path, body)
            assert "error" in json.loads(raw)
            assert "Traceback" not in raw.decode("utf-8")
            assert "access-control-allow-origin" not in response_headers
            _assert_unchanged(protected)


def test_review_write_routes_reject_stale_revisions_without_mutation(
    running_review_server,
) -> None:
    store, host, port = running_review_server
    service = WorkspaceService(store)
    _, initial = store.load()
    current = service.set_response(
        question_id="personal_explore",
        value="true",
        expected_revision=initial.revision,
        reviewed_at="2026-08-01T11:55:00+00:00",
    )

    stale_response_payload = {
        "question_id": "personal_questions",
        "value": "false",
        "expected_revision": initial.revision,
    }
    protected = _protected_bytes(store)
    status, body = _request(
        host,
        port,
        "POST",
        "/api/responses",
        payload=stale_response_payload,
    )
    assert status == 409
    assert "revision conflict" in str(body["error"])
    _assert_unchanged(protected)

    status, body = _request(
        host,
        port,
        "POST",
        "/api/reviews/start",
        payload={
            "node_id": "personal_profile",
            "mode": "unanswered",
            "expected_revision": initial.revision,
        },
    )
    assert status == 409
    assert "revision conflict" in str(body["error"])
    _assert_unchanged(protected)

    session = service.start_review(
        node_id="personal_profile",
        mode="unanswered",
        expected_revision=current.revision,
        as_of="2026-08-01T12:00:00+00:00",
    )
    protected = _protected_bytes(store)
    for path in ("/api/reviews/complete", "/api/reviews/abandon"):
        status, body = _request(
            host,
            port,
            "POST",
            path,
            payload={
                "session_id": session.id,
                "expected_revision": current.revision,
            },
        )
        assert status == 409
        assert "revision conflict" in str(body["error"])
        _assert_unchanged(protected)


def test_invalid_session_answer_is_rejected_without_event(running_review_server) -> None:
    store, host, port = running_review_server
    _, responses = store.load()
    before = store.responses_path.read_bytes()

    status, body = _request(
        host,
        port,
        "POST",
        "/api/responses",
        payload={
            "question_id": "personal_explore",
            "value": "true",
            "session_id": "review_missing",
            "expected_revision": responses.revision,
        },
    )

    assert status == 400
    assert "unknown review session" in str(body["error"])
    assert store.responses_path.read_bytes() == before


def test_review_routes_reject_bad_timestamps_unknown_or_closed_sessions_and_nonqueue(
    running_review_server,
) -> None:
    store, host, port = running_review_server
    service = WorkspaceService(store)
    _, responses = store.load()
    protected = _protected_bytes(store)
    status, body = _request(host, port, "GET", "/api/review-status?as_of=")
    assert status == 400
    assert "error" in body
    _assert_unchanged(protected)

    for as_of in ("", "2026-08-01T12:00:00"):
        status, body = _request(
            host,
            port,
            "POST",
            "/api/reviews/start",
            payload={
                "node_id": "personal_profile",
                "mode": "unanswered",
                "as_of": as_of,
                "expected_revision": responses.revision,
            },
        )
        assert status == 400
        assert "error" in body
        _assert_unchanged(protected)

    session = service.start_review(
        node_id="personal_profile",
        mode="unanswered",
        expected_revision=responses.revision,
        as_of="2026-08-01T12:00:00+00:00",
    )
    workspace, started = store.load()
    protected = _protected_bytes(store)
    malformed_timestamp_requests = (
        (
            "/api/responses",
            {
                "question_id": session.question_ids[0],
                "value": "true",
                "session_id": session.id,
                "reviewed_at": "2026-08-01T12:05:00",
                "expected_revision": started.revision,
            },
        ),
        (
            "/api/responses",
            {
                "question_id": session.question_ids[0],
                "value": "true",
                "session_id": session.id,
                "reviewed_at": "",
                "expected_revision": started.revision,
            },
        ),
        (
            "/api/reviews/complete",
            {
                "session_id": session.id,
                "completed_at": "not-a-timestamp",
                "expected_revision": started.revision,
            },
        ),
        (
            "/api/reviews/complete",
            {
                "session_id": session.id,
                "completed_at": "",
                "expected_revision": started.revision,
            },
        ),
        (
            "/api/reviews/abandon",
            {
                "session_id": session.id,
                "completed_at": "2026-08-01T12:10:00",
                "expected_revision": started.revision,
            },
        ),
        (
            "/api/reviews/abandon",
            {
                "session_id": session.id,
                "completed_at": "",
                "expected_revision": started.revision,
            },
        ),
    )
    for path, payload in malformed_timestamp_requests:
        status, body = _request(host, port, "POST", path, payload=payload)
        assert status == 400, path
        assert "error" in body
        _assert_unchanged(protected)

    unknown_session_requests = (
        (
            "/api/responses",
            {
                "question_id": session.question_ids[0],
                "value": "true",
                "session_id": "review_missing",
                "expected_revision": started.revision,
            },
        ),
        (
            "/api/reviews/complete",
            {
                "session_id": "review_missing",
                "expected_revision": started.revision,
            },
        ),
        (
            "/api/reviews/abandon",
            {
                "session_id": "review_missing",
                "expected_revision": started.revision,
            },
        ),
    )
    for path, payload in unknown_session_requests:
        status, body = _request(host, port, "POST", path, payload=payload)
        assert status == 400, path
        assert "unknown review session" in str(body["error"])
        _assert_unchanged(protected)

    nonqueued = next(
        question.id
        for question in workspace.questions
        if question.active and question.id not in session.question_ids
    )
    status, body = _request(
        host,
        port,
        "POST",
        "/api/responses",
        payload={
            "question_id": nonqueued,
            "value": "true",
            "session_id": session.id,
            "expected_revision": started.revision,
        },
    )
    assert status == 400
    assert "not part of review session" in str(body["error"])
    _assert_unchanged(protected)

    closed = service.complete_review(
        session_id=session.id,
        expected_revision=started.revision,
        completed_at="2026-08-01T12:15:00+00:00",
    )
    _, closed_responses = store.load()
    protected = _protected_bytes(store)
    closed_requests = (
        (
            "/api/responses",
            {
                "question_id": session.question_ids[0],
                "value": "true",
                "session_id": closed.id,
                "expected_revision": closed_responses.revision,
            },
        ),
        (
            "/api/reviews/complete",
            {
                "session_id": closed.id,
                "expected_revision": closed_responses.revision,
            },
        ),
        (
            "/api/reviews/abandon",
            {
                "session_id": closed.id,
                "expected_revision": closed_responses.revision,
            },
        ),
    )
    for path, payload in closed_requests:
        status, body = _request(host, port, "POST", path, payload=payload)
        assert status == 400, path
        assert "closed" in str(body["error"]) or "not active" in str(body["error"])
        _assert_unchanged(protected)


def test_path_like_review_ids_and_alternate_routes_never_mutate_files(
    running_review_server,
) -> None:
    store, host, port = running_review_server
    _, responses = store.load()
    protected = _protected_bytes(store)
    for encoded_id in PATH_LIKE_IDS:
        decoded_id = unquote(encoded_id)
        requests = (
            ("GET", f"/api/review-status?node_id={encoded_id}", None),
            ("GET", f"/api/response-history?question_id={encoded_id}", None),
            (
                "POST",
                "/api/reviews/start",
                {
                    "node_id": decoded_id,
                    "mode": "all",
                    "expected_revision": responses.revision,
                },
            ),
            (
                "POST",
                "/api/responses",
                {
                    "question_id": decoded_id,
                    "value": "true",
                    "expected_revision": responses.revision,
                },
            ),
            (
                "POST",
                "/api/reviews/complete",
                {
                    "session_id": decoded_id,
                    "expected_revision": responses.revision,
                },
            ),
            (
                "POST",
                "/api/reviews/abandon",
                {
                    "session_id": decoded_id,
                    "expected_revision": responses.revision,
                },
            ),
        )
        for method, path, payload in requests:
            status, body = _request(host, port, method, path, payload=payload)
            assert status == 400, (path, encoded_id)
            assert "error" in body
            _assert_unchanged(protected)

        for method, base_path in REVIEW_ROUTES:
            alternate_path = f"{base_path}/{encoded_id}"
            payload = {"expected_revision": responses.revision} if method == "POST" else None
            status, body = _request(
                host,
                port,
                method,
                alternate_path,
                payload=payload,
            )
            assert status == 404, alternate_path
            assert body == {"error": "not found"}
            _assert_unchanged(protected)


def test_unexpected_review_route_error_is_generic_and_has_no_cors(
    running_review_server,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _store, host, port = running_review_server

    def fail_review_status(
        _self: WorkspaceService,
        **_kwargs: object,
    ) -> dict[str, object]:
        raise RuntimeError("secret event payload: reviewed_at=private")

    monkeypatch.setattr(WorkspaceService, "review_status", fail_review_status)
    status, headers, raw = _raw_request(host, port, "GET", "/api/review-status")

    assert status == 500
    assert json.loads(raw) == {"error": "internal server error"}
    assert b"secret event payload" not in raw
    assert b"Traceback" not in raw
    assert "access-control-allow-origin" not in headers


def test_v030_response_fixture_loads_unchanged_then_upgrades_on_explicit_answer(
    tmp_path: Path,
) -> None:
    fixture = Path(__file__).parent / "fixtures" / "responses-v030.json"
    fixture_bytes = fixture.read_bytes()
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    store.responses_path.write_bytes(fixture_bytes)
    before_hash = hashlib.sha256(store.responses_path.read_bytes()).hexdigest()
    files_before = sorted(path.name for path in store.directory.iterdir())

    workspace, responses = store.load()
    before_scorecard = build_workspace_scorecard(
        workspace,
        responses,
        generated_at="2026-07-02T12:00:00+00:00",
    )
    state = next(
        item
        for item in build_question_review_states(
            workspace,
            responses,
            node_id="personal_profile",
            as_of="2026-07-02T12:00:00+00:00",
        )
        if item.question_id == "personal_explore"
    )

    assert responses.values["personal_explore"] is WorkspaceAnswer.TRUE
    assert responses.events == ()
    assert responses.review_sessions == ()
    assert responses.event_history_start_revision is None
    assert state.status is ReviewQuestionStatus.UNTRACKED
    assert state.last_reviewed_at is None
    assert state.due_at is None
    assert store.responses_path.read_bytes() == fixture_bytes
    assert hashlib.sha256(store.responses_path.read_bytes()).hexdigest() == before_hash
    assert sorted(path.name for path in store.directory.iterdir()) == files_before

    saved = WorkspaceService(store).set_response(
        question_id="personal_explore",
        value="true",
        expected_revision=responses.revision,
        reviewed_at="2026-07-02T12:05:00+00:00",
    )
    after_scorecard = build_workspace_scorecard(
        workspace,
        saved,
        generated_at="2026-07-02T12:06:00+00:00",
    )
    before_math = [
        (
            item.attribute_id,
            item.raw_score,
            item.answered_minimum,
            item.answered_maximum,
            item.normalized_score,
            item.centered_score,
        )
        for item in before_scorecard.attribute_scores
    ]
    after_math = [
        (
            item.attribute_id,
            item.raw_score,
            item.answered_minimum,
            item.answered_maximum,
            item.normalized_score,
            item.centered_score,
        )
        for item in after_scorecard.attribute_scores
    ]

    assert len(saved.events) == 1
    assert saved.events[0].kind.value == "reaffirmed"
    assert saved.events[0].origin.value == "api"
    assert saved.events[0].reviewed_at == "2026-07-02T12:05:00+00:00"
    assert saved.review_sessions == ()
    assert saved.event_history_start_revision == responses.revision
    assert before_math == after_math
    assert sorted(path.name for path in store.directory.iterdir()) == files_before


def test_pre_marker_document_with_explicit_empty_events_keeps_history_unavailable(
    tmp_path: Path,
) -> None:
    fixture = Path(__file__).parent / "fixtures" / "responses-v030.json"
    document = json.loads(fixture.read_text(encoding="utf-8"))
    document["revision"] = 2
    document["events"] = []
    document["review_sessions"] = []
    document.pop("event_history_start_revision", None)
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    store.responses_path.write_text(json.dumps(document), encoding="utf-8")

    _workspace, responses = store.load()
    history = WorkspaceService(store).response_history()

    assert responses.event_history_start_revision is None
    assert history["event_history_available"] is False
    assert history["event_history_start_revision"] is None
