from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

import true_false_processor.workspace_snapshots as snapshots_module
from true_false_processor import io_utils
from true_false_processor.schema import SchemaError
from true_false_processor.workspace_service import WorkspaceService
from true_false_processor.workspace_snapshots import (
    compare_workspace_snapshot,
    list_workspace_snapshots,
    load_workspace_snapshot,
    save_workspace_snapshot,
)
from true_false_processor.workspace_store import WorkspaceStore


def test_snapshot_is_schema_valid_immutable_and_fractional_time_safe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    workspace_bytes = store.workspace_path.read_bytes()
    responses_bytes = store.responses_path.read_bytes()
    fixed_id = "20260801t095512123456z_human_deadbeef"
    monkeypatch.setattr(snapshots_module, "_snapshot_id", lambda _created_at, _node_id: fixed_id)
    snapshot, path = save_workspace_snapshot(
        store,
        node_id="human",
        label="Baseline",
        created_at="2026-08-01T04:55:12.123456-05:00",
    )

    assert path.parent == store.directory / "snapshots"
    assert path.name == f"{fixed_id}.json"
    assert snapshot.snapshot_id == fixed_id
    assert load_workspace_snapshot(path) == snapshot
    assert snapshot.label == "Baseline"
    assert snapshot.scorecard["node_id"] == "human"
    assert store.workspace_path.read_bytes() == workspace_bytes
    assert store.responses_path.read_bytes() == responses_bytes

    original = path.read_bytes()
    with pytest.raises(FileExistsError, match="snapshot already exists"):
        save_workspace_snapshot(
            store,
            node_id="human",
            label="Replacement attempt",
            created_at="2026-08-01T04:55:12.123456-05:00",
        )
    assert path.read_bytes() == original


def test_snapshot_identifier_formats_fractional_offset_time(tmp_path: Path) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    snapshot, path = save_workspace_snapshot(
        store,
        node_id="human",
        created_at="2026-08-01T04:55:12.123456-05:00",
    )

    assert "." not in snapshot.snapshot_id
    assert snapshot.snapshot_id.startswith("20260801t095512123456z_human_")
    assert path.name == f"{snapshot.snapshot_id}.json"


def test_snapshot_history_is_newest_first_and_filterable(tmp_path: Path) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    first, first_path = save_workspace_snapshot(
        store,
        node_id="personal_profile",
        label="Personal baseline",
        created_at="2026-08-01T23:00:00-05:00",
    )
    second, second_path = save_workspace_snapshot(
        store,
        node_id="human",
        label="Human follow-up",
        created_at="2026-08-02T00:00:00+14:00",
    )

    history = list_workspace_snapshots(store)
    assert [(item.snapshot_id, path) for item, path in history] == [
        (first.snapshot_id, first_path),
        (second.snapshot_id, second_path),
    ]
    personal = list_workspace_snapshots(store, node_id="personal_profile")
    assert [(item.snapshot_id, path) for item, path in personal] == [
        (first.snapshot_id, first_path)
    ]


def test_snapshot_comparison_reports_scoped_measure_deltas(tmp_path: Path) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    service = WorkspaceService(store)
    _, responses = store.load()
    service.set_response(
        question_id="personal_plan",
        value="false",
        expected_revision=responses.revision,
    )
    snapshot, path = save_workspace_snapshot(
        store,
        node_id="personal_profile",
        label="Before planning change",
        created_at="2026-08-01T10:00:00+00:00",
    )

    workspace, _ = store.load()
    service.add_question(
        node_id="personal_profile",
        text="I can describe the structure for this new comparison evidence.",
        contributions=[
            {
                "attribute_id": "personal_structure_capacity",
                "true_points": 1,
                "false_points": -1,
                "role": "primary",
                "rationale": "Exercises evidence-count deltas across immutable history.",
            }
        ],
        expected_revision=workspace.revision,
    )
    _, responses = store.load()
    service.set_response(
        question_id="personal_plan",
        value="true",
        expected_revision=responses.revision,
    )
    workspace_before = store.workspace_path.read_bytes()
    responses_before = store.responses_path.read_bytes()
    snapshot_before = path.read_bytes()
    comparison = compare_workspace_snapshot(
        store,
        path,
        compared_at="2026-08-02T10:00:00+00:00",
    )
    structure = next(
        item
        for item in comparison.measure_deltas
        if item.attribute_id == "personal_structure_capacity"
    )

    assert comparison.snapshot_id == snapshot.snapshot_id
    assert comparison.node_id == "personal_profile"
    assert structure.subject_scope == "person"
    assert structure.previous_score == 0.0
    assert structure.current_score == 100.0
    assert structure.score_delta == 100.0
    assert structure.completeness_delta < 0
    assert structure.evidence_count_delta == 1
    assert comparison.current_responses_revision > comparison.previous_responses_revision
    assert store.workspace_path.read_bytes() == workspace_before
    assert store.responses_path.read_bytes() == responses_before
    assert path.read_bytes() == snapshot_before


