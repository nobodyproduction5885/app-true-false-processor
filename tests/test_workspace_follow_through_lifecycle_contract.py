from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from typing import Any

import pytest

import true_false_processor.workspace_lifecycle_service as lifecycle_service_module
from true_false_processor.workspace_follow_through import FollowThroughRecordType
from true_false_processor.workspace_follow_through_store import (
    FollowThroughStore,
    WorkspaceFollowThroughService,
)
from true_false_processor.workspace_lifecycle import (
    LifecycleOperation,
    LifecycleOperationKind,
)
from true_false_processor.workspace_lifecycle_service import WorkspaceLifecycleService
from true_false_processor.workspace_service import WorkspaceService
from true_false_processor.workspace_snapshots import save_workspace_snapshot
from true_false_processor.workspace_store import RevisionConflict, WorkspaceStore


def _services(
    tmp_path: Path,
) -> tuple[WorkspaceStore, FollowThroughStore, WorkspaceFollowThroughService]:
    workspace_store = WorkspaceStore(tmp_path / "workspace")
    workspace_store.initialize()
    follow_store = FollowThroughStore(workspace_store)
    return workspace_store, follow_store, WorkspaceFollowThroughService(follow_store)


def test_lifecycle_preview_discloses_linked_follow_through_records(tmp_path: Path) -> None:
    workspace_store, follow_store, follow_service = _services(tmp_path)
    workspace = workspace_store.load()[0]
    project = next(item for item in workspace.nodes if item.kind.value == "project")
    project_question = next(
        item for item in workspace.questions if item.node_id.startswith(project.id)
    )
    follow_service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.ACTION,
        node_id=project.id,
        title="Clarify the project",
        linked_question_ids=(project_question.id,),
        linked_attribute_ids=(project_question.contributions[0].attribute_id,),
        occurred_at="2026-08-12T01:00:00Z",
        record_id="follow_001",
    )
    lifecycle = WorkspaceLifecycleService(workspace_store)
    preview = lifecycle.preview(
        LifecycleOperation(
            kind=LifecycleOperationKind.ARCHIVE_NODE,
            target_id=project.id,
            changes={},
            options={},
        )
    )
    document = preview.to_dict()

    assert document["affected_follow_through_record_ids"] == ["follow_001"]
    assert any("follow-through" in warning.casefold() for warning in document["warnings"])
    assert follow_store.load().records[0].id == "follow_001"


def test_archive_preserves_record_and_aligns_follow_through_workspace_revision(
    tmp_path: Path,
) -> None:
    workspace_store, follow_store, follow_service = _services(tmp_path)
    workspace = workspace_store.load()[0]
    project = next(item for item in workspace.nodes if item.kind.value == "project")
    follow_service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.GOAL,
        node_id=project.id,
        title="Preserve historical project intent",
        occurred_at="2026-08-12T01:00:00Z",
        record_id="follow_001",
    )
    original_follow_bytes = follow_store.path.read_bytes()
    lifecycle = WorkspaceLifecycleService(workspace_store)
    operation = LifecycleOperation(
        kind=LifecycleOperationKind.ARCHIVE_NODE,
        target_id=project.id,
        changes={},
        options={},
    )
    preview = lifecycle.preview(operation)

    result = lifecycle.apply(
        operation,
        expected_revision=workspace.revision,
        preview_fingerprint=preview.fingerprint,
    )
    preserved = follow_store.load()

    assert result.workspace.revision == workspace.revision + 1
    assert preserved.workspace_revision == result.workspace.revision
    assert preserved.records[0].id == "follow_001"
    assert preserved.events[0].record_id == "follow_001"
    assert original_follow_bytes != follow_store.path.read_bytes()
    assert len(preserved.records) == 1
    assert len(preserved.events) == 1


