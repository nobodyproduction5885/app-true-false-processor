from __future__ import annotations

import json
import multiprocessing
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

import true_false_processor.workspace_service as workspace_service_module
import true_false_processor.workspace_store as workspace_store_module
from true_false_processor.schema import SchemaError
from true_false_processor.workspace_follow_through_store import FollowThroughStore
from true_false_processor.workspace_models import WorkspaceAnswer
from true_false_processor.workspace_service import WorkspaceService
from true_false_processor.workspace_store import RevisionConflict, WorkspaceStore


def _concurrent_store_save(
    directory: str,
    document_kind: str,
    index: int,
    barrier: Any,
    outcomes: Any,
) -> None:
    store = WorkspaceStore(Path(directory))
    workspace, responses = store.load()
    if document_kind == "workspace":
        original_parse = workspace_store_module.parse_workspace

        def delayed_parse(raw: dict[str, Any]) -> Any:
            parsed = original_parse(raw)
            time.sleep(0.2)
            return parsed

        workspace_store_module.parse_workspace = delayed_parse
        candidate = replace(workspace, description=f"Concurrent process {index}")
        expected_revision = workspace.revision
    else:
        original_parse_responses = workspace_store_module.parse_workspace_responses

        def delayed_parse_responses(raw: dict[str, Any], context: Any) -> Any:
            parsed = original_parse_responses(raw, context)
            time.sleep(0.2)
            return parsed

        workspace_store_module.parse_workspace_responses = delayed_parse_responses
        candidate = replace(
            responses,
            values={
                **responses.values,
                "personal_explore": (WorkspaceAnswer.TRUE if index == 0 else WorkspaceAnswer.FALSE),
            },
        )
        expected_revision = responses.revision
    barrier.wait()
    try:
        if document_kind == "workspace":
            store.save_workspace(candidate, expected_revision=expected_revision)
        else:
            store.save_responses(candidate, expected_revision=expected_revision)
    except RevisionConflict:
        outcomes.put("conflict")
    else:
        outcomes.put("saved")


def test_workspace_initialization_is_collision_safe_and_preserves_unrelated_files(
    tmp_path: Path,
) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    workspace_path, responses_path = store.initialize()
    unrelated = store.directory / "notes.txt"
    unrelated.write_text("keep me", encoding="utf-8")
    original_workspace = workspace_path.read_bytes()
    original_responses = responses_path.read_bytes()

    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        store.initialize()
    assert workspace_path.read_bytes() == original_workspace
    assert responses_path.read_bytes() == original_responses

    store.initialize(force=True, title="My Rebuilt Workspace")
    assert unrelated.read_text(encoding="utf-8") == "keep me"
    workspace, responses = store.load()
    assert workspace.title == "My Rebuilt Workspace"
    assert responses.values == {}


def test_response_updates_are_revision_aware_and_survive_reload(tmp_path: Path) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    service = WorkspaceService(store)
    _, responses = store.load()

    saved = service.set_response(
        question_id="personal_explore",
        value="true",
        expected_revision=responses.revision,
    )
    assert saved.revision == responses.revision + 1
    assert saved.values["personal_explore"] is WorkspaceAnswer.TRUE
    _, reloaded = store.load()
    assert reloaded.values["personal_explore"] is WorkspaceAnswer.TRUE

    with pytest.raises(RevisionConflict, match="responses revision conflict"):
        service.set_response(
            question_id="personal_questions",
            value="false",
            expected_revision=responses.revision,
        )


