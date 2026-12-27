from __future__ import annotations

import json
import multiprocessing
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier, Event
from typing import Any

import pytest

import true_false_processor.workspace_follow_through_store as follow_store_module
from true_false_processor.schema import SchemaError
from true_false_processor.workspace_follow_through import (
    FollowThroughEvent,
    FollowThroughEventKind,
    FollowThroughOrigin,
    FollowThroughRecordType,
    FollowThroughStatus,
)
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
from true_false_processor.workspace_snapshots import save_workspace_snapshot
from true_false_processor.workspace_store import RevisionConflict, WorkspaceStore


def _stores(tmp_path: Path) -> tuple[WorkspaceStore, FollowThroughStore]:
    workspace_store = WorkspaceStore(tmp_path / "workspace")
    workspace_store.initialize()
    return workspace_store, FollowThroughStore(workspace_store)


def _concurrent_process_save(
    directory: str,
    barrier: Any,
    outcomes: Any,
    index: int,
) -> None:
    store = FollowThroughStore(WorkspaceStore(Path(directory)))
    original_validate = FollowThroughStore._validate_append_only_change

    def delayed_validate(current: Any, candidate: Any) -> None:
        original_validate(current, candidate)
        time.sleep(0.2)

    FollowThroughStore._validate_append_only_change = staticmethod(delayed_validate)
    document = store.load()
    current = document.records[0]
    moment = "2026-08-12T02:00:00Z"
    replacement = replace(
        current,
        description=f"Process update {index}",
        updated_at=moment,
    )
    event = FollowThroughEvent(
        id=f"follow_evt_process_{index}",
        record_id=current.id,
        kind=FollowThroughEventKind.UPDATED,
        occurred_at=moment,
        follow_through_revision=3,
        origin=FollowThroughOrigin.API,
        note="Concurrent process update.",
        previous_status=current.status,
        current_status=current.status,
        changed_fields=("description",),
    )
    candidate = replace(document, records=(replacement,), events=(*document.events, event))
    barrier.wait()
    try:
        store.save(candidate, expected_revision=2, updated_at=moment)
    except RevisionConflict:
        outcomes.put("conflict")
    else:
        outcomes.put("saved")


def test_missing_file_loads_empty_without_writing(tmp_path: Path) -> None:
    workspace_store, store = _stores(tmp_path)
    store.path.unlink()
    lock_path = workspace_store.directory / f".{FOLLOW_THROUGH_FILENAME}.lock"
    lock_path.unlink(missing_ok=True)
    for name in (".workspace.json.lock", ".responses.json.lock"):
        (workspace_store.directory / name).unlink(missing_ok=True)
    before_entries = {path.name for path in workspace_store.directory.iterdir()}

    loaded = store.load()

    assert loaded.workspace_id == workspace_store.load()[0].id
    assert loaded.revision == 1
    assert loaded.records == ()
    assert loaded.events == ()
    assert not (workspace_store.directory / FOLLOW_THROUGH_FILENAME).exists()
    assert not lock_path.exists()
    assert {path.name for path in workspace_store.directory.iterdir()} == before_entries


def test_load_uses_one_workspace_snapshot_context_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_store, store = _stores(tmp_path)
    load_count = 0
    original_load = workspace_store.load

    def counted_load() -> Any:
        nonlocal load_count
        load_count += 1
        return original_load()

    monkeypatch.setattr(workspace_store, "load", counted_load)

    store.load()

    assert load_count == 1


def test_mutation_rejects_symlink_lockfile_without_touching_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_store, store = _stores(tmp_path)
    lock_path = workspace_store.directory / f".{FOLLOW_THROUGH_FILENAME}.lock"
    lock_path.unlink(missing_ok=True)
    target = tmp_path / "outside-lock-target"
    target.write_bytes(b"preserve")
    try:
        lock_path.symlink_to(target)
    except OSError:
        # Unprivileged Windows environments may prohibit creating symlinks. Keep
        # the security assertion deterministic by simulating the same filesystem
        # classification at the boundary instead of skipping the contract.
        original_is_symlink = Path.is_symlink

        def simulated_is_symlink(path: Path) -> bool:
            return path == lock_path or original_is_symlink(path)

        monkeypatch.setattr(Path, "is_symlink", simulated_is_symlink)
    before = target.read_bytes()
    service = WorkspaceFollowThroughService(store)

    with pytest.raises(OSError, match="may not be a symlink"):
        service.create(
            expected_revision=1,
            record_type=FollowThroughRecordType.ACTION,
            node_id=workspace_store.load()[0].human_id,
            title="Reject unsafe lock target",
            occurred_at="2026-08-12T01:00:00Z",
            record_id="follow_001",
        )

    assert target.read_bytes() == before


