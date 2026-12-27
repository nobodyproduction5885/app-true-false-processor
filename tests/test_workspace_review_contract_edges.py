from __future__ import annotations

import http.client
import json
import threading
from collections.abc import Iterator
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pytest

from true_false_processor.schema import SchemaError
from true_false_processor.workspace_defaults import default_responses, default_workspace
from true_false_processor.workspace_models import (
    ResponseEvent,
    ResponseEventKind,
    ResponseOrigin,
    ReviewMode,
    ReviewSession,
    ReviewSessionStatus,
    WorkspaceAnswer,
)
from true_false_processor.workspace_review import response_history
from true_false_processor.workspace_server import create_workspace_server
from true_false_processor.workspace_service import WorkspaceService
from true_false_processor.workspace_snapshots import (
    compare_workspace_snapshot,
    save_workspace_snapshot,
)
from true_false_processor.workspace_store import WorkspaceStore
from true_false_processor.workspace_validation import (
    parse_workspace,
    parse_workspace_responses,
)

MOMENT = "2026-08-01T12:00:00+00:00"


@pytest.fixture
def response_server(
    tmp_path: Path,
) -> Iterator[tuple[WorkspaceStore, str, int]]:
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


def test_response_post_without_origin_records_api_assigned_origin(
    response_server: tuple[WorkspaceStore, str, int],
) -> None:
    store, host, port = response_server
    _, responses = store.load()
    body = json.dumps(
        {
            "question_id": "personal_explore",
            "value": "true",
            "expected_revision": responses.revision,
            "origin": "browser",
            "reviewed_at": MOMENT,
        }
    ).encode("utf-8")
    connection = http.client.HTTPConnection(host, port, timeout=5)
    connection.request(
        "POST",
        "/api/responses",
        body=body,
        headers={"Content-Type": "application/json"},
    )
    response = connection.getresponse()
    document = json.loads(response.read())
    connection.close()

    assert response.status == 200
    assert document["event"]["origin"] == "api"
    _, stored = store.load()
    assert stored.events[-1].origin is ResponseOrigin.API
    assert stored.events[-1].id == document["event"]["id"]


def test_event_revisions_may_skip_but_must_strictly_increase() -> None:
    workspace = default_workspace()
    document = default_responses(workspace).to_dict()
    document["revision"] = 4
    document["updated_at"] = "2026-08-01T12:10:00+00:00"
    document["values"] = {
        "personal_explore": "true",
        "personal_questions": "false",
    }
    document["events"] = [
        {
            "id": "evt_revision_2",
            "question_id": "personal_explore",
            "previous_value": "unanswered",
            "value": "true",
            "kind": "changed",
            "reviewed_at": MOMENT,
            "response_revision": 2,
            "origin": "api",
            "session_id": None,
        },
        {
            "id": "evt_revision_4",
            "question_id": "personal_questions",
            "previous_value": "unanswered",
            "value": "false",
            "kind": "changed",
            "reviewed_at": "2026-08-01T12:10:00+00:00",
            "response_revision": 4,
            "origin": "api",
            "session_id": None,
        },
    ]

    parsed = parse_workspace_responses(document, workspace)
    assert [event.response_revision for event in parsed.events] == [2, 4]

    non_increasing = deepcopy(document)
    non_increasing["events"][1]["response_revision"] = 2
    with pytest.raises(SchemaError, match="revisions must be strictly increasing"):
        parse_workspace_responses(non_increasing, workspace)


def test_deleted_question_history_remains_usable_only_in_closed_sessions() -> None:
    workspace = default_workspace()
    deleted_question_id = "personal_explore"
    deleted_workspace = parse_workspace(
        replace(
            workspace,
            questions=tuple(
                question for question in workspace.questions if question.id != deleted_question_id
            ),
        ).to_dict()
    )
    event = ResponseEvent(
        id="evt_deleted_question",
        question_id=deleted_question_id,
        previous_value=WorkspaceAnswer.UNANSWERED,
        value=WorkspaceAnswer.TRUE,
        kind=ResponseEventKind.CHANGED,
        reviewed_at="2026-07-01T12:05:00+00:00",
        response_revision=2,
        origin=ResponseOrigin.API,
        session_id="review_deleted_question",
    )
    closed_session = ReviewSession(
        id="review_deleted_question",
        node_id="personal_profile",
        node_path=("My Human Profile", "Personal Profile"),
        mode=ReviewMode.ALL,
        question_ids=(deleted_question_id,),
        started_at="2026-07-01T12:00:00+00:00",
        start_response_revision=1,
        status=ReviewSessionStatus.COMPLETED,
        completed_at="2026-07-01T12:10:00+00:00",
        end_response_revision=3,
        reviewed_question_ids=(deleted_question_id,),
        changed_count=1,
    )
    historical = replace(
        default_responses(workspace),
        revision=4,
        updated_at="2026-07-01T12:10:00+00:00",
        events=(event,),
        review_sessions=(closed_session,),
    )

    parsed = parse_workspace_responses(historical.to_dict(), deleted_workspace)
    assert response_history(parsed, question_id=deleted_question_id) == (event,)
    assert parsed.review_sessions == (closed_session,)

    active_session = replace(
        closed_session,
        status=ReviewSessionStatus.ACTIVE,
        completed_at=None,
        end_response_revision=None,
    )
    active_document = replace(
        historical,
        review_sessions=(active_session,),
    ).to_dict()
    with pytest.raises(SchemaError, match="references unknown questions"):
        parse_workspace_responses(active_document, deleted_workspace)


def test_snapshot_comparison_reports_nonzero_untracked_count_delta(
    tmp_path: Path,
) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    service = WorkspaceService(store)
    _, responses = store.load()
    legacy = store.save_responses(
        replace(
            responses,
            values={"personal_explore": WorkspaceAnswer.TRUE},
        ),
        expected_revision=responses.revision,
    )
    _, snapshot_path = save_workspace_snapshot(
        store,
        node_id="personal_profile",
        created_at="2026-08-01T12:00:00+00:00",
    )
    service.set_response(
        question_id="personal_explore",
        value="true",
        expected_revision=legacy.revision,
        reviewed_at="2026-08-01T12:05:00+00:00",
    )

    comparison = compare_workspace_snapshot(
        store,
        snapshot_path,
        compared_at="2026-08-01T12:10:00+00:00",
    )
    curiosity = next(
        delta
        for delta in comparison.measure_deltas
        if delta.attribute_id == "personal_curiosity_tendency"
    )
    assert curiosity.previous_untracked_count == 1
    assert curiosity.current_untracked_count == 0
    assert curiosity.untracked_count_delta == -1