def test_snapshot_uses_one_loaded_state_and_one_as_of(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    original_load = store.load
    load_count = 0

    def counted_load():
        nonlocal load_count
        load_count += 1
        return original_load()

    moment = "2026-08-01T12:00:00+00:00"
    monkeypatch.setattr(store, "load", counted_load)
    monkeypatch.setattr(workspace_service_module, "utc_now", lambda: moment)

    snapshot = WorkspaceService(store).snapshot(node_id="first_project")

    assert load_count == 1
    assert snapshot["scorecard"]["generated_at"] == moment
    assert snapshot["review"]["as_of"] == moment
    assert snapshot["responses"]["revision"] == snapshot["scorecard"]["responses_revision"]


def test_concurrent_same_revision_response_writes_cannot_overwrite_each_other(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    service = WorkspaceService(store)
    _, responses = store.load()
    original_save = store.save_responses
    barrier = threading.Barrier(2)

    def synchronized_save(candidate, *, expected_revision: int):
        barrier.wait(timeout=5)
        return original_save(candidate, expected_revision=expected_revision)

    monkeypatch.setattr(store, "save_responses", synchronized_save)

    def attempt(question_id: str) -> str:
        try:
            service.set_response(
                question_id=question_id,
                value="true",
                expected_revision=responses.revision,
            )
        except RevisionConflict:
            return "conflict"
        return "saved"

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(attempt, ("personal_explore", "personal_questions")))

    assert sorted(outcomes) == ["conflict", "saved"]
    _, reloaded = store.load()
    assert reloaded.revision == responses.revision + 1
    assert len(reloaded.values) == 1


def test_two_store_instances_cannot_overwrite_same_workspace_revision(
    tmp_path: Path,
) -> None:
    first = WorkspaceStore(tmp_path / "workspace")
    first.initialize()
    second = WorkspaceStore(first.directory)
    workspace, _responses = first.load()
    candidates = (
        replace(workspace, description="First concurrent workspace write"),
        replace(workspace, description="Second concurrent workspace write"),
    )
    barrier = threading.Barrier(2)

    def attempt(store: WorkspaceStore, candidate: Any) -> str:
        barrier.wait(timeout=5)
        try:
            store.save_workspace(candidate, expected_revision=workspace.revision)
        except RevisionConflict:
            return "conflict"
        return "saved"

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = (
            executor.submit(attempt, first, candidates[0]),
            executor.submit(attempt, second, candidates[1]),
        )
        outcomes = [future.result(timeout=5) for future in futures]

    reloaded, _responses = first.load()
    assert sorted(outcomes) == ["conflict", "saved"]
    assert reloaded.revision == workspace.revision + 1
    assert reloaded.description in {item.description for item in candidates}


def test_two_store_instances_cannot_overwrite_same_responses_revision(
    tmp_path: Path,
) -> None:
    first = WorkspaceStore(tmp_path / "workspace")
    first.initialize()
    second = WorkspaceStore(first.directory)
    _workspace, responses = first.load()
    candidates = (
        replace(
            responses,
            values={"personal_explore": WorkspaceAnswer.TRUE},
        ),
        replace(
            responses,
            values={"personal_questions": WorkspaceAnswer.FALSE},
        ),
    )
    barrier = threading.Barrier(2)

    def attempt(store: WorkspaceStore, candidate: Any) -> str:
        barrier.wait(timeout=5)
        try:
            store.save_responses(candidate, expected_revision=responses.revision)
        except RevisionConflict:
            return "conflict"
        return "saved"

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = (
            executor.submit(attempt, first, candidates[0]),
            executor.submit(attempt, second, candidates[1]),
        )
        outcomes = [future.result(timeout=5) for future in futures]

    _workspace, reloaded = first.load()
    assert sorted(outcomes) == ["conflict", "saved"]
    assert reloaded.revision == responses.revision + 1
    assert len(reloaded.values) == 1


@pytest.mark.parametrize("document_kind", ("workspace", "responses"))
def test_spawned_processes_cannot_overwrite_same_revision(
    tmp_path: Path,
    document_kind: str,
) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    initial_workspace, initial_responses = store.load()
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(2)
    outcomes = context.Queue()
    processes = [
        context.Process(
            target=_concurrent_store_save,
            args=(str(store.directory), document_kind, index, barrier, outcomes),
        )
        for index in range(2)
    ]

    for process in processes:
        process.start()
    for process in processes:
        process.join(timeout=10)
    try:
        assert all(not process.is_alive() for process in processes)
        assert [process.exitcode for process in processes] == [0, 0]
        assert sorted(outcomes.get(timeout=2) for _process in processes) == [
            "conflict",
            "saved",
        ]
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)

    reloaded_workspace, reloaded_responses = store.load()
    if document_kind == "workspace":
        assert reloaded_workspace.revision == initial_workspace.revision + 1
        assert reloaded_workspace.description in {
            "Concurrent process 0",
            "Concurrent process 1",
        }
    else:
        assert reloaded_responses.revision == initial_responses.revision + 1
        assert len(reloaded_responses.values) == 1


