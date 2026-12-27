from __future__ import annotations

import shutil
from pathlib import Path

from true_false_processor.workspace_backup import BackupInspection
from true_false_processor.workspace_follow_through import (
    NON_CAUSALITY_NOTICE,
    FollowThroughEvent,
    FollowThroughEventKind,
    FollowThroughOrigin,
    FollowThroughRecordType,
    FollowThroughStatus,
    LongitudinalDirection,
    LongitudinalMeasureComparison,
)
from true_false_processor.workspace_follow_through_store import (
    FOLLOW_THROUGH_FILENAME,
    FollowThroughStore,
    WorkspaceFollowThroughService,
)
from true_false_processor.workspace_lifecycle import (
    LifecycleMutationPreview,
    LifecycleOperation,
    LifecycleOperationKind,
)
from true_false_processor.workspace_longitudinal import (
    LongitudinalMeasurePoint,
    ProjectComparisonCell,
    ProjectComparisonRow,
)
from true_false_processor.workspace_models import (
    AttributeClass,
    AttributeScore,
    ContributionRole,
    ResponseEventKind,
    ReviewQuestionStatus,
    ReviewSummary,
    ScoreEvidence,
    SubjectScope,
    TemporalClass,
    WorkspaceAnswer,
)
from true_false_processor.workspace_store import (
    RESPONSES_FILENAME,
    WORKSPACE_FILENAME,
    WorkspaceStore,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _legacy_workspace(tmp_path: Path) -> tuple[WorkspaceStore, bytes, bytes]:
    directory = tmp_path / "legacy"
    directory.mkdir()
    shutil.copyfile(FIXTURES / "workspace-v020.json", directory / WORKSPACE_FILENAME)
    shutil.copyfile(FIXTURES / "responses-v030.json", directory / RESPONSES_FILENAME)
    return (
        WorkspaceStore(directory),
        (directory / WORKSPACE_FILENAME).read_bytes(),
        (directory / RESPONSES_FILENAME).read_bytes(),
    )


def test_pre_v070_workspace_load_invents_no_follow_through_file(tmp_path: Path) -> None:
    workspace_store, workspace_bytes, response_bytes = _legacy_workspace(tmp_path)
    follow_store = FollowThroughStore(workspace_store)

    workspace, responses = workspace_store.load()
    follow = follow_store.load()

    assert follow.workspace_id == workspace.id
    assert follow.workspace_revision == workspace.revision
    assert follow.records == ()
    assert follow.events == ()
    assert not (workspace_store.directory / FOLLOW_THROUGH_FILENAME).exists()
    assert workspace_store.workspace_path.read_bytes() == workspace_bytes
    assert workspace_store.responses_path.read_bytes() == response_bytes
    assert responses.values


def test_first_explicit_follow_through_action_writes_only_follow_through_file(
    tmp_path: Path,
) -> None:
    workspace_store, workspace_bytes, response_bytes = _legacy_workspace(tmp_path)
    workspace = workspace_store.load()[0]
    follow_store = FollowThroughStore(workspace_store)
    service = WorkspaceFollowThroughService(follow_store)

    saved, record, event = service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.OBSERVATION,
        node_id=workspace.human_id,
        title="Record an explicit observation after migration-free load",
        occurred_at="2026-08-12T01:00:00Z",
        record_id="follow_legacy_001",
    )

    assert saved.revision == 2
    assert record.id == "follow_legacy_001"
    assert event.record_id == record.id
    assert follow_store.path.is_file()
    assert workspace_store.workspace_path.read_bytes() == workspace_bytes
    assert workspace_store.responses_path.read_bytes() == response_bytes


def test_read_only_follow_through_load_is_repeatable_and_byte_stable(tmp_path: Path) -> None:
    workspace_store, workspace_bytes, response_bytes = _legacy_workspace(tmp_path)
    follow_store = FollowThroughStore(workspace_store)

    first = follow_store.load()
    second = follow_store.load()

    assert first == second
    assert not follow_store.path.exists()
    assert workspace_store.workspace_path.read_bytes() == workspace_bytes
    assert workspace_store.responses_path.read_bytes() == response_bytes