def test_clone_copies_definitions_but_not_follow_through_records(tmp_path: Path) -> None:
    workspace_store, follow_store, follow_service = _services(tmp_path)
    workspace = workspace_store.load()[0]
    project = next(item for item in workspace.nodes if item.kind.value == "project")
    follow_service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.ACTION,
        node_id=project.id,
        title="Do not clone this personal action",
        occurred_at="2026-08-12T01:00:00Z",
        record_id="follow_001",
    )
    lifecycle = WorkspaceLifecycleService(workspace_store)

    cloned = lifecycle.clone(
        node_id=project.id,
        parent_id=project.parent_id,
        title="Cloned Project",
        expected_revision=workspace.revision,
    )
    preserved = follow_store.load()

    assert cloned.root_node_id != project.id
    assert preserved.workspace_revision == cloned.workspace.revision
    assert [item.id for item in preserved.records] == ["follow_001"]
    assert preserved.records[0].node_id == project.id


def test_measure_archive_preview_lists_linked_record_without_deleting_it(tmp_path: Path) -> None:
    workspace_store, follow_store, follow_service = _services(tmp_path)
    workspace = workspace_store.load()[0]
    measure = workspace.attributes[0]
    follow_service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.OBSERVATION,
        node_id=workspace.human_id,
        title="Preserve one linked observation",
        linked_attribute_ids=(measure.id,),
        occurred_at="2026-08-12T01:00:00Z",
        record_id="follow_001",
    )
    lifecycle = WorkspaceLifecycleService(workspace_store)
    preview = lifecycle.preview(
        LifecycleOperation(
            kind=LifecycleOperationKind.ARCHIVE_MEASURE,
            target_id=measure.id,
            changes={},
            options={},
        )
    ).to_dict()

    assert preview["affected_follow_through_record_ids"] == ["follow_001"]
    assert follow_store.path.exists()
    assert follow_store.load().records[0].linked_attribute_ids == (measure.id,)


def test_relevant_follow_through_mutation_invalidates_lifecycle_preview(
    tmp_path: Path,
) -> None:
    workspace_store, _follow_store, follow_service = _services(tmp_path)
    workspace = workspace_store.load()[0]
    project = next(item for item in workspace.nodes if item.kind.value == "project")
    follow_service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.ACTION,
        node_id=project.id,
        title="Original linked action",
        occurred_at="2026-08-12T01:00:00Z",
        record_id="follow_001",
    )
    lifecycle = WorkspaceLifecycleService(workspace_store)
    operation = LifecycleOperation(
        kind=LifecycleOperationKind.ARCHIVE_NODE,
        target_id=project.id,
        changes={},
        options={},
    )
    preview = lifecycle.preview(operation)
    workspace_before = workspace_store.workspace_path.read_bytes()

    follow_service.update(
        "follow_001",
        expected_revision=2,
        changes={"title": "Updated linked action"},
        occurred_at="2026-08-12T01:30:00Z",
    )

    with pytest.raises(ValueError, match="preview is stale"):
        lifecycle.apply(
            operation,
            expected_revision=workspace.revision,
            preview_fingerprint=preview.fingerprint,
        )
    assert workspace_store.workspace_path.read_bytes() == workspace_before


def test_reparent_preview_includes_descendant_node_only_follow_through_history(
    tmp_path: Path,
) -> None:
    workspace_store, follow_store, follow_service = _services(tmp_path)
    workspace = workspace_store.load()[0]
    descendant = next(item for item in workspace.nodes if item.parent_id == "first_project")
    follow_service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.OBSERVATION,
        node_id=descendant.id,
        title="Descendant node-only history",
        occurred_at="2026-08-12T01:00:00Z",
        record_id="follow_descendant_001",
    )
    lifecycle = WorkspaceLifecycleService(workspace_store)
    operation = LifecycleOperation(
        kind=LifecycleOperationKind.UPDATE_NODE,
        target_id="first_project",
        changes={"parent_id": "personal_profile"},
        options={},
    )
    preview = lifecycle.preview(operation)
    workspace_before = workspace_store.workspace_path.read_bytes()

    assert descendant.id in preview.affected_node_ids
    assert preview.affected_follow_through_record_ids == ("follow_descendant_001",)
    assert preview.affected_follow_through_event_count == 1
    assert any("follow-through" in warning.casefold() for warning in preview.warnings)

    follow_service.observe(
        "follow_descendant_001",
        expected_revision=2,
        note="Invalidate the descendant-aware preview.",
        occurred_at="2026-08-12T01:30:00Z",
    )
    with pytest.raises(ValueError, match="preview is stale"):
        lifecycle.apply(
            operation,
            expected_revision=workspace.revision,
            preview_fingerprint=preview.fingerprint,
        )

    assert workspace_store.workspace_path.read_bytes() == workspace_before
    assert len(follow_store.load().events) == 2