def test_explicit_initialization_is_collision_safe(tmp_path: Path) -> None:
    _workspace_store, store = _stores(tmp_path)
    store.path.unlink()

    path = store.initialize(updated_at="2026-08-12T00:00:00Z")
    original = path.read_bytes()

    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        store.initialize(updated_at="2026-08-12T00:01:00Z")

    assert path.read_bytes() == original


def test_create_is_definition_linked_and_does_not_change_answers(tmp_path: Path) -> None:
    workspace_store, store = _stores(tmp_path)
    workspace, responses = workspace_store.load()
    service = WorkspaceFollowThroughService(store)
    node = next(item for item in workspace.nodes if item.id != workspace.human_id)
    measure = workspace.attributes[0]
    question = workspace.questions[0]
    response_bytes = workspace_store.responses_path.read_bytes()

    saved, record, event = service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.ACTION,
        node_id=node.id,
        title="Clarify the next decision",
        linked_attribute_ids=(measure.id,),
        linked_question_ids=(question.id,),
        rationale="The evidence indicates a current clarity constraint.",
        occurred_at="2026-08-12T01:00:00Z",
        origin=FollowThroughOrigin.CLI,
        record_id="follow_001",
    )

    assert saved.revision == 2
    assert record.status is FollowThroughStatus.PLANNED
    assert event.kind is FollowThroughEventKind.CREATED
    assert event.follow_through_revision == 2
    assert store.path.exists()
    assert workspace_store.responses_path.read_bytes() == response_bytes
    assert workspace_store.load()[1] == responses


def test_stale_mutation_changes_neither_records_nor_events(tmp_path: Path) -> None:
    workspace_store, store = _stores(tmp_path)
    workspace = workspace_store.load()[0]
    service = WorkspaceFollowThroughService(store)
    node = next(item for item in workspace.nodes if item.id != workspace.human_id)
    service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.GOAL,
        node_id=node.id,
        title="Create a clear baseline",
        occurred_at="2026-08-12T01:00:00Z",
        record_id="follow_001",
    )
    before = store.path.read_bytes()

    with pytest.raises(RevisionConflict, match="follow-through revision conflict"):
        service.activate(
            "follow_001",
            expected_revision=1,
            occurred_at="2026-08-12T02:00:00Z",
        )

    assert store.path.read_bytes() == before
    assert len(store.load().events) == 1


def test_two_store_instances_cannot_both_win_same_revision_cas(tmp_path: Path) -> None:
    workspace_store, first_store = _stores(tmp_path)
    workspace = workspace_store.load()[0]
    WorkspaceFollowThroughService(first_store).create(
        expected_revision=1,
        record_type=FollowThroughRecordType.ACTION,
        node_id=workspace.human_id,
        title="Preserve concurrent history",
        occurred_at="2026-08-12T01:00:00Z",
        record_id="follow_001",
    )
    second_store = FollowThroughStore(WorkspaceStore(workspace_store.directory))
    services = (
        WorkspaceFollowThroughService(first_store),
        WorkspaceFollowThroughService(second_store),
    )
    barrier = Barrier(2)

    def update(index: int) -> str:
        barrier.wait()
        try:
            services[index].update(
                "follow_001",
                expected_revision=2,
                changes={"description": f"Concurrent update {index}"},
                occurred_at="2026-08-12T02:00:00Z",
            )
        except RevisionConflict:
            return "conflict"
        return "saved"

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = tuple(executor.map(update, range(2)))

    assert sorted(outcomes) == ["conflict", "saved"]
    loaded = first_store.load()
    assert loaded.revision == 3
    assert len(loaded.events) == 2
    assert [event.kind for event in loaded.events] == [
        FollowThroughEventKind.CREATED,
        FollowThroughEventKind.UPDATED,
    ]
    assert loaded.records[0].description in {
        "Concurrent update 0",
        "Concurrent update 1",
    }