def test_snapshot_comparison_reports_review_and_event_deltas(tmp_path: Path) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    service = WorkspaceService(store)
    _, responses = store.load()
    saved = service.set_response(
        question_id="personal_plan",
        value="false",
        expected_revision=responses.revision,
        reviewed_at="2026-01-01T00:00:00+00:00",
    )
    _snapshot, path = save_workspace_snapshot(
        store,
        node_id="personal_profile",
        created_at="2026-01-02T00:00:00+00:00",
    )
    saved = service.set_response(
        question_id="personal_plan",
        value="false",
        expected_revision=saved.revision,
        reviewed_at="2026-01-03T00:00:00+00:00",
    )
    saved = service.set_response(
        question_id="personal_plan",
        value="true",
        expected_revision=saved.revision,
        reviewed_at="2026-01-04T00:00:00+00:00",
    )
    service.set_response(
        question_id="personal_plan",
        value="unanswered",
        expected_revision=saved.revision,
        reviewed_at="2026-01-05T00:00:00+00:00",
    )

    before = path.read_bytes()
    comparison = compare_workspace_snapshot(
        store,
        path,
        compared_at="2026-01-06T00:00:00+00:00",
    )
    structure = next(
        item
        for item in comparison.measure_deltas
        if item.attribute_id == "personal_structure_capacity"
    )

    assert comparison.events_since_snapshot_available
    assert comparison.changed_events_since_snapshot == 1
    assert comparison.reaffirmed_events_since_snapshot == 1
    assert comparison.cleared_events_since_snapshot == 1
    assert structure.previous_freshness == 100.0
    assert structure.current_freshness is None
    assert structure.freshness_delta is None
    assert structure.unanswered_count_delta == 1
    assert structure.due_count_delta == 0
    assert structure.untracked_count_delta == 0
    assert path.read_bytes() == before


def test_snapshot_comparison_reports_positive_and_negative_freshness_delta(
    tmp_path: Path,
) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    service = WorkspaceService(store)
    _, responses = store.load()
    saved = service.set_response(
        question_id="personal_plan",
        value="true",
        expected_revision=responses.revision,
        reviewed_at="2026-01-01T00:00:00+00:00",
    )
    _current_snapshot, current_path = save_workspace_snapshot(
        store,
        node_id="personal_profile",
        created_at="2026-01-02T00:00:00+00:00",
    )
    stale_comparison = compare_workspace_snapshot(
        store,
        current_path,
        compared_at="2027-01-01T00:00:00+00:00",
    )
    stale_structure = next(
        item
        for item in stale_comparison.measure_deltas
        if item.attribute_id == "personal_structure_capacity"
    )
    assert stale_structure.freshness_delta == -100.0
    assert stale_structure.due_count_delta == 1

    _due_snapshot, due_path = save_workspace_snapshot(
        store,
        node_id="personal_profile",
        created_at="2027-01-01T00:00:00+00:00",
    )
    service.set_response(
        question_id="personal_plan",
        value="true",
        expected_revision=saved.revision,
        reviewed_at="2027-01-01T12:00:00+00:00",
    )
    fresh_comparison = compare_workspace_snapshot(
        store,
        due_path,
        compared_at="2027-01-02T00:00:00+00:00",
    )
    fresh_structure = next(
        item
        for item in fresh_comparison.measure_deltas
        if item.attribute_id == "personal_structure_capacity"
    )
    assert fresh_structure.freshness_delta == 100.0
    assert fresh_structure.due_count_delta == -1


def test_v030_snapshot_and_responses_load_additively_without_writes(
    tmp_path: Path,
) -> None:
    fixture_directory = Path(__file__).parent / "fixtures"
    snapshot_path = fixture_directory / "snapshot-v030.json"
    response_fixture = fixture_directory / "responses-v030.json"
    snapshot_bytes = snapshot_path.read_bytes()
    response_bytes = response_fixture.read_bytes()
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    store.responses_path.write_bytes(response_bytes)
    workspace_bytes = store.workspace_path.read_bytes()

    snapshot = load_workspace_snapshot(snapshot_path)
    comparison = compare_workspace_snapshot(
        store,
        snapshot_path,
        compared_at="2026-07-02T12:00:00+00:00",
    )
    legacy_measure = snapshot.scorecard["attributes"][0]
    legacy_evidence = legacy_measure["evidence"][0]

    assert legacy_measure["review_summary"]["freshness"] is None
    assert legacy_measure["review_summary"]["untracked_count"] == 1
    assert legacy_evidence["review_status"] == "untracked"
    assert legacy_evidence["latest_event_id"] is None
    assert not comparison.events_since_snapshot_available
    assert comparison.changed_events_since_snapshot is None
    assert comparison.reaffirmed_events_since_snapshot is None
    assert comparison.cleared_events_since_snapshot is None
    assert snapshot_path.read_bytes() == snapshot_bytes
    assert (
        hashlib.sha256(snapshot_path.read_bytes()).digest()
        == hashlib.sha256(snapshot_bytes).digest()
    )
    assert store.responses_path.read_bytes() == response_bytes
    assert store.workspace_path.read_bytes() == workspace_bytes