def test_lifecycle_apply_holds_follow_through_reservation_through_workspace_commit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_store, follow_store, follow_service = _services(tmp_path)
    workspace = workspace_store.load()[0]
    project = next(item for item in workspace.nodes if item.kind.value == "project")
    follow_service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.ACTION,
        node_id=project.id,
        title="Preserve transaction ordering",
        occurred_at="2026-08-12T01:00:00Z",
        record_id="follow_001",
    )
    lifecycle = WorkspaceLifecycleService(workspace_store)
    operation = LifecycleOperation(
        kind=LifecycleOperationKind.UPDATE_NODE,
        target_id=project.id,
        changes={"description": "Committed under a follow-through reservation."},
        options={},
    )
    preview = lifecycle.preview(operation)
    entered_validation = Event()
    release_validation = Event()
    workspace_committed = Event()
    mutation_started = Event()
    original_apply = lifecycle_service_module.apply_lifecycle_operation
    original_save = workspace_store._save_workspace_reserved

    def gated_apply(*args: Any, **kwargs: Any) -> Any:
        entered_validation.set()
        assert release_validation.wait(timeout=5)
        return original_apply(*args, **kwargs)

    def tracked_save(*args: Any, **kwargs: Any) -> Any:
        saved = original_save(*args, **kwargs)
        workspace_committed.set()
        return saved

    monkeypatch.setattr(lifecycle_service_module, "apply_lifecycle_operation", gated_apply)
    monkeypatch.setattr(workspace_store, "_save_workspace_reserved", tracked_save)

    def mutate_follow_through() -> tuple[str, bool]:
        mutation_started.set()
        try:
            follow_service.update(
                "follow_001",
                expected_revision=2,
                changes={"title": "Mutation attempted during lifecycle apply"},
                occurred_at="2026-08-12T02:00:00Z",
            )
        except RevisionConflict:
            return "conflict", workspace_committed.is_set()
        return "saved", workspace_committed.is_set()

    with ThreadPoolExecutor(max_workers=2) as executor:
        apply_future = executor.submit(
            lifecycle.apply,
            operation,
            expected_revision=workspace.revision,
            preview_fingerprint=preview.fingerprint,
        )
        assert entered_validation.wait(timeout=5)
        mutation_future = executor.submit(mutate_follow_through)
        assert mutation_started.wait(timeout=5)
        time.sleep(0.1)
        assert not mutation_future.done()
        release_validation.set()
        applied = apply_future.result(timeout=5)
        outcome, saw_commit = mutation_future.result(timeout=5)

    assert applied.workspace.revision == workspace.revision + 1
    assert outcome in {"saved", "conflict"}
    assert saw_commit
    preserved = follow_store.load()
    assert [event.kind.value for event in preserved.events[:1]] == ["created"]
    assert preserved.records[0].id == "follow_001"