def test_two_processes_cannot_both_win_same_revision_cas(tmp_path: Path) -> None:
    workspace_store, store = _stores(tmp_path)
    workspace = workspace_store.load()[0]
    WorkspaceFollowThroughService(store).create(
        expected_revision=1,
        record_type=FollowThroughRecordType.ACTION,
        node_id=workspace.human_id,
        title="Preserve cross-process history",
        occurred_at="2026-08-12T01:00:00Z",
        record_id="follow_001",
    )
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(2)
    outcomes = context.Queue()
    processes = tuple(
        context.Process(
            target=_concurrent_process_save,
            args=(str(workspace_store.directory), barrier, outcomes, index),
        )
        for index in range(2)
    )

    for process in processes:
        process.start()
    for process in processes:
        process.join(timeout=20)
        assert process.exitcode == 0

    assert sorted(outcomes.get(timeout=5) for _process in processes) == ["conflict", "saved"]
    loaded = store.load()
    assert loaded.revision == 3
    assert len(loaded.events) == 2
    assert loaded.records[0].description in {"Process update 0", "Process update 1"}


def test_follow_save_reserves_workspace_context_through_publication(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_store, follow_store = _stores(tmp_path)
    workspace = workspace_store.load()[0]
    service = WorkspaceFollowThroughService(follow_store)
    service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.ACTION,
        node_id=workspace.human_id,
        title="Reserve definition context",
        linked_question_ids=("personal_explore",),
        occurred_at="2026-08-12T01:00:00Z",
        record_id="follow_001",
    )
    competing_store = WorkspaceStore(workspace_store.directory)
    candidate = replace(workspace, description="Concurrent raw definition write")
    entered_follow_validation = Event()
    release_follow_validation = Event()
    follow_published = Event()
    raw_save_started = Event()
    original_validate = FollowThroughStore._validate_append_only_change
    original_write = follow_store_module.atomic_write_text

    def gated_validate(current: Any, candidate_document: Any) -> None:
        entered_follow_validation.set()
        assert release_follow_validation.wait(timeout=5)
        original_validate(current, candidate_document)

    def tracked_write(path: Path, text: str) -> None:
        original_write(path, text)
        if path == follow_store.path:
            follow_published.set()

    monkeypatch.setattr(
        FollowThroughStore,
        "_validate_append_only_change",
        staticmethod(gated_validate),
    )
    monkeypatch.setattr(follow_store_module, "atomic_write_text", tracked_write)

    def raw_workspace_save() -> tuple[Any, bool]:
        raw_save_started.set()
        saved = competing_store.save_workspace(
            candidate,
            expected_revision=workspace.revision,
        )
        return saved, follow_published.is_set()

    with ThreadPoolExecutor(max_workers=2) as executor:
        follow_future = executor.submit(
            service.update,
            "follow_001",
            expected_revision=2,
            changes={"title": "Reserved definition context"},
            occurred_at="2026-08-12T02:00:00Z",
        )
        assert entered_follow_validation.wait(timeout=5)
        workspace_future = executor.submit(raw_workspace_save)
        assert raw_save_started.wait(timeout=5)
        time.sleep(0.1)
        assert not workspace_future.done()
        release_follow_validation.set()
        saved_follow, _record, _event = follow_future.result(timeout=5)
        saved_workspace, saw_follow_publication = workspace_future.result(timeout=5)

    assert saved_follow.revision == 3
    assert saved_workspace.revision == workspace.revision + 1
    assert saw_follow_publication
    loaded = follow_store.load()
    assert loaded.revision == 3
    assert [event.kind for event in loaded.events] == [
        FollowThroughEventKind.CREATED,
        FollowThroughEventKind.UPDATED,
    ]