def test_snapshot_comparison_rejects_future_revisions(tmp_path: Path) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    _snapshot, path = save_workspace_snapshot(
        store,
        created_at="2026-08-01T10:00:00+00:00",
    )
    document = json.loads(path.read_text(encoding="utf-8"))
    document["responses_revision"] += 1
    document["scorecard"]["responses_revision"] += 1
    path.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(SchemaError, match="future response revision"):
        compare_workspace_snapshot(store, path)


def test_snapshot_comparison_rejects_another_workspace(tmp_path: Path) -> None:
    source_store = WorkspaceStore(tmp_path / "source")
    source_store.initialize()
    _snapshot, path = save_workspace_snapshot(
        source_store,
        created_at="2026-08-01T10:00:00+00:00",
    )

    target_store = WorkspaceStore(tmp_path / "target")
    target_store.initialize()
    target_document = target_store.workspace_path.read_text(encoding="utf-8").replace(
        '"id": "meaning-workspace"',
        '"id": "another-workspace"',
        1,
    )
    target_store.workspace_path.write_text(target_document, encoding="utf-8")
    response_document = target_store.responses_path.read_text(encoding="utf-8").replace(
        '"workspace_id": "meaning-workspace"',
        '"workspace_id": "another-workspace"',
        1,
    )
    target_store.responses_path.write_text(response_document, encoding="utf-8")

    with pytest.raises(SchemaError, match="different workspace"):
        compare_workspace_snapshot(target_store, path)

    target_snapshots = target_store.directory / "snapshots"
    target_snapshots.mkdir()
    copied = target_snapshots / path.name
    copied.write_bytes(path.read_bytes())
    with pytest.raises(SchemaError, match="different workspace"):
        list_workspace_snapshots(target_store)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    (
        ("node_path", ["Tampered path"], "node_path does not match"),
        ("created_at", "2026-08-02T10:00:00+00:00", "generated_at does not match"),
    ),
)
def test_snapshot_wrapper_must_match_nested_scorecard(
    tmp_path: Path,
    field: str,
    value: object,
    message: str,
) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    _snapshot, path = save_workspace_snapshot(
        store,
        created_at="2026-08-01T10:00:00+00:00",
    )
    document = json.loads(path.read_text(encoding="utf-8"))
    document[field] = value
    path.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(SchemaError, match=message):
        load_workspace_snapshot(path)


def test_snapshot_nested_scorecard_is_independently_validated(tmp_path: Path) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    _snapshot, path = save_workspace_snapshot(
        store,
        created_at="2026-08-01T10:00:00+00:00",
    )
    document = json.loads(path.read_text(encoding="utf-8"))
    document["scorecard"]["schema_version"] = "2.0"
    path.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(SchemaError, match=r"workspace_scorecard\.schema_version"):
        load_workspace_snapshot(path)


def test_snapshot_atomic_failure_leaves_no_partial_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()

    def fail_link(_source: object, _destination: object) -> None:
        raise OSError("simulated snapshot publish failure")

    monkeypatch.setattr(io_utils.os, "link", fail_link)
    with pytest.raises(OSError, match="simulated snapshot publish failure"):
        save_workspace_snapshot(
            store,
            created_at="2026-08-01T10:00:00+00:00",
        )

    snapshot_directory = store.directory / "snapshots"
    assert not list(snapshot_directory.glob("*.json"))
    assert not list(snapshot_directory.glob("*.tmp"))


def test_snapshot_collision_race_does_not_replace_destination(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    fixed_id = "20260801t100000000000z_human_deadbeef"
    monkeypatch.setattr(snapshots_module, "_snapshot_id", lambda _created_at, _node_id: fixed_id)
    original_link = io_utils.os.link

    def create_competing_destination(source: object, destination: object) -> None:
        Path(destination).write_text("competing immutable bytes", encoding="utf-8")
        original_link(source, destination)

    monkeypatch.setattr(io_utils.os, "link", create_competing_destination)
    with pytest.raises(FileExistsError, match="snapshot already exists"):
        save_workspace_snapshot(
            store,
            created_at="2026-08-01T10:00:00+00:00",
        )

    destination = store.directory / "snapshots" / f"{fixed_id}.json"
    assert destination.read_text(encoding="utf-8") == "competing immutable bytes"
    assert not list(destination.parent.glob("*.tmp"))