def test_v060_exported_dataclass_positional_signatures_remain_compatible() -> None:
    event = FollowThroughEvent(
        "event",
        "record",
        FollowThroughEventKind.UPDATED,
        "2026-08-12T01:00:00Z",
        2,
        FollowThroughOrigin.API,
        "Legacy note",
        FollowThroughStatus.PLANNED,
        FollowThroughStatus.PLANNED,
        None,
        ("title",),
    )
    assert event.changed_fields == ("title",)
    assert event.snapshot_scope_node_ids == ()

    inspection = BackupInspection(
        Path("backup.zip"), "archive-sha", 123, {"manifest_version": "1.0"}, 4, 5, 6
    )
    assert inspection.snapshot_count == 6
    assert inspection.follow_through_revision is None

    operation = LifecycleOperation(LifecycleOperationKind.UPDATE_NODE, "node", {}, {})
    preview = LifecycleMutationPreview(
        "workspace",
        7,
        operation,
        ("node",),
        ("question",),
        ("measure",),
        ("question",),
        8,
        9,
        ("node",),
        ("question",),
        ("legacy warning",),
        True,
        True,
        "legacy-fingerprint",
    )
    assert preview.warnings == ("legacy warning",)
    assert preview.fingerprint == "legacy-fingerprint"
    assert preview.follow_through_revision is None
    assert preview.affected_follow_through_record_ids == ()

    evidence = ScoreEvidence(
        "question",
        "Question text",
        "node",
        "Node title",
        WorkspaceAnswer.TRUE,
        1.0,
        0.0,
        1.0,
        ContributionRole.PRIMARY,
        "Legacy rationale",
        "Legacy answer explanation",
        SubjectScope.PERSON,
        TemporalClass.CURRENT_STATE,
        ReviewQuestionStatus.CURRENT,
        "event",
        ResponseEventKind.CHANGED,
        "2026-08-12T01:00:00Z",
        "2026-09-12T01:00:00Z",
        "session",
    )
    assert evidence.answer_explanation == "Legacy answer explanation"
    assert evidence.session_id == "session"
    assert evidence.question_description == ""
    assert evidence.review_cadence_days is None

    review_summary = ReviewSummary()
    score = AttributeScore(
        "measure",
        "Measure title",
        "Display group",
        1.0,
        0.0,
        1.0,
        100.0,
        1.0,
        1.0,
        1,
        1,
        (evidence,),
        "concept",
        AttributeClass.OPERATING_CAPACITY,
        SubjectScope.PERSON,
        "Low",
        "High",
        "Legacy interpretation",
        (),
        (evidence,),
        (),
        (),
        1,
        0,
        review_summary,
    )
    assert score.concept_id == "concept"
    assert score.review_summary is review_summary
    assert score.description == ""

    comparison = LongitudinalMeasureComparison(
        "measure",
        "Measure title",
        "person",
        "snapshot-before",
        "snapshot-after",
        25.0,
        75.0,
        50.0,
        0.5,
        1.0,
        0.5,
        0.4,
        0.9,
        0.5,
        2,
        0,
        -2,
        1,
        0,
        -1,
        2,
        3,
        1,
        "before-definition",
        "after-definition",
        True,
        LongitudinalDirection.RISING,
        "Comparable legacy evidence.",
    )
    assert comparison.previous_evidence_count == 2
    assert comparison.reason == "Comparable legacy evidence."
    assert comparison.notice == NON_CAUSALITY_NOTICE
    assert comparison.previous_untracked_count == 0
    assert comparison.changed_event_count is None

    point = LongitudinalMeasurePoint(
        "snapshot",
        "Snapshot label",
        "2026-08-12T01:00:00Z",
        "node",
        ("Human",),
        "measure",
        "Measure title",
        "person",
        75.0,
        1.0,
        0.9,
        0,
        0,
        3,
        "definition",
    )
    assert point.node_id == "node"
    assert point.evidence_count == 3
    assert point.workspace_id is None
    assert point.untracked_count == 0

    cell = ProjectComparisonCell(
        "project",
        "Project title",
        "measure",
        "Measure title",
        75.0,
        1.0,
        0.9,
        0,
        0,
        3,
    )
    assert cell.evidence_count == 3
    assert cell.untracked_count == 0
    assert cell.comparable is True
    row = ProjectComparisonRow("measure", "Measure title", "project", (cell,))
    assert row.cells == (cell,)
    assert row.comparable is True
    assert row.definition_sha256 is None