def test_update_rejects_malformed_or_reserved_fields_without_mutation(
    tmp_path: Path,
) -> None:
    workspace_store, store = _stores(tmp_path)
    workspace = workspace_store.load()[0]
    service = WorkspaceFollowThroughService(store)
    service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.ACTION,
        node_id=workspace.human_id,
        title="Validate public updates",
        occurred_at="2026-08-12T01:00:00Z",
        record_id="follow_001",
    )
    before = store.path.read_bytes()
    invalid_changes = (
        {"title": 42},
        {"description": None},
        {"tags": "not-an-array"},
        {"tags": ["valid", 3]},
        {"linked_attribute_ids": "not-an-array"},
        {"linked_question_ids": [1]},
        {"linked_insight_id": 1},
        {"linked_review_session_id": []},
        {"target_date": 20260812},
        {"baseline_snapshot_id": "snapshot_001"},
        {"follow_up_snapshot_id": "snapshot_002"},
        {"resolution_note": "Bypass lifecycle"},
        {"status": "completed"},
        {"unknown": "value"},
    )

    for changes in invalid_changes:
        with pytest.raises(ValueError):
            service.update(
                "follow_001",
                expected_revision=2,
                changes=changes,
                occurred_at="2026-08-12T02:00:00Z",
            )
        assert store.path.read_bytes() == before


def test_lifecycle_is_append_only_and_status_consistent(tmp_path: Path) -> None:
    workspace_store, store = _stores(tmp_path)
    workspace = workspace_store.load()[0]
    service = WorkspaceFollowThroughService(store)
    node = next(item for item in workspace.nodes if item.id != workspace.human_id)
    service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.EXPERIMENT,
        node_id=node.id,
        title="Try one bounded review routine",
        occurred_at="2026-08-12T01:00:00Z",
        record_id="follow_001",
    )
    service.activate(
        "follow_001",
        expected_revision=2,
        note="Begin the bounded trial.",
        occurred_at="2026-08-12T02:00:00Z",
    )
    service.observe(
        "follow_001",
        expected_revision=3,
        note="The routine was practical on the first attempt.",
        occurred_at="2026-08-12T03:00:00Z",
    )
    saved, record, event = service.complete(
        "follow_001",
        expected_revision=4,
        note="The trial ended; retain the observation without a causal claim.",
        occurred_at="2026-08-12T04:00:00Z",
    )

    assert saved.revision == 5
    assert record.status is FollowThroughStatus.COMPLETED
    assert event.kind is FollowThroughEventKind.COMPLETED
    assert [item.kind for item in saved.events] == [
        FollowThroughEventKind.CREATED,
        FollowThroughEventKind.ACTIVATED,
        FollowThroughEventKind.OBSERVATION_ADDED,
        FollowThroughEventKind.COMPLETED,
    ]
    assert [item.follow_through_revision for item in saved.events] == [2, 3, 4, 5]


def test_closed_record_cannot_be_edited_or_reactivated(tmp_path: Path) -> None:
    workspace_store, store = _stores(tmp_path)
    workspace = workspace_store.load()[0]
    service = WorkspaceFollowThroughService(store)
    node = next(item for item in workspace.nodes if item.id != workspace.human_id)
    service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.ACTION,
        node_id=node.id,
        title="One explicit action",
        occurred_at="2026-08-12T01:00:00Z",
        record_id="follow_001",
    )
    service.abandon(
        "follow_001",
        expected_revision=2,
        note="The user deliberately abandoned this action.",
        occurred_at="2026-08-12T02:00:00Z",
    )
    before = store.path.read_bytes()

    with pytest.raises(ValueError, match="closed follow-through records cannot be edited"):
        service.update(
            "follow_001",
            expected_revision=3,
            changes={"title": "Changed after closure"},
            occurred_at="2026-08-12T03:00:00Z",
        )

    with pytest.raises(ValueError, match="cannot move follow-through record"):
        service.activate(
            "follow_001",
            expected_revision=3,
            occurred_at="2026-08-12T03:00:00Z",
        )

    assert store.path.read_bytes() == before