def test_lifecycle_apply_holds_response_reservation_through_workspace_commit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_store, _follow_store, _follow_service = _services(tmp_path)
    workspace, responses = workspace_store.load()
    project = next(item for item in workspace.nodes if item.kind.value == "project")
    lifecycle = WorkspaceLifecycleService(workspace_store)
    operation = LifecycleOperation(
        kind=LifecycleOperationKind.UPDATE_NODE,
        target_id=project.id,
        changes={"description": "Committed under a response reservation."},
        options={},
    )
    preview = lifecycle.preview(operation)
    entered_validation = Event()
    release_validation = Event()
    workspace_committed = Event()
    mutation_started = Event()
    original_apply = lifecycle_service_module.apply_lifecycle_operation
    original_save = workspace_store._save_workspace_reserved

    def gated_apply(*args: Any, **kwargs: Any) -> Any:
        entered_validation.set()
        assert release_validation.wait(timeout=5)
        return original_apply(*args, **kwargs)

    def tracked_save(*args: Any, **kwargs: Any) -> Any:
        saved = original_save(*args, **kwargs)
        workspace_committed.set()
        return saved

    monkeypatch.setattr(lifecycle_service_module, "apply_lifecycle_operation", gated_apply)
    monkeypatch.setattr(workspace_store, "_save_workspace_reserved", tracked_save)

    def mutate_responses() -> tuple[str, bool]:
        mutation_started.set()
        try:
            workspace_store.save_responses(
                responses,
                expected_revision=responses.revision,
            )
        except RevisionConflict:
            return "conflict", workspace_committed.is_set()
        return "saved", workspace_committed.is_set()

    with ThreadPoolExecutor(max_workers=2) as executor:
        apply_future = executor.submit(
            lifecycle.apply,
            operation,
            expected_revision=workspace.revision,
            preview_fingerprint=preview.fingerprint,
        )
        assert entered_validation.wait(timeout=5)
        mutation_future = executor.submit(mutate_responses)
        assert mutation_started.wait(timeout=5)
        time.sleep(0.1)
        assert not mutation_future.done()
        release_validation.set()
        applied = apply_future.result(timeout=5)
        outcome, saw_commit = mutation_future.result(timeout=5)

    assert applied.workspace.revision == workspace.revision + 1
    assert outcome in {"saved", "conflict"}
    assert saw_commit
    reloaded_workspace, reloaded_responses = workspace_store.load()
    assert reloaded_workspace.revision == workspace.revision + 1
    assert reloaded_responses.workspace_revision == reloaded_workspace.revision


