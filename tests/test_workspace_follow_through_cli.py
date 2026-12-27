from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from true_false_processor.cli import main
from true_false_processor.workspace_follow_through import WorkspaceFollowThrough
from true_false_processor.workspace_follow_through_store import FollowThroughStore
from true_false_processor.workspace_models import (
    ReviewMode,
    ReviewSession,
    ReviewSessionStatus,
)
from true_false_processor.workspace_store import WorkspaceStore


def _load(path: Path) -> dict:
    document = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def test_schema_cli_exports_follow_through_contract(tmp_path: Path) -> None:
    output = tmp_path / "follow-through.schema.json"

    assert main(["schema", "workspace-follow-through", "--output", str(output)]) == 0

    document = _load(output)
    assert document["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert "Follow-Through v1.0" in document["title"]


def test_follow_list_uses_one_follow_through_revision(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    output = tmp_path / "list.json"
    assert main(["workspace", "init", str(workspace)]) == 0
    original_load = FollowThroughStore.load
    load_count = 0

    def counted_load(store: FollowThroughStore) -> WorkspaceFollowThrough:
        nonlocal load_count
        load_count += 1
        return original_load(store)

    monkeypatch.setattr(FollowThroughStore, "load", counted_load)
    assert (
        main(
            [
                "workspace",
                "follow-list",
                str(workspace),
                "--output",
                str(output),
            ]
        )
        == 0
    )
    assert load_count == 1
    assert _load(output) == {
        "follow_through_revision": 1,
        "record_count": 0,
        "records": [],
    }


def test_follow_create_accepts_repeatable_review_sessions_and_rejects_unknown_atomically(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workspace_path = tmp_path / "workspace"
    output = tmp_path / "created.json"
    assert main(["workspace", "init", str(workspace_path)]) == 0
    store = WorkspaceStore(workspace_path)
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

    assert (
        main(
            [
                "workspace",
                "follow-create",
                str(workspace_path),
                "--expected-revision",
                "1",
                "--record-id",
                "follow_reviews",
                "--type",
                "action",
                "--node",
                workspace.human_id,
                "--title",
                "Review-linked action",
                "--review-session",
                "review_one",
                "--review-session",
                "review_two",
                "--review-session",
                "review_one",
                "--occurred-at",
                "2026-08-12T02:00:00Z",
                "--output",
                str(output),
            ]
        )
        == 0
    )
    assert _load(output)["record"]["linked_review_session_ids"] == [
        "review_one",
        "review_two",
    ]
    follow_path = workspace_path / "follow-through.json"
    persisted = _load(follow_path)
    assert persisted["records"][0]["linked_review_session_ids"] == [
        "review_one",
        "review_two",
    ]
    assert "linked_review_session_id" not in persisted["records"][0]

    before = follow_path.read_bytes()
    with pytest.raises(SystemExit) as rejected:
        main(
            [
                "workspace",
                "follow-create",
                str(workspace_path),
                "--expected-revision",
                "2",
                "--record-id",
                "follow_unknown_review",
                "--type",
                "action",
                "--node",
                workspace.human_id,
                "--title",
                "Unknown review",
                "--review-session",
                "review_one",
                "--review-session",
                "review_missing",
            ]
        )
    assert rejected.value.code == 2
    assert follow_path.read_bytes() == before
    assert "Traceback" not in capsys.readouterr().err


@pytest.mark.parametrize(
    ("field", "value"),
    (("records", [1]), ("events", [None]), ("missing_plural", None)),
)
def test_follow_list_rejects_malformed_persisted_shapes_without_traceback_or_rewrite(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    field: str,
    value: object,
) -> None:
    workspace_path = tmp_path / "workspace"
    assert main(["workspace", "init", str(workspace_path)]) == 0
    follow_path = workspace_path / "follow-through.json"
    raw = _load(follow_path)
    if field == "missing_plural":
        raw["records"] = [
            {
                "id": "follow_bad",
                "record_type": "action",
                "node_id": "human",
                "title": "Malformed",
                "description": "",
                "status": "planned",
                "created_at": "2026-08-12T00:00:00Z",
                "updated_at": "2026-08-12T00:00:00Z",
                "target_date": None,
                "linked_attribute_ids": [],
                "linked_question_ids": [],
                "linked_insight_id": None,
                "baseline_snapshot_id": None,
                "follow_up_snapshot_id": None,
                "rationale": "",
                "resolution_note": "",
                "tags": [],
            }
        ]
    else:
        raw[field] = value
    follow_path.write_text(json.dumps(raw) + "\n", encoding="utf-8")
    before = follow_path.read_bytes()

    with pytest.raises(SystemExit) as rejected:
        main(["workspace", "follow-list", str(workspace_path)])
    assert rejected.value.code == 2
    captured = capsys.readouterr().err
    assert "Traceback" not in captured
    assert "TypeError" not in captured
    assert str(workspace_path) not in captured
    assert follow_path.read_bytes() == before


def test_follow_through_cli_lifecycle_and_export(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    created_output = tmp_path / "created.json"
    activated_output = tmp_path / "activated.json"
    observation_output = tmp_path / "observation.json"
    completed_output = tmp_path / "completed.json"
    list_output = tmp_path / "list.json"
    show_output = tmp_path / "show.json"
    timeline_output = tmp_path / "timeline.json"
    export_output = tmp_path / "follow-through-export.json"
    html_output = tmp_path / "follow-through-export.html"

    assert main(["workspace", "init", str(workspace)]) == 0
    workspace_document = _load(workspace / "workspace.json")
    node_id = next(item["id"] for item in workspace_document["nodes"] if item["id"] != "human")
    attribute_id = workspace_document["attributes"][0]["id"]
    question_id = workspace_document["questions"][0]["id"]

    assert (
        main(
            [
                "workspace",
                "follow-create",
                str(workspace),
                "--expected-revision",
                "1",
                "--record-id",
                "follow_001",
                "--type",
                "action",
                "--node",
                node_id,
                "--title",
                "Clarify <script>the next decision</script>",
                "--description",
                "A deliberate action linked to explicit evidence.",
                "--attribute",
                attribute_id,
                "--question",
                question_id,
                "--rationale",
                "The linked evidence is currently limiting clarity.",
                "--occurred-at",
                "2026-08-12T01:00:00Z",
                "--output",
                str(created_output),
            ]
        )
        == 0
    )
    assert _load(created_output)["event"]["kind"] == "created"

    assert (
        main(
            [
                "workspace",
                "follow-activate",
                str(workspace),
                "follow_001",
                "--expected-revision",
                "2",
                "--occurred-at",
                "2026-08-12T02:00:00Z",
                "--output",
                str(activated_output),
            ]
        )
        == 0
    )
    assert _load(activated_output)["record"]["status"] == "active"

    assert (
        main(
            [
                "workspace",
                "follow-observe",
                str(workspace),
                "follow_001",
                "--expected-revision",
                "3",
                "--note",
                "The first attempt exposed a missing dependency.",
                "--occurred-at",
                "2026-08-12T03:00:00Z",
                "--output",
                str(observation_output),
            ]
        )
        == 0
    )
    assert _load(observation_output)["event"]["kind"] == "observation_added"

    assert (
        main(
            [
                "workspace",
                "follow-complete",
                str(workspace),
                "follow_001",
                "--expected-revision",
                "4",
                "--note",
                "Completed without claiming that the action caused a score change.",
                "--occurred-at",
                "2026-08-12T04:00:00Z",
                "--output",
                str(completed_output),
            ]
        )
        == 0
    )
    assert _load(completed_output)["record"]["status"] == "completed"

    assert (
        main(
            [
                "workspace",
                "follow-list",
                str(workspace),
                "--status",
                "completed",
                "--output",
                str(list_output),
            ]
        )
        == 0
    )
    assert _load(list_output)["record_count"] == 1

    assert (
        main(
            [
                "workspace",
                "follow-show",
                str(workspace),
                "follow_001",
                "--output",
                str(show_output),
            ]
        )
        == 0
    )
    assert len(_load(show_output)["events"]) == 4

    assert (
        main(
            [
                "workspace",
                "follow-timeline",
                str(workspace),
                "--record",
                "follow_001",
                "--output",
                str(timeline_output),
            ]
        )
        == 0
    )
    assert _load(timeline_output)["events"][0]["kind"] == "completed"

    assert (
        main(
            [
                "workspace",
                "follow-export",
                str(workspace),
                "--output",
                str(export_output),
            ]
        )
        == 0
    )
    exported = _load(export_output)
    assert exported["records"][0]["id"] == "follow_001"
    assert "does not establish causation" in exported["notice"]

    assert (
        main(
            [
                "workspace",
                "follow-export",
                str(workspace),
                "--format",
                "html",
                "--output",
                str(html_output),
            ]
        )
        == 0
    )
    rendered_html = html_output.read_text(encoding="utf-8")
    assert "<script>" not in rendered_html
    assert "&lt;script&gt;" in rendered_html
    assert "does not establish causation" in rendered_html


def test_cli_snapshot_created_at_and_follow_compare(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workspace = tmp_path / "workspace"
    comparison_output = tmp_path / "comparison.json"
    assert main(["workspace", "init", str(workspace)]) == 0
    workspace_document = _load(workspace / "workspace.json")
    attribute_id = workspace_document["attributes"][0]["id"]

    assert (
        main(
            [
                "workspace",
                "snapshot",
                str(workspace),
                "--created-at",
                "2026-08-12T00:00:00Z",
                "--label",
                "Deterministic baseline",
            ]
        )
        == 0
    )
    baseline = _load(next((workspace / "snapshots").glob("*.json")))
    assert baseline["created_at"] == "2026-08-12T00:00:00Z"

    assert (
        main(
            [
                "workspace",
                "follow-create",
                str(workspace),
                "--expected-revision",
                "1",
                "--record-id",
                "follow_compare",
                "--type",
                "experiment",
                "--node",
                workspace_document["human_id"],
                "--title",
                "Compare explicit snapshots",
                "--attribute",
                attribute_id,
                "--occurred-at",
                "2026-08-12T01:00:00Z",
            ]
        )
        == 0
    )
    assert (
        main(
            [
                "workspace",
                "follow-link-snapshot",
                str(workspace),
                "follow_compare",
                baseline["snapshot_id"],
                "--slot",
                "baseline",
                "--expected-revision",
                "2",
                "--occurred-at",
                "2026-08-12T01:10:00Z",
            ]
        )
        == 0
    )
    assert (
        main(
            [
                "workspace",
                "snapshot",
                str(workspace),
                "--created-at",
                "2026-08-12T02:00:00Z",
                "--label",
                "Deterministic follow-up",
            ]
        )
        == 0
    )
    snapshots = sorted(
        (_load(path) for path in (workspace / "snapshots").glob("*.json")),
        key=lambda item: item["created_at"],
    )
    follow_up = snapshots[-1]
    assert (
        main(
            [
                "workspace",
                "follow-link-snapshot",
                str(workspace),
                "follow_compare",
                follow_up["snapshot_id"],
                "--slot",
                "follow_up",
                "--expected-revision",
                "3",
                "--occurred-at",
                "2026-08-12T02:10:00Z",
            ]
        )
        == 0
    )
    assert (
        main(
            [
                "workspace",
                "follow-compare",
                str(workspace),
                "follow_compare",
                "--output",
                str(comparison_output),
            ]
        )
        == 0
    )
    comparison = _load(comparison_output)
    assert comparison["series"]["point_count"] == 2
    assert comparison["series"]["comparisons"][0]["follow_through_record_ids"] == ["follow_compare"]
    assert "does not establish causation" in comparison["series"]["notice"]
    capsys.readouterr()


def test_stale_follow_through_cli_write_returns_error_without_mutation(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workspace = tmp_path / "workspace"
    assert main(["workspace", "init", str(workspace)]) == 0
    workspace_document = _load(workspace / "workspace.json")
    assert (
        main(
            [
                "workspace",
                "follow-create",
                str(workspace),
                "--expected-revision",
                "1",
                "--record-id",
                "follow_001",
                "--type",
                "goal",
                "--node",
                workspace_document["human_id"],
                "--title",
                "Create a comparable baseline",
                "--occurred-at",
                "2026-08-12T01:00:00Z",
            ]
        )
        == 0
    )
    follow_path = workspace / "follow-through.json"
    before = follow_path.read_bytes()

    capsys.readouterr()
    with pytest.raises(SystemExit) as caught:
        main(
            [
                "workspace",
                "follow-activate",
                str(workspace),
                "follow_001",
                "--expected-revision",
                "1",
                "--occurred-at",
                "2026-08-12T02:00:00Z",
            ]
        )
    assert caught.value.code == 2
    diagnostics = capsys.readouterr().err
    assert "revision conflict" in diagnostics
    assert "Traceback" not in diagnostics
    assert follow_path.read_bytes() == before