def test_snapshot_link_is_id_based_and_preserves_snapshot_bytes(tmp_path: Path) -> None:
    workspace_store, store = _stores(tmp_path)
    workspace = workspace_store.load()[0]
    service = WorkspaceFollowThroughService(store)
    node = next(item for item in workspace.nodes if item.id != workspace.human_id)
    snapshot, snapshot_path = save_workspace_snapshot(
        workspace_store,
        node_id=workspace.human_id,
        label="Baseline",
        created_at="2026-08-12T01:00:00Z",
    )
    snapshot_bytes = snapshot_path.read_bytes()
    service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.ACTION,
        node_id=node.id,
        title="Link one immutable baseline",
        occurred_at="2026-08-12T02:00:00Z",
        record_id="follow_001",
    )

    saved, record, event = service.link_snapshot(
        "follow_001",
        snapshot.snapshot_id,
        slot="baseline",
        expected_revision=2,
        occurred_at="2026-08-12T03:00:00Z",
    )

    assert saved.revision == 3
    assert record.baseline_snapshot_id == snapshot.snapshot_id
    assert event.kind is FollowThroughEventKind.SNAPSHOT_LINKED
    assert snapshot_path.read_bytes() == snapshot_bytes


def test_snapshot_link_event_cannot_precede_snapshot_creation(tmp_path: Path) -> None:
    workspace_store, store = _stores(tmp_path)
    workspace = workspace_store.load()[0]
    snapshot, _ = save_workspace_snapshot(
        workspace_store,
        node_id=workspace.human_id,
        label="Future snapshot",
        created_at="2026-08-12T02:00:00Z",
    )
    service = WorkspaceFollowThroughService(store)
    service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.ACTION,
        node_id=workspace.human_id,
        title="Link only after capture",
        occurred_at="2026-08-12T01:00:00Z",
        record_id="follow_001",
    )
    before = store.path.read_bytes()

    with pytest.raises(ValueError, match="cannot precede snapshot creation"):
        service.link_snapshot(
            "follow_001",
            snapshot.snapshot_id,
            slot="baseline",
            expected_revision=2,
            occurred_at="2026-08-12T01:30:00Z",
        )

    assert store.path.read_bytes() == before


def test_unknown_snapshot_link_is_rejected_without_mutation(tmp_path: Path) -> None:
    workspace_store, store = _stores(tmp_path)
    workspace = workspace_store.load()[0]
    service = WorkspaceFollowThroughService(store)
    node = next(item for item in workspace.nodes if item.id != workspace.human_id)
    service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.ACTION,
        node_id=node.id,
        title="Attempt invalid link",
        occurred_at="2026-08-12T01:00:00Z",
        record_id="follow_001",
    )
    before = store.path.read_bytes()

    with pytest.raises(SchemaError, match=r"unknown snapshot|unknown baseline snapshot"):
        service.link_snapshot(
            "follow_001",
            "missing_snapshot",
            slot="baseline",
            expected_revision=2,
            occurred_at="2026-08-12T02:00:00Z",
        )

    assert store.path.read_bytes() == before


def test_follow_through_alignment_is_explicit_after_workspace_change(tmp_path: Path) -> None:
    workspace_store, store = _stores(tmp_path)
    original = workspace_store.load()[0]
    changed = workspace_store.save_workspace(
        replace(original, description="A changed workspace description."),
        expected_revision=original.revision,
    )

    loaded = store.load()
    assert loaded.workspace_revision < changed.revision

    aligned = store.align_workspace_revision()

    assert aligned.workspace_revision == changed.revision
    assert aligned.revision == 2


def test_mutation_atomically_aligns_a_stale_workspace_revision(tmp_path: Path) -> None:
    workspace_store, store = _stores(tmp_path)
    service = WorkspaceFollowThroughService(store)
    original = workspace_store.load()[0]
    changed = workspace_store.save_workspace(
        replace(original, description="Changed before creating follow-through."),
        expected_revision=original.revision,
    )

    created, record, created_event = service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.ACTION,
        node_id=changed.human_id,
        title="Create after a workspace change",
        occurred_at="2026-08-12T01:00:00Z",
        record_id="follow_001",
    )

    assert created.workspace_revision == changed.revision
    assert created.revision == 2
    assert created.records == (record,)
    assert created.events == (created_event,)

    changed_again = workspace_store.save_workspace(
        replace(changed, description="Changed again before updating follow-through."),
        expected_revision=changed.revision,
    )
    prefix = created.events
    updated, replacement, updated_event = service.update(
        record.id,
        expected_revision=created.revision,
        changes={"title": "Update after another workspace change"},
        occurred_at="2026-08-12T02:00:00Z",
    )

    assert updated.workspace_revision == changed_again.revision
    assert updated.revision == 3
    assert updated.events[:-1] == prefix
    assert updated.events[-1] == updated_event
    assert updated.records == (replacement,)