def test_answer_commit_reservation_prevents_interleaved_question_archive(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_store, _follow_store, _follow_service = _services(tmp_path)
    workspace, responses = workspace_store.load()
    lifecycle = WorkspaceLifecycleService(workspace_store)
    response_service = WorkspaceService(workspace_store)
    operation = LifecycleOperation(
        kind=LifecycleOperationKind.ARCHIVE_QUESTION,
        target_id="personal_explore",
        changes={},
        options={},
    )
    preview = lifecycle.preview(operation)
    workspace_before = workspace_store.workspace_path.read_bytes()
    entered_response_save = Event()
    release_response_save = Event()
    lifecycle_started = Event()
    original_save = workspace_store._save_responses_reserved

    def gated_response_save(*args: Any, **kwargs: Any) -> Any:
        entered_response_save.set()
        assert release_response_save.wait(timeout=5)
        return original_save(*args, **kwargs)

    monkeypatch.setattr(workspace_store, "_save_responses_reserved", gated_response_save)

    def apply_archive() -> Any:
        lifecycle_started.set()
        return lifecycle.apply(
            operation,
            expected_revision=workspace.revision,
            preview_fingerprint=preview.fingerprint,
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        answer_future = executor.submit(
            response_service.set_response,
            question_id="personal_explore",
            value="true",
            expected_revision=responses.revision,
            reviewed_at="2026-08-12T01:00:00Z",
        )
        assert entered_response_save.wait(timeout=5)
        archive_future = executor.submit(apply_archive)
        assert lifecycle_started.wait(timeout=5)
        time.sleep(0.1)
        assert not archive_future.done()
        release_response_save.set()
        answered = answer_future.result(timeout=5)
        with pytest.raises(ValueError, match="preview is stale"):
            archive_future.result(timeout=5)

    assert answered.values["personal_explore"].value == "true"
    assert workspace_store.workspace_path.read_bytes() == workspace_before
    reloaded_workspace, _responses = workspace_store.load()
    question = next(item for item in reloaded_workspace.questions if item.id == "personal_explore")
    assert question.active


def test_review_start_reservation_prevents_interleaved_question_definition_update(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_store, _follow_store, _follow_service = _services(tmp_path)
    workspace, responses = workspace_store.load()
    lifecycle = WorkspaceLifecycleService(workspace_store)
    response_service = WorkspaceService(workspace_store)
    question = next(item for item in workspace.questions if item.id == "personal_explore")
    operation = LifecycleOperation(
        kind=LifecycleOperationKind.UPDATE_QUESTION,
        target_id=question.id,
        changes={"review_cadence_days": (question.review_cadence_days or 1) + 1},
        options={},
    )
    preview = lifecycle.preview(operation)
    workspace_before = workspace_store.workspace_path.read_bytes()
    entered_response_save = Event()
    release_response_save = Event()
    lifecycle_started = Event()
    original_save = workspace_store._save_responses_reserved

    def gated_response_save(*args: Any, **kwargs: Any) -> Any:
        entered_response_save.set()
        assert release_response_save.wait(timeout=5)
        return original_save(*args, **kwargs)

    monkeypatch.setattr(workspace_store, "_save_responses_reserved", gated_response_save)

    def apply_update() -> Any:
        lifecycle_started.set()
        return lifecycle.apply(
            operation,
            expected_revision=workspace.revision,
            preview_fingerprint=preview.fingerprint,
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        review_future = executor.submit(
            response_service.start_review,
            node_id=workspace.human_id,
            mode="all",
            expected_revision=responses.revision,
            as_of="2026-08-12T01:00:00Z",
        )
        assert entered_response_save.wait(timeout=5)
        update_future = executor.submit(apply_update)
        assert lifecycle_started.wait(timeout=5)
        time.sleep(0.1)
        assert not update_future.done()
        release_response_save.set()
        session = review_future.result(timeout=5)
        with pytest.raises(ValueError, match="preview is stale"):
            update_future.result(timeout=5)

    assert question.id in session.question_ids
    assert workspace_store.workspace_path.read_bytes() == workspace_before
    reloaded_workspace, _responses = workspace_store.load()
    preserved = next(item for item in reloaded_workspace.questions if item.id == question.id)
    assert preserved.review_cadence_days == question.review_cadence_days


def test_question_archive_commits_before_blocked_answer_revalidates_without_writing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_store, _follow_store, _follow_service = _services(tmp_path)
    workspace, responses = workspace_store.load()
    lifecycle = WorkspaceLifecycleService(workspace_store)
    response_service = WorkspaceService(workspace_store)
    operation = LifecycleOperation(
        kind=LifecycleOperationKind.ARCHIVE_QUESTION,
        target_id="personal_explore",
        changes={},
        options={},
    )
    preview = lifecycle.preview(operation)
    entered_lifecycle_validation = Event()
    release_lifecycle_validation = Event()
    answer_started = Event()
    answer_context_loaded = Event()
    release_answer_validation = Event()
    workspace_committed = Event()
    original_apply = lifecycle_service_module.apply_lifecycle_operation
    original_answer = response_service._set_response_reserved
    original_workspace_save = workspace_store._save_workspace_reserved

    def gated_apply(*args: Any, **kwargs: Any) -> Any:
        entered_lifecycle_validation.set()
        assert release_lifecycle_validation.wait(timeout=5)
        return original_apply(*args, **kwargs)

    def gated_answer(*args: Any, **kwargs: Any) -> Any:
        answer_context_loaded.set()
        assert release_answer_validation.wait(timeout=5)
        return original_answer(*args, **kwargs)

    def tracked_workspace_save(*args: Any, **kwargs: Any) -> Any:
        saved = original_workspace_save(*args, **kwargs)
        workspace_committed.set()
        return saved

    monkeypatch.setattr(lifecycle_service_module, "apply_lifecycle_operation", gated_apply)
    monkeypatch.setattr(response_service, "_set_response_reserved", gated_answer)
    monkeypatch.setattr(workspace_store, "_save_workspace_reserved", tracked_workspace_save)

    def answer() -> Any:
        answer_started.set()
        return response_service.set_response(
            question_id="personal_explore",
            value="true",
            expected_revision=responses.revision,
            reviewed_at="2026-08-12T01:00:00Z",
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        lifecycle_future = executor.submit(
            lifecycle.apply,
            operation,
            expected_revision=workspace.revision,
            preview_fingerprint=preview.fingerprint,
        )
        assert entered_lifecycle_validation.wait(timeout=5)
        answer_future = executor.submit(answer)
        assert answer_started.wait(timeout=5)
        time.sleep(0.1)
        assert not answer_future.done()
        release_lifecycle_validation.set()
        assert workspace_committed.wait(timeout=5)
        assert answer_context_loaded.wait(timeout=5)
        release_answer_validation.set()
        with pytest.raises(ValueError, match="inactive workspace question"):
            answer_future.result(timeout=5)
        applied = lifecycle_future.result(timeout=5)

    final_workspace, final_responses = workspace_store.load()
    question = next(item for item in final_workspace.questions if item.id == "personal_explore")
    assert applied.workspace.revision == workspace.revision + 1
    assert not question.active
    assert final_responses.revision == responses.revision + 1
    assert final_responses.events == responses.events
    assert final_responses.values == responses.values


def test_question_cadence_update_commits_before_blocked_due_review_builds_queue(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_store, _follow_store, _follow_service = _services(tmp_path)
    response_service = WorkspaceService(workspace_store)
    workspace, responses = workspace_store.load()
    answered = response_service.set_response(
        question_id="personal_explore",
        value="true",
        expected_revision=responses.revision,
        reviewed_at="2026-08-01T00:00:00Z",
    )
    workspace, _responses = workspace_store.load()
    lifecycle = WorkspaceLifecycleService(workspace_store)
    operation = LifecycleOperation(
        kind=LifecycleOperationKind.UPDATE_QUESTION,
        target_id="personal_explore",
        changes={"review_cadence_days": 1},
        options={},
    )
    preview = lifecycle.preview(operation)
    entered_lifecycle_validation = Event()
    release_lifecycle_validation = Event()
    review_started = Event()
    review_context_loaded = Event()
    release_review_build = Event()
    workspace_committed = Event()
    original_apply = lifecycle_service_module.apply_lifecycle_operation
    original_review = response_service._start_review_reserved
    original_workspace_save = workspace_store._save_workspace_reserved

    def gated_apply(*args: Any, **kwargs: Any) -> Any:
        entered_lifecycle_validation.set()
        assert release_lifecycle_validation.wait(timeout=5)
        return original_apply(*args, **kwargs)

    def gated_review(*args: Any, **kwargs: Any) -> Any:
        review_context_loaded.set()
        assert release_review_build.wait(timeout=5)
        return original_review(*args, **kwargs)

    def tracked_workspace_save(*args: Any, **kwargs: Any) -> Any:
        saved = original_workspace_save(*args, **kwargs)
        workspace_committed.set()
        return saved

    monkeypatch.setattr(lifecycle_service_module, "apply_lifecycle_operation", gated_apply)
    monkeypatch.setattr(response_service, "_start_review_reserved", gated_review)
    monkeypatch.setattr(workspace_store, "_save_workspace_reserved", tracked_workspace_save)

    def start_due_review() -> Any:
        review_started.set()
        return response_service.start_review(
            node_id=workspace.human_id,
            mode="due",
            expected_revision=answered.revision,
            as_of="2026-08-03T00:00:00Z",
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        lifecycle_future = executor.submit(
            lifecycle.apply,
            operation,
            expected_revision=workspace.revision,
            preview_fingerprint=preview.fingerprint,
        )
        assert entered_lifecycle_validation.wait(timeout=5)
        review_future = executor.submit(start_due_review)
        assert review_started.wait(timeout=5)
        time.sleep(0.1)
        assert not review_future.done()
        release_lifecycle_validation.set()
        assert workspace_committed.wait(timeout=5)
        assert review_context_loaded.wait(timeout=5)
        release_review_build.set()
        try:
            session = review_future.result(timeout=5)
        except RevisionConflict:
            session = None
        applied = lifecycle_future.result(timeout=5)

    final_workspace, final_responses = workspace_store.load()
    question = next(item for item in final_workspace.questions if item.id == "personal_explore")
    assert applied.workspace.revision == workspace.revision + 1
    assert question.review_cadence_days == 1
    if session is None:
        assert final_responses.review_sessions == ()
        assert final_responses.revision == answered.revision + 1
    else:
        assert "personal_explore" in session.question_ids
        assert final_responses.review_sessions[-1].id == session.id


def test_ancestor_snapshot_link_survives_legal_reparent_and_backup(tmp_path: Path) -> None:
    workspace_store, follow_store, follow_service = _services(tmp_path)
    workspace = workspace_store.load()[0]
    snapshot, _ = save_workspace_snapshot(
        workspace_store,
        node_id="projects",
        label="Project-domain baseline",
        created_at="2026-08-12T01:00:00Z",
    )
    follow_service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.ACTION,
        node_id="first_project",
        title="Keep the historical scope valid",
        occurred_at="2026-08-12T02:00:00Z",
        record_id="follow_001",
    )
    follow_service.link_snapshot(
        "follow_001",
        snapshot.snapshot_id,
        slot="baseline",
        expected_revision=2,
        occurred_at="2026-08-12T03:00:00Z",
    )
    lifecycle = WorkspaceLifecycleService(workspace_store)
    operation = LifecycleOperation(
        kind=LifecycleOperationKind.UPDATE_NODE,
        target_id="first_project",
        changes={"parent_id": "personal_profile"},
        options={},
    )
    preview = lifecycle.preview(operation)
    applied = lifecycle.apply(
        operation,
        expected_revision=workspace.revision,
        preview_fingerprint=preview.fingerprint,
    )
    loaded = follow_store.load()
    backup = tmp_path / "reparented.zip"
    inspection = lifecycle.backup(
        backup,
        created_at="2026-08-12T04:00:00Z",
    )

    moved = next(item for item in applied.workspace.nodes if item.id == "first_project")
    assert moved.parent_id == "personal_profile"
    assert loaded.records[0].baseline_snapshot_id == snapshot.snapshot_id
    assert loaded.events[-1].snapshot_scope_node_ids == (
        "first_project",
        "projects",
        "human",
    )
    assert inspection.follow_through_revision == loaded.revision
    assert backup.is_file()


def test_local_search_includes_human_authored_follow_through_fields(tmp_path: Path) -> None:
    workspace_store, _follow_store, follow_service = _services(tmp_path)
    workspace = workspace_store.load()[0]
    follow_service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.EXPERIMENT,
        node_id=workspace.human_id,
        title="Try a deliberate reflection window",
        description="Look for calmer review decisions.",
        rationale="This phrase should remain locally searchable.",
        tags=("reflection",),
        occurred_at="2026-08-12T01:00:00Z",
        record_id="follow_search_001",
    )

    results = WorkspaceLifecycleService(workspace_store).search(query="locally searchable")

    assert [item.entity_id for item in results] == ["follow_search_001"]
    assert results[0].entity_type == "follow-through"