def test_initialize_releases_definition_locks_before_follow_through_initialize(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    original_initialize = FollowThroughStore.initialize

    def wrapped_initialize(
        follow_store: FollowThroughStore,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        def acquire_definition_locks() -> bool:
            workspace_acquired = store._workspace_lock.acquire(timeout=2)
            if not workspace_acquired:
                return False
            try:
                responses_acquired = store._responses_lock.acquire(timeout=2)
                if responses_acquired:
                    store._responses_lock.release()
                return responses_acquired
            finally:
                store._workspace_lock.release()

        with ThreadPoolExecutor(max_workers=1) as executor:
            assert executor.submit(acquire_definition_locks).result(timeout=3)
        return original_initialize(follow_store, *args, **kwargs)

    monkeypatch.setattr(FollowThroughStore, "initialize", wrapped_initialize)

    store.initialize()
    assert FollowThroughStore(store).path.is_file()


def test_project_template_and_custom_question_roll_up_to_human(tmp_path: Path) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    service = WorkspaceService(store)
    workspace, _ = store.load()

    project = service.add_project_template(
        title="Launch Better Reports",
        expected_revision=workspace.revision,
    )
    workspace, responses = store.load()
    assert project.kind.value == "project"
    assert project.parent_id == "projects"
    assert any(node.parent_id == project.id for node in workspace.nodes)
    assert any(question.node_id.startswith(project.id) for question in workspace.questions)
    assert responses.workspace_revision == workspace.revision

    category = service.add_node(
        parent_id=project.id,
        kind="category",
        title="Learning",
        expected_revision=workspace.revision,
    )
    workspace, _ = store.load()
    attribute = service.add_attribute(
        title="Confidence",
        group="Custom",
        subject_scope="project",
        attribute_class="project_health",
        expected_revision=workspace.revision,
    )
    workspace, _ = store.load()
    question = service.add_question(
        node_id=category.id,
        text="I can explain the next learning experiment.",
        contributions=[
            {
                "attribute_id": attribute.id,
                "true_points": 2,
                "false_points": -1,
            }
        ],
        expected_revision=workspace.revision,
    )
    workspace, responses = store.load()
    saved = service.set_response(
        question_id=question.id,
        value="true",
        expected_revision=responses.revision,
    )
    scorecard = service.scorecard(node_id="human")
    confidence = next(
        item for item in scorecard["attributes"] if item["attribute_id"] == attribute.id
    )
    assert saved.values[question.id] is WorkspaceAnswer.TRUE
    assert confidence["normalized_score"] == 100.0
    assert any(item["question_id"] == question.id for item in confidence["evidence"])


def test_custom_authoring_rejects_scope_leakage_without_mutation(tmp_path: Path) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    service = WorkspaceService(store)
    workspace, responses = store.load()
    workspace_bytes = store.workspace_path.read_bytes()
    responses_bytes = store.responses_path.read_bytes()

    with pytest.raises(ValueError, match="cannot target measure personal_agency_capacity"):
        service.add_question(
            node_id="first_project_clarity",
            text="This project evidence must remain project-scoped.",
            contributions=[
                {
                    "attribute_id": "personal_agency_capacity",
                    "true_points": 2,
                    "false_points": -1,
                }
            ],
            expected_revision=workspace.revision,
        )
    with pytest.raises(ValueError, match="does not match node scope project"):
        service.add_question(
            node_id="first_project_clarity",
            text="This question declares the wrong subject scope.",
            subject_scope="person",
            contributions=[
                {
                    "attribute_id": "personal_agency_capacity",
                    "true_points": 2,
                    "false_points": -1,
                }
            ],
            expected_revision=workspace.revision,
        )
    with pytest.raises(ValueError, match="does not match subject scope project"):
        service.add_attribute(
            title="Mismatched Capacity",
            group="Custom",
            subject_scope="project",
            attribute_class="operating_capacity",
            expected_revision=workspace.revision,
        )

    reloaded_workspace, reloaded_responses = store.load()
    assert reloaded_workspace.revision == workspace.revision
    assert reloaded_responses.revision == responses.revision
    assert store.workspace_path.read_bytes() == workspace_bytes
    assert store.responses_path.read_bytes() == responses_bytes


def test_long_project_titles_generate_schema_safe_template_ids(tmp_path: Path) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    service = WorkspaceService(store)
    workspace, _ = store.load()

    project = service.add_project_template(
        title="A very long project title that should remain understandable and safe",
        expected_revision=workspace.revision,
    )
    workspace, _ = store.load()
    generated_ids = [
        item.id for item in workspace.nodes if item.id == project.id or item.parent_id == project.id
    ] + [item.id for item in workspace.questions if item.node_id.startswith(project.id)]
    assert generated_ids
    assert all(len(item_id) <= 64 for item_id in generated_ids)


def test_workspace_mutations_preserve_response_values(tmp_path: Path) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    service = WorkspaceService(store)
    workspace, responses = store.load()
    service.set_response(
        question_id="personal_explore",
        value="false",
        expected_revision=responses.revision,
    )
    workspace, _ = store.load()
    service.add_node(
        parent_id="projects",
        kind="category",
        title="Ideas",
        expected_revision=workspace.revision,
    )
    workspace, responses = store.load()
    assert responses.values["personal_explore"] is WorkspaceAnswer.FALSE
    assert responses.workspace_revision == workspace.revision


def test_store_rejects_identity_change_and_unknown_response_loss(tmp_path: Path) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    workspace, responses = store.load()

    with pytest.raises(SchemaError, match="identity cannot change"):
        store.save_workspace(
            replace(workspace, id="different-workspace"),
            expected_revision=workspace.revision,
        )

    with pytest.raises(SchemaError, match="unknown question ids"):
        store.save_responses(
            replace(
                responses,
                values={"unknown_question": WorkspaceAnswer.TRUE},
            ),
            expected_revision=responses.revision,
        )


def test_atomic_response_failure_preserves_existing_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    _, responses = store.load()
    original = store.responses_path.read_bytes()

    from true_false_processor import io_utils

    def fail_replace(_source: object, _destination: object) -> None:
        raise OSError("simulated workspace replace failure")

    monkeypatch.setattr(io_utils.os, "replace", fail_replace)
    with pytest.raises(OSError, match="simulated workspace replace failure"):
        store.save_responses(
            responses,
            expected_revision=responses.revision,
        )
    assert store.responses_path.read_bytes() == original
    assert list(store.directory.glob(f".{store.responses_path.name}.*.tmp")) == []


def test_workspace_files_are_deterministic_json(tmp_path: Path) -> None:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    workspace_document = json.loads(store.workspace_path.read_text(encoding="utf-8"))
    responses_document = json.loads(store.responses_path.read_text(encoding="utf-8"))
    assert workspace_document["schema_version"] == "1.0"
    assert responses_document["schema_version"] == "1.0"
    assert list(responses_document["values"]) == []