def test_save_rejects_history_rewrite_and_record_identity_change(tmp_path: Path) -> None:
    workspace_store, store = _stores(tmp_path)
    workspace = workspace_store.load()[0]
    service = WorkspaceFollowThroughService(store)
    service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.ACTION,
        node_id=workspace.human_id,
        title="Preserve append-only history",
        occurred_at="2026-08-12T01:00:00Z",
        record_id="follow_001",
    )
    current = store.load()
    before = store.path.read_bytes()

    with pytest.raises(SchemaError, match=r"append-only|cannot be removed"):
        store.save(
            replace(current, events=()),
            expected_revision=current.revision,
            updated_at="2026-08-12T02:00:00Z",
        )
    assert store.path.read_bytes() == before

    rewritten = replace(
        current.records[0],
        node_id=next(item.id for item in workspace.nodes if item.id != workspace.human_id),
    )
    with pytest.raises(SchemaError):
        store.save(
            replace(current, records=(rewritten,)),
            expected_revision=current.revision,
            updated_at="2026-08-12T02:00:00Z",
        )
    assert store.path.read_bytes() == before


def test_snapshot_links_are_one_time_and_chronological(tmp_path: Path) -> None:
    workspace_store, store = _stores(tmp_path)
    workspace = workspace_store.load()[0]
    service = WorkspaceFollowThroughService(store)
    baseline, _ = save_workspace_snapshot(
        workspace_store,
        node_id=workspace.human_id,
        label="Baseline",
        created_at="2026-08-12T02:00:00Z",
    )
    earlier, _ = save_workspace_snapshot(
        workspace_store,
        node_id=workspace.human_id,
        label="Earlier",
        created_at="2026-08-12T01:00:00Z",
    )
    service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.ACTION,
        node_id=workspace.human_id,
        title="Compare immutable snapshots",
        occurred_at="2026-08-12T02:30:00Z",
        record_id="follow_001",
    )
    service.link_snapshot(
        "follow_001",
        baseline.snapshot_id,
        slot="baseline",
        expected_revision=2,
        occurred_at="2026-08-12T03:00:00Z",
    )
    before = store.path.read_bytes()

    with pytest.raises(ValueError, match="already linked"):
        service.link_snapshot(
            "follow_001",
            earlier.snapshot_id,
            slot="baseline",
            expected_revision=3,
        )
    with pytest.raises(ValueError, match="precedes|cannot precede"):
        service.link_snapshot(
            "follow_001",
            earlier.snapshot_id,
            slot="follow_up",
            expected_revision=3,
        )
    assert store.path.read_bytes() == before


def test_load_rejects_same_unrelated_snapshot_scope_without_rewriting_bytes(
    tmp_path: Path,
) -> None:
    workspace_store, store = _stores(tmp_path)
    workspace = workspace_store.load()[0]
    service = WorkspaceFollowThroughService(store)
    record_node = next(item for item in workspace.nodes if item.id == "first_project")
    unrelated_node = next(item for item in workspace.nodes if item.id == "portfolio_review")
    baseline, _ = save_workspace_snapshot(
        workspace_store,
        node_id=workspace.human_id,
        label="Valid baseline",
        created_at="2026-08-12T01:00:00Z",
    )
    follow_up, _ = save_workspace_snapshot(
        workspace_store,
        node_id=workspace.human_id,
        label="Valid follow-up",
        created_at="2026-08-12T02:00:00Z",
    )
    unrelated_baseline, _ = save_workspace_snapshot(
        workspace_store,
        node_id=unrelated_node.id,
        label="Unrelated baseline",
        created_at="2026-08-12T01:15:00Z",
    )
    unrelated_follow_up, _ = save_workspace_snapshot(
        workspace_store,
        node_id=unrelated_node.id,
        label="Unrelated follow-up",
        created_at="2026-08-12T02:15:00Z",
    )
    service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.ACTION,
        node_id=record_node.id,
        title="Reject unrelated persisted snapshot scope",
        occurred_at="2026-08-12T03:00:00Z",
        record_id="follow_001",
    )
    service.link_snapshot(
        "follow_001",
        baseline.snapshot_id,
        slot="baseline",
        expected_revision=2,
        occurred_at="2026-08-12T04:00:00Z",
    )
    service.link_snapshot(
        "follow_001",
        follow_up.snapshot_id,
        slot="follow_up",
        expected_revision=3,
        occurred_at="2026-08-12T05:00:00Z",
    )

    tampered = json.loads(store.path.read_text(encoding="utf-8"))
    record = tampered["records"][0]
    record["baseline_snapshot_id"] = unrelated_baseline.snapshot_id
    record["follow_up_snapshot_id"] = unrelated_follow_up.snapshot_id
    link_events = [event for event in tampered["events"] if event["snapshot_id"] is not None]
    link_events[0]["snapshot_id"] = unrelated_baseline.snapshot_id
    link_events[1]["snapshot_id"] = unrelated_follow_up.snapshot_id
    store.path.write_text(json.dumps(tampered, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    before = store.path.read_bytes()

    with pytest.raises(SchemaError, match="invalid link-time scope provenance"):
        store.load()

    assert store.path.read_bytes() == before


def test_load_rejects_follow_up_event_before_baseline_without_rewriting_bytes(
    tmp_path: Path,
) -> None:
    workspace_store, store = _stores(tmp_path)
    workspace = workspace_store.load()[0]
    baseline, _ = save_workspace_snapshot(
        workspace_store,
        node_id=workspace.human_id,
        label="Baseline",
        created_at="2026-08-12T01:00:00Z",
    )
    follow_up, _ = save_workspace_snapshot(
        workspace_store,
        node_id=workspace.human_id,
        label="Follow-up",
        created_at="2026-08-12T02:00:00Z",
    )
    service = WorkspaceFollowThroughService(store)
    service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.ACTION,
        node_id=workspace.human_id,
        title="Preserve baseline-before-follow-up history",
        occurred_at="2026-08-12T03:00:00Z",
        record_id="follow_001",
    )
    service.link_snapshot(
        "follow_001",
        baseline.snapshot_id,
        slot="baseline",
        expected_revision=2,
        occurred_at="2026-08-12T04:00:00Z",
    )
    service.link_snapshot(
        "follow_001",
        follow_up.snapshot_id,
        slot="follow_up",
        expected_revision=3,
        occurred_at="2026-08-12T05:00:00Z",
    )
    tampered = json.loads(store.path.read_text(encoding="utf-8"))
    link_events = [event for event in tampered["events"] if event["snapshot_id"] is not None]
    baseline_event, follow_up_event = link_events
    baseline_event["changed_fields"] = ["follow_up_snapshot_id"]
    baseline_event["snapshot_id"] = follow_up.snapshot_id
    follow_up_event["changed_fields"] = ["baseline_snapshot_id"]
    follow_up_event["snapshot_id"] = baseline.snapshot_id
    store.path.write_text(
        json.dumps(tampered, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    before = store.path.read_bytes()

    with pytest.raises(SchemaError, match="follow-up before its baseline"):
        store.load()

    assert store.path.read_bytes() == before


@pytest.mark.parametrize(
    ("tamper_kind", "message"),
    [
        ("filename", "filename does not match embedded snapshot_id"),
        ("workspace_revision", "future workspace revision"),
        ("responses_revision", "future responses revision"),
    ],
)
def test_load_rejects_tampered_linked_live_snapshot_context(
    tmp_path: Path,
    tamper_kind: str,
    message: str,
) -> None:
    workspace_store, store = _stores(tmp_path)
    workspace, responses = workspace_store.load()
    snapshot, snapshot_path = save_workspace_snapshot(
        workspace_store,
        node_id=workspace.human_id,
        label="Linked baseline",
        created_at="2026-08-12T01:00:00Z",
    )
    service = WorkspaceFollowThroughService(store)
    service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.ACTION,
        node_id=workspace.human_id,
        title="Reject tampered live snapshot context",
        occurred_at="2026-08-12T02:00:00Z",
        record_id="follow_001",
    )
    service.link_snapshot(
        "follow_001",
        snapshot.snapshot_id,
        slot="baseline",
        expected_revision=2,
        occurred_at="2026-08-12T03:00:00Z",
    )
    follow_before = store.path.read_bytes()

    if tamper_kind == "filename":
        snapshot_path.rename(snapshot_path.with_name("mismatched_snapshot_id.json"))
    else:
        raw = json.loads(snapshot_path.read_text(encoding="utf-8"))
        if tamper_kind == "workspace_revision":
            raw["workspace_revision"] = workspace.revision + 1
            raw["scorecard"]["workspace_revision"] = workspace.revision + 1
        else:
            raw["responses_revision"] = responses.revision + 1
            raw["scorecard"]["responses_revision"] = responses.revision + 1
        snapshot_path.write_text(
            json.dumps(raw, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    with pytest.raises(SchemaError, match=message):
        store.load()

    assert store.path.read_bytes() == follow_before


def test_service_canonicalizes_multiple_review_sessions_and_rejects_unknown_atomically(
    tmp_path: Path,
) -> None:
    workspace_store, follow_store = _stores(tmp_path)
    workspace, responses = workspace_store.load()
    question_id = workspace.questions[0].id
    sessions = (
        ReviewSession(
            id="review_one",
            node_id=workspace.human_id,
            node_path=(workspace.human_id,),
            mode=ReviewMode.ALL,
            question_ids=(question_id,),
            started_at="2026-08-10T00:00:00Z",
            start_response_revision=1,
            status=ReviewSessionStatus.COMPLETED,
            completed_at="2026-08-10T01:00:00Z",
            end_response_revision=2,
            unanswered_count=1,
        ),
        ReviewSession(
            id="review_two",
            node_id=workspace.human_id,
            node_path=(workspace.human_id,),
            mode=ReviewMode.ALL,
            question_ids=(question_id,),
            started_at="2026-08-11T00:00:00Z",
            start_response_revision=1,
            status=ReviewSessionStatus.COMPLETED,
            completed_at="2026-08-11T01:00:00Z",
            end_response_revision=2,
            unanswered_count=1,
        ),
    )
    workspace_store.save_responses(
        replace(responses, review_sessions=sessions),
        expected_revision=responses.revision,
    )
    service = WorkspaceFollowThroughService(follow_store)

    _saved, singleton, _event = service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.ACTION,
        node_id=workspace.human_id,
        title="Legacy singleton",
        linked_review_session_id="review_one",
        occurred_at="2026-08-12T00:00:00Z",
        record_id="follow_singleton",
    )
    assert singleton.linked_review_session_id == "review_one"
    assert singleton.linked_review_session_ids == ("review_one",)

    _saved, plural, _event = service.create(
        expected_revision=2,
        record_type=FollowThroughRecordType.ACTION,
        node_id=workspace.human_id,
        title="Multiple reviews",
        linked_review_session_ids=("review_one", "review_two", "review_one"),
        occurred_at="2026-08-12T01:00:00Z",
        record_id="follow_plural",
    )
    assert plural.linked_review_session_ids == ("review_one", "review_two")
    assert plural.linked_review_session_id is None
    persisted = json.loads(follow_store.path.read_text(encoding="utf-8"))
    plural_raw = next(item for item in persisted["records"] if item["id"] == "follow_plural")
    assert plural_raw["linked_review_session_ids"] == ["review_one", "review_two"]
    assert "linked_review_session_id" not in plural_raw

    before = follow_store.path.read_bytes()
    with pytest.raises(SchemaError, match="unknown review sessions"):
        service.update(
            "follow_plural",
            expected_revision=3,
            changes={"linked_review_session_ids": ["review_one", "review_missing"]},
            occurred_at="2026-08-12T02:00:00Z",
        )
    assert follow_store.path.read_bytes() == before
