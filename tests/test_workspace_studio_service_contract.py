from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from true_false_processor.workspace_follow_through import FollowThroughRecordType
from true_false_processor.workspace_follow_through_store import (
    FollowThroughStore,
    WorkspaceFollowThroughService,
)
from true_false_processor.workspace_lifecycle import (
    LifecycleOperation,
    LifecycleOperationKind,
    apply_lifecycle_operation,
    preview_lifecycle_operation,
)
from true_false_processor.workspace_lifecycle_service import WorkspaceLifecycleService
from true_false_processor.workspace_service import WorkspaceService
from true_false_processor.workspace_snapshots import save_workspace_snapshot
from true_false_processor.workspace_store import WorkspaceStore
from true_false_processor.workspace_studio import (
    StudioConflictError,
    StudioOperation,
    StudioOperationKind,
    apply_studio_operation,
    preview_studio_operation,
)
from true_false_processor.workspace_studio_service import WorkspaceStudioService
from true_false_processor.workspace_templates import clone_workspace_subtree
from true_false_processor.workspace_validation import parse_workspace


def _store(tmp_path: Path) -> WorkspaceStore:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    return store


def _create_category() -> StudioOperation:
    return StudioOperation(
        kind=StudioOperationKind.CREATE_NODE,
        target_ids=(),
        payload={
            "id": "studio_service_category",
            "kind": "category",
            "title": "Studio Service Category",
            "description": "Persistence-aware Studio acceptance category.",
            "parent_id": "first_project",
            "order": 900,
        },
        options={},
    )


def _create_domain() -> StudioOperation:
    return StudioOperation(
        kind=StudioOperationKind.CREATE_NODE,
        target_ids=(),
        payload={
            "id": "studio_acceptance_domain",
            "kind": "domain",
            "title": "Studio Acceptance Domain",
            "description": "Rendered Studio domain acceptance definition.",
            "parent_id": "human",
            "order": 80,
        },
        options={},
    )


def _owned_bytes(store: WorkspaceStore) -> tuple[bytes, bytes, bytes]:
    return (
        store.workspace_path.read_bytes(),
        store.responses_path.read_bytes(),
        FollowThroughStore(store).path.read_bytes(),
    )


def _all_owned_bytes(store: WorkspaceStore) -> tuple[bytes, bytes, bytes, dict[str, bytes]]:
    snapshots = store.directory / "snapshots"
    return (
        *_owned_bytes(store),
        {path.name: path.read_bytes() for path in sorted(snapshots.glob("*.json"))}
        if snapshots.exists()
        else {},
    )


def _pack_question(store: WorkspaceStore) -> str:
    workspace, _responses = store.load()
    return next(
        item.id
        for record in workspace.installed_packs
        for item in record.definition_fingerprints
        if item.kind == "question"
    )


def _bulk_tag_operation(question_id: str) -> StudioOperation:
    return StudioOperation(
        kind=StudioOperationKind.BULK_QUESTIONS_TAGS,
        target_ids=(question_id,),
        payload={"add": ["impact-contract"], "remove": []},
        options={},
    )


def _lifecycle_question_edit(question_id: str) -> LifecycleOperation:
    return LifecycleOperation(
        kind=LifecycleOperationKind.UPDATE_QUESTION,
        target_id=question_id,
        changes={"text": "Private lifecycle draft question text"},
        options={},
    )


def _seed_linked_history(store: WorkspaceStore) -> tuple[str, str, str]:
    question_id = _pack_question(store)
    workspace, responses = store.load()
    question = next(item for item in workspace.questions if item.id == question_id)
    workspace_service = WorkspaceService(store)
    session = workspace_service.start_review(
        node_id=question.node_id,
        mode="all",
        expected_revision=responses.revision,
        as_of="2026-08-22T12:00:00Z",
    )
    _workspace, responses = store.load()
    workspace_service.set_response(
        question_id=question_id,
        value="true",
        expected_revision=responses.revision,
        session_id=session.id,
        reviewed_at="2026-08-22T12:01:00Z",
    )
    _workspace, responses = store.load()
    workspace_service.complete_review(
        session_id=session.id,
        expected_revision=responses.revision,
        completed_at="2026-08-22T12:02:00Z",
    )
    snapshot, _path = save_workspace_snapshot(
        store,
        node_id=question.node_id,
        label="Impact contract snapshot",
        created_at="2026-08-22T12:03:00Z",
    )
    follow_store = FollowThroughStore(store)
    follow_service = WorkspaceFollowThroughService(follow_store)
    follow = follow_store.load()
    saved, record, _event = follow_service.create(
        expected_revision=follow.revision,
        record_type=FollowThroughRecordType.ACTION,
        node_id=question.node_id,
        title="Private follow-through title",
        description="Private follow-through evidence",
        linked_question_ids=(question_id,),
        linked_attribute_ids=tuple(item.attribute_id for item in question.contributions),
        record_id="impact_follow_record",
        occurred_at="2026-08-22T12:04:00Z",
    )
    follow_service.link_snapshot(
        record.id,
        snapshot.snapshot_id,
        slot="baseline",
        expected_revision=saved.revision,
        note="Private snapshot note",
        occurred_at="2026-08-22T12:05:00Z",
    )
    return question_id, record.id, snapshot.snapshot_id


def test_valid_domain_preview_is_hypothetical_and_apply_is_exactly_once(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    service = WorkspaceStudioService(store)
    operation = _create_domain()
    before_preview = _owned_bytes(store)

    preview = service.preview(operation)

    assert preview.hypothetical is True
    assert preview.workspace_revision == store.load()[0].revision == 1
    assert len(preview.fingerprint) == 64
    assert set(preview.fingerprint) <= set("0123456789ABCDEF")
    assert preview.created_node_ids == ("studio_acceptance_domain",)
    assert _owned_bytes(store) == before_preview

    service.apply(
        operation,
        expected_revision=preview.workspace_revision,
        preview_fingerprint=preview.fingerprint,
    )

    workspace, _responses = store.load()
    assert [node.id for node in workspace.nodes].count("studio_acceptance_domain") == 1
    before_replay = _owned_bytes(store)
    with pytest.raises(ValueError, match="revision|stale"):
        service.apply(
            operation,
            expected_revision=preview.workspace_revision,
            preview_fingerprint=preview.fingerprint,
        )
    assert _owned_bytes(store) == before_replay


def test_automatic_id_apply_is_stale_after_intervening_namespace_collision(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    service = WorkspaceStudioService(store)
    automatic = StudioOperation(
        kind=StudioOperationKind.CREATE_NODE,
        target_ids=(),
        payload={
            "kind": "category",
            "title": "Collision Candidate",
            "description": "",
            "parent_id": "first_project",
            "order": 901,
        },
        options={},
    )
    preview = service.preview(automatic)
    assert preview.created_node_ids == ("collision_candidate",)

    intervening = StudioOperation(
        kind=StudioOperationKind.CREATE_NODE,
        target_ids=(),
        payload={
            "id": "collision_candidate",
            "kind": "category",
            "title": "Intervening Definition",
            "description": "",
            "parent_id": "first_project",
            "order": 902,
        },
        options={},
    )
    intervening_preview = service.preview(intervening)
    service.apply(
        intervening,
        expected_revision=intervening_preview.workspace_revision,
        preview_fingerprint=intervening_preview.fingerprint,
    )
    before_rejected_apply = _owned_bytes(store)

    with pytest.raises(ValueError, match="revision|stale"):
        service.apply(
            automatic,
            expected_revision=preview.workspace_revision,
            preview_fingerprint=preview.fingerprint,
        )

    assert _owned_bytes(store) == before_rejected_apply
    workspace, _responses = store.load()
    assert [item.id for item in workspace.nodes].count("collision_candidate") == 1


def test_service_preview_is_byte_preserving(tmp_path: Path) -> None:
    store = _store(tmp_path)
    service = WorkspaceStudioService(store)
    follow_path = FollowThroughStore(store).path
    before = (
        store.workspace_path.read_bytes(),
        store.responses_path.read_bytes(),
        follow_path.read_bytes(),
    )

    preview = service.preview(_create_category())

    assert preview.hypothetical is True
    assert (
        store.workspace_path.read_bytes(),
        store.responses_path.read_bytes(),
        follow_path.read_bytes(),
    ) == before


def test_service_apply_aligns_all_live_workspace_revisions(tmp_path: Path) -> None:
    store = _store(tmp_path)
    service = WorkspaceStudioService(store)
    operation = _create_category()
    preview = service.preview(operation)

    result = service.apply(
        operation,
        expected_revision=preview.workspace_revision,
        preview_fingerprint=preview.fingerprint,
    )

    workspace, responses = store.load()
    follow = FollowThroughStore(store).load()
    assert result.workspace.revision == workspace.revision == 2
    assert responses.workspace_revision == 2
    assert follow.workspace_revision == 2
    assert any(node.id == "studio_service_category" for node in workspace.nodes)


def test_service_rejects_replay_and_keeps_bytes_stable(tmp_path: Path) -> None:
    store = _store(tmp_path)
    service = WorkspaceStudioService(store)
    operation = _create_category()
    preview = service.preview(operation)
    service.apply(
        operation,
        expected_revision=preview.workspace_revision,
        preview_fingerprint=preview.fingerprint,
    )
    follow_path = FollowThroughStore(store).path
    before = (
        store.workspace_path.read_bytes(),
        store.responses_path.read_bytes(),
        follow_path.read_bytes(),
    )

    with pytest.raises(ValueError, match="revision|stale"):
        service.apply(
            operation,
            expected_revision=preview.workspace_revision,
            preview_fingerprint=preview.fingerprint,
        )

    assert (
        store.workspace_path.read_bytes(),
        store.responses_path.read_bytes(),
        follow_path.read_bytes(),
    ) == before


def test_service_state_is_structural_and_non_generative(tmp_path: Path) -> None:
    service = WorkspaceStudioService(_store(tmp_path))

    state = service.state()

    assert state["studio_boundaries"] == {
        "drafts_persist_automatically": False,
        "psychometric_validation": False,
        "scientific_validity": False,
        "population_norms": False,
        "automatic_scoring_generation": False,
    }
    assert "responses" not in state
    assert "follow_through" not in state


def test_existing_question_preview_reports_complete_bounded_impact_without_mutation(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    question_id, record_id, snapshot_id = _seed_linked_history(store)
    before = _all_owned_bytes(store)

    preview = WorkspaceStudioService(store).preview(_bulk_tag_operation(question_id))
    document = preview.to_dict()

    assert _all_owned_bytes(store) == before
    assert document["current_answered_question_ids"] == [question_id]
    assert document["answer_event_count"] == 1
    assert document["review_session_count"] == 1
    assert document["affected_review_question_ids"] == [question_id]
    assert document["affected_review_queues"]
    assert document["affected_scorecard_scope_ids"]
    assert document["affected_follow_through_record_ids"] == [record_id]
    assert document["affected_follow_through_event_count"] == 2
    assert document["linked_baseline_snapshot_ids"] == [snapshot_id]
    assert document["linked_follow_up_snapshot_ids"] == []
    assert snapshot_id in document["affected_snapshot_ids"]
    assert len(document["snapshot_inventory_fingerprint"]) == 64
    assert len(document["installed_pack_impacts"]) == 1
    pack_impact = document["installed_pack_impacts"][0]
    assert pack_impact["status_before"] == "current"
    assert pack_impact["expected_status_after"] == "user-diverged"
    assert f"question:{question_id}" in pack_impact["changed_definition_ids"]
    assert document["backup_recommended"] is True
    assert document["reversible_by_restore"] is False
    rendered = json.dumps(document, sort_keys=True)
    for private_value in (
        "Private follow-through title",
        "Private follow-through evidence",
        "Private snapshot note",
        "Impact contract snapshot",
    ):
        assert private_value not in rendered


def test_relevant_follow_through_change_makes_apply_stale_and_preserves_bytes(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    question_id, record_id, _snapshot_id = _seed_linked_history(store)
    service = WorkspaceStudioService(store)
    operation = _bulk_tag_operation(question_id)
    preview = service.preview(operation)
    follow_store = FollowThroughStore(store)
    follow_service = WorkspaceFollowThroughService(follow_store)
    follow = follow_store.load()
    follow_service.update(
        record_id,
        expected_revision=follow.revision,
        changes={"tags": ["changed-after-preview"]},
        occurred_at="2026-08-22T12:06:00Z",
    )
    before_rejected_apply = _all_owned_bytes(store)

    with pytest.raises(StudioConflictError, match="stale|match"):
        service.apply(
            operation,
            expected_revision=preview.workspace_revision,
            preview_fingerprint=preview.fingerprint,
        )

    assert _all_owned_bytes(store) == before_rejected_apply


def test_relevant_snapshot_addition_makes_apply_stale_and_preserves_bytes(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    question_id = _pack_question(store)
    workspace, _responses = store.load()
    question = next(item for item in workspace.questions if item.id == question_id)
    service = WorkspaceStudioService(store)
    operation = _bulk_tag_operation(question_id)
    preview = service.preview(operation)
    save_workspace_snapshot(
        store,
        node_id=question.node_id,
        label="Relevant post-preview snapshot",
        created_at="2026-08-22T13:00:00Z",
    )
    before_rejected_apply = _all_owned_bytes(store)

    with pytest.raises(StudioConflictError, match="stale|match"):
        service.apply(
            operation,
            expected_revision=preview.workspace_revision,
            preview_fingerprint=preview.fingerprint,
        )

    assert _all_owned_bytes(store) == before_rejected_apply


def test_installed_pack_provenance_change_at_same_revision_makes_apply_stale(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    workspace, responses = store.load()
    record = workspace.installed_packs[0]
    question_id = next(
        item.id for item in record.definition_fingerprints if item.kind == "question"
    )
    operation = _bulk_tag_operation(question_id)
    preview = preview_studio_operation(workspace, responses, operation)
    changed_record = replace(record, definition_sha256="A" * 64)
    changed_workspace = parse_workspace(
        replace(workspace, installed_packs=(changed_record,)).to_dict()
    )

    with pytest.raises(StudioConflictError, match="stale|match"):
        apply_studio_operation(
            changed_workspace,
            responses,
            operation,
            expected_revision=workspace.revision,
            preview_fingerprint=preview.fingerprint,
        )


def test_creation_preview_has_no_prior_history_or_submitted_content(tmp_path: Path) -> None:
    store = _store(tmp_path)
    preview = WorkspaceStudioService(store).preview(_create_domain())
    document = preview.to_dict()

    assert document["current_answered_question_ids"] == []
    assert document["answer_event_count"] == 0
    assert document["review_session_count"] == 0
    assert document["affected_follow_through_record_ids"] == []
    assert document["affected_snapshot_ids"] == []
    assert document["installed_pack_impacts"] == []
    rendered = json.dumps(document, sort_keys=True)
    assert "Studio Acceptance Domain" not in rendered
    assert "Rendered Studio domain acceptance definition" not in rendered


def test_unrelated_follow_through_and_snapshot_state_is_not_reported(tmp_path: Path) -> None:
    store = _store(tmp_path)
    workspace, _responses = store.load()
    target_id = _pack_question(store)
    target = next(item for item in workspace.questions if item.id == target_id)
    unrelated = next(item for item in workspace.questions if item.node_id != target.node_id)
    snapshot, _path = save_workspace_snapshot(
        store,
        node_id=unrelated.node_id,
        label="Unrelated snapshot",
        created_at="2026-08-22T14:00:00Z",
    )
    follow_store = FollowThroughStore(store)
    follow_service = WorkspaceFollowThroughService(follow_store)
    follow = follow_store.load()
    _saved, record, _event = follow_service.create(
        expected_revision=follow.revision,
        record_type=FollowThroughRecordType.ACTION,
        node_id=unrelated.node_id,
        title="Unrelated record",
        linked_question_ids=(unrelated.id,),
        record_id="unrelated_follow_record",
        occurred_at="2026-08-22T14:01:00Z",
    )

    preview = WorkspaceStudioService(store).preview(_bulk_tag_operation(target_id))

    assert record.id not in preview.affected_follow_through_record_ids
    assert snapshot.snapshot_id not in preview.affected_snapshot_ids


def test_lifecycle_existing_pack_question_reports_shared_bounded_impact(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    question_id, record_id, baseline_snapshot_id = _seed_linked_history(store)
    workspace, _responses = store.load()
    question = next(item for item in workspace.questions if item.id == question_id)
    follow_store = FollowThroughStore(store)
    follow_service = WorkspaceFollowThroughService(follow_store)
    follow = follow_store.load()
    follow_up, _path = save_workspace_snapshot(
        store,
        node_id=question.node_id,
        label="Private follow-up snapshot label",
        created_at="2026-08-22T12:06:00Z",
    )
    follow_service.link_snapshot(
        record_id,
        follow_up.snapshot_id,
        slot="follow_up",
        expected_revision=follow.revision,
        note="Private follow-up snapshot note",
        occurred_at="2026-08-22T12:07:00Z",
    )
    relevant_unlinked, _path = save_workspace_snapshot(
        store,
        node_id=question.node_id,
        label="Private unlinked snapshot label",
        created_at="2026-08-22T12:08:00Z",
    )
    workspace, _responses = store.load()
    ancestor_ids = set()
    node_by_id = {item.id: item for item in workspace.nodes}
    current_node = node_by_id[question.node_id]
    while True:
        ancestor_ids.add(current_node.id)
        if current_node.parent_id is None:
            break
        current_node = node_by_id[current_node.parent_id]
    unrelated_question = next(
        item for item in workspace.questions if item.node_id not in ancestor_ids
    )
    unrelated, _path = save_workspace_snapshot(
        store,
        node_id=unrelated_question.node_id,
        label="Private unrelated snapshot label",
        created_at="2026-08-22T12:09:00Z",
    )
    before = _all_owned_bytes(store)

    preview = WorkspaceLifecycleService(store).preview(_lifecycle_question_edit(question_id))
    document = preview.to_dict()

    assert _all_owned_bytes(store) == before
    assert document["current_response_question_ids"] == [question_id]
    assert document["historical_event_count"] == 1
    assert document["historical_session_count"] == 1
    assert document["affected_review_question_ids"] == [question_id]
    assert document["affected_review_queues"]
    assert document["affected_follow_through_record_ids"] == [record_id]
    assert document["linked_baseline_snapshot_ids"] == [baseline_snapshot_id]
    assert document["linked_follow_up_snapshot_ids"] == [follow_up.snapshot_id]
    assert set(document["affected_snapshot_ids"]) == {
        baseline_snapshot_id,
        follow_up.snapshot_id,
        relevant_unlinked.snapshot_id,
    }
    assert unrelated.snapshot_id not in document["affected_snapshot_ids"]
    assert len(document["snapshot_inventory_fingerprint"]) == 64
    assert len(document["installed_pack_impacts"]) == 1
    pack_impact = document["installed_pack_impacts"][0]
    installation = workspace.installed_packs[0]
    assert document["affected_installed_pack_installation_ids"] == [installation.installation_id]
    assert document["affected_installed_pack_ids"] == [installation.pack_id]
    assert pack_impact["status_before"] == "current"
    assert pack_impact["expected_status_after"] == "user-diverged"
    assert pack_impact["changed_definition_ids"] == [f"question:{question_id}"]
    assert document["changed_definition_ids"] == [f"question:{question_id}"]
    assert "installed-pack-user-divergence" in document["structural_warning_codes"]
    rendered = json.dumps(document, sort_keys=True)
    for private_value in (
        "Private lifecycle draft question text",
        "Private follow-through title",
        "Private follow-through evidence",
        "Private snapshot note",
        "Private follow-up snapshot label",
        "Private follow-up snapshot note",
        "Private unlinked snapshot label",
        "Private unrelated snapshot label",
        str(store.directory),
    ):
        assert private_value not in rendered


def test_lifecycle_relevant_snapshot_addition_is_stale_and_preserves_all_owned_bytes(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    question_id = _pack_question(store)
    workspace, _responses = store.load()
    question = next(item for item in workspace.questions if item.id == question_id)
    operation = _lifecycle_question_edit(question_id)
    service = WorkspaceLifecycleService(store)
    preview = service.preview(operation)
    save_workspace_snapshot(
        store,
        node_id=question.node_id,
        label="Private relevant post-preview snapshot",
        created_at="2026-08-22T13:00:00Z",
    )
    before_rejected_apply = _all_owned_bytes(store)

    with pytest.raises(ValueError, match="stale|match") as error:
        service.apply(
            operation,
            expected_revision=preview.workspace_revision,
            preview_fingerprint=preview.fingerprint,
        )

    assert _all_owned_bytes(store) == before_rejected_apply
    assert "Private" not in str(error.value)
    assert str(store.directory) not in str(error.value)


def test_node_reparent_binds_old_and_destination_snapshots_and_rejects_late_addition(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    lifecycle = WorkspaceLifecycleService(store)
    workspace, _responses = store.load()
    destination = lifecycle.clone(
        node_id="first_project",
        parent_id="projects",
        title="Private candidate destination",
        expected_revision=workspace.revision,
    )
    old_snapshot, _old_path = save_workspace_snapshot(
        store,
        node_id="first_project",
        label="Private old scope snapshot",
        created_at="2026-08-24T10:00:00Z",
    )
    destination_snapshot, _destination_path = save_workspace_snapshot(
        store,
        node_id=destination.root_node_id,
        label="Private destination scope snapshot",
        created_at="2026-08-24T10:01:00Z",
    )
    unrelated_snapshot, _unrelated_path = save_workspace_snapshot(
        store,
        node_id="personal_profile",
        label="Private unrelated scope snapshot",
        created_at="2026-08-24T10:02:00Z",
    )
    operation = LifecycleOperation(
        kind=LifecycleOperationKind.UPDATE_NODE,
        target_id="first_project_clarity",
        changes={"parent_id": destination.root_node_id},
        options={},
    )
    before_preview = _all_owned_bytes(store)

    preview = lifecycle.preview(operation)

    assert _all_owned_bytes(store) == before_preview
    assert {
        "human",
        "projects",
        "first_project",
        "first_project_clarity",
        destination.root_node_id,
    } <= set(preview.affected_scorecard_node_ids)
    assert {old_snapshot.snapshot_id, destination_snapshot.snapshot_id} <= set(
        preview.affected_snapshot_ids
    )
    assert unrelated_snapshot.snapshot_id not in preview.affected_snapshot_ids

    save_workspace_snapshot(
        store,
        node_id=destination.root_node_id,
        label="Private late destination snapshot",
        created_at="2026-08-24T10:03:00Z",
    )
    before_rejected_apply = _all_owned_bytes(store)
    with pytest.raises(ValueError, match="stale|match") as error:
        lifecycle.apply(
            operation,
            expected_revision=preview.workspace_revision,
            preview_fingerprint=preview.fingerprint,
        )

    assert _all_owned_bytes(store) == before_rejected_apply
    assert "Private" not in str(error.value)
    assert str(store.directory) not in str(error.value)


@pytest.mark.parametrize("change", ["modify", "remove"])
def test_destination_snapshot_change_or_removal_is_stale_and_byte_preserving(
    tmp_path: Path,
    change: str,
) -> None:
    store = _store(tmp_path)
    snapshot, path = save_workspace_snapshot(
        store,
        node_id="first_project_momentum",
        label="Private destination snapshot",
        created_at="2026-08-24T11:00:00Z",
    )
    operation = LifecycleOperation(
        kind=LifecycleOperationKind.UPDATE_QUESTION,
        target_id="first_project_q_clarity_next",
        changes={"node_id": "first_project_momentum"},
        options={},
    )
    lifecycle = WorkspaceLifecycleService(store)
    preview = lifecycle.preview(operation)
    assert snapshot.snapshot_id in preview.affected_snapshot_ids
    if change == "modify":
        document = json.loads(path.read_text(encoding="utf-8"))
        document["label"] = "Private modified destination snapshot"
        path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    else:
        path.unlink()
    before_rejected_apply = _all_owned_bytes(store)

    with pytest.raises(ValueError, match="stale|match") as error:
        lifecycle.apply(
            operation,
            expected_revision=preview.workspace_revision,
            preview_fingerprint=preview.fingerprint,
        )

    assert _all_owned_bytes(store) == before_rejected_apply
    assert "Private" not in str(error.value)
    assert str(store.directory) not in str(error.value)


def test_question_move_preserves_stable_history_and_exact_candidate_impact(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    question_id, record_id, source_snapshot_id = _seed_linked_history(store)
    workspace, responses = store.load()
    question = next(item for item in workspace.questions if item.id == question_id)
    destination_node_id = "first_project_momentum"
    assert question.node_id != destination_node_id
    destination_snapshot, _path = save_workspace_snapshot(
        store,
        node_id=destination_node_id,
        label="Private question destination snapshot",
        created_at="2026-08-24T12:00:00Z",
    )
    operation = LifecycleOperation(
        kind=LifecycleOperationKind.UPDATE_QUESTION,
        target_id=question_id,
        changes={"node_id": destination_node_id},
        options={},
    )
    lifecycle = WorkspaceLifecycleService(store)
    before_preview = _all_owned_bytes(store)

    preview = lifecycle.preview(operation)

    assert _all_owned_bytes(store) == before_preview
    assert {question.node_id, destination_node_id, "first_project", "projects", "human"} <= set(
        preview.affected_scorecard_node_ids
    )
    assert preview.current_response_question_ids == (question_id,)
    assert preview.historical_event_count == 1
    assert preview.historical_session_count == 1
    assert set(preview.affected_measure_ids) == {
        contribution.attribute_id for contribution in question.contributions
    }
    assert preview.affected_follow_through_record_ids == (record_id,)
    assert {source_snapshot_id, destination_snapshot.snapshot_id} <= set(
        preview.affected_snapshot_ids
    )
    assert len(preview.installed_pack_impacts) == 1
    assert preview.installed_pack_impacts[0].changed_definition_ids == (f"question:{question_id}",)
    personal_history = (
        dict(responses.values),
        responses.events,
        responses.review_sessions,
    )

    lifecycle.apply(
        operation,
        expected_revision=preview.workspace_revision,
        preview_fingerprint=preview.fingerprint,
    )

    moved_workspace, moved_responses = store.load()
    moved_question = next(item for item in moved_workspace.questions if item.id == question_id)
    follow = FollowThroughStore(store).load()
    assert moved_question.node_id == destination_node_id
    assert (
        dict(moved_responses.values),
        moved_responses.events,
        moved_responses.review_sessions,
    ) == personal_history
    assert any(question_id in record.linked_question_ids for record in follow.records)
    assert _all_owned_bytes(store)[3] == before_preview[3]


def test_explicit_clone_destination_has_candidate_snapshots_but_no_source_history(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    source_question_id, source_record_id, source_snapshot_id = _seed_linked_history(store)
    workspace, _responses = store.load()
    source_question = next(item for item in workspace.questions if item.id == source_question_id)
    destination_node_id = "first_project_momentum"
    destination_snapshot, _path = save_workspace_snapshot(
        store,
        node_id=destination_node_id,
        label="Private clone destination snapshot",
        created_at="2026-08-24T13:00:00Z",
    )
    operation = LifecycleOperation(
        kind=LifecycleOperationKind.CLONE_SUBTREE,
        target_id=source_question.node_id,
        changes={},
        options={"parent_id": destination_node_id, "title": "Private candidate clone"},
    )
    lifecycle = WorkspaceLifecycleService(store)
    expected_candidate = clone_workspace_subtree(
        workspace,
        node_id=source_question.node_id,
        parent_id=destination_node_id,
        title="Private candidate clone",
    )
    expected_question_ids = set(expected_candidate.preview.question_id_map.values())
    expected_measure_ids = {
        contribution.attribute_id
        for question in expected_candidate.workspace.questions
        if question.id in expected_question_ids
        for contribution in question.contributions
    }
    reused_measure_ids = set(expected_candidate.preview.reused_attribute_ids)
    before_preview = _all_owned_bytes(store)

    preview = lifecycle.preview(operation)

    assert _all_owned_bytes(store) == before_preview
    assert source_question_id not in preview.affected_question_ids
    assert set(preview.affected_question_ids) == expected_question_ids
    assert set(preview.affected_measure_ids) == expected_measure_ids
    assert expected_measure_ids
    assert reused_measure_ids <= set(preview.affected_measure_ids)
    assert source_record_id not in preview.affected_follow_through_record_ids
    assert source_snapshot_id not in preview.affected_snapshot_ids
    assert destination_snapshot.snapshot_id in preview.affected_snapshot_ids
    assert {destination_node_id, "first_project", "projects", "human"} <= set(
        preview.affected_scorecard_node_ids
    )
    assert preview.current_response_question_ids == ()
    assert preview.historical_event_count == 0
    assert preview.historical_session_count == 0
    assert preview.affected_follow_through_record_ids == ()
    assert len(preview.installed_pack_impacts) == 1
    assert preview.installed_pack_impacts[0].expected_status_after == "user-diverged"
    assert not {f"measure:{measure_id}" for measure_id in reused_measure_ids} & set(
        preview.installed_pack_impacts[0].changed_definition_ids
    )

    result = lifecycle.apply(
        operation,
        expected_revision=preview.workspace_revision,
        preview_fingerprint=preview.fingerprint,
    )

    assert result.clone is not None
    new_question_ids = set(result.clone.preview.question_id_map.values())
    new_node_ids = set(result.clone.preview.node_id_map.values())
    cloned_workspace, cloned_responses = store.load()
    follow = FollowThroughStore(store).load()
    assert new_question_ids == expected_question_ids
    assert new_node_ids
    cloned_questions = tuple(
        question for question in cloned_workspace.questions if question.id in new_question_ids
    )
    assert {
        contribution.attribute_id
        for question in cloned_questions
        for contribution in question.contributions
    } == expected_measure_ids
    assert not (new_question_ids & set(cloned_responses.values))
    assert not any(event.question_id in new_question_ids for event in cloned_responses.events)
    assert not any(
        set(session.question_ids) & new_question_ids for session in cloned_responses.review_sessions
    )
    assert not any(set(record.linked_question_ids) & new_question_ids for record in follow.records)
    assert _all_owned_bytes(store)[3] == before_preview[3]
    destination_scorecard = json.dumps(
        WorkspaceService(store).scorecard(node_id=destination_node_id), sort_keys=True
    )
    assert all(question_id in destination_scorecard for question_id in new_question_ids)
    assert all(measure_id in destination_scorecard for measure_id in expected_measure_ids)


def test_clone_reused_measures_do_not_manufacture_pack_impact(tmp_path: Path) -> None:
    store = _store(tmp_path)
    workspace, _responses = store.load()
    operation = LifecycleOperation(
        kind=LifecycleOperationKind.CLONE_SUBTREE,
        target_id="first_project",
        changes={},
        options={"parent_id": "projects", "title": "Sibling project clone"},
    )

    preview = WorkspaceLifecycleService(store).preview(operation)

    assert preview.affected_measure_ids
    assert preview.installed_pack_impacts == ()
    assert preview.changed_definition_ids == ()


def test_clone_destination_snapshot_add_remains_stale_and_byte_preserving(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    operation = LifecycleOperation(
        kind=LifecycleOperationKind.CLONE_SUBTREE,
        target_id="first_project_clarity",
        changes={},
        options={"parent_id": "first_project_momentum", "title": "Stale clone"},
    )
    lifecycle = WorkspaceLifecycleService(store)
    preview = lifecycle.preview(operation)
    save_workspace_snapshot(
        store,
        node_id="first_project_momentum",
        label="Private late clone destination snapshot",
        created_at="2026-08-24T14:00:00Z",
    )
    before_rejected_apply = _all_owned_bytes(store)

    with pytest.raises(ValueError, match="stale|match"):
        lifecycle.apply(
            operation,
            expected_revision=preview.workspace_revision,
            preview_fingerprint=preview.fingerprint,
        )

    assert _all_owned_bytes(store) == before_rejected_apply


def test_lifecycle_pack_provenance_change_at_same_revision_is_stale(
    tmp_path: Path,
) -> None:
    workspace, responses = _store(tmp_path).load()
    question_id = next(
        item.id
        for record in workspace.installed_packs
        for item in record.definition_fingerprints
        if item.kind == "question"
    )
    operation = _lifecycle_question_edit(question_id)
    preview = preview_lifecycle_operation(workspace, responses, operation)
    record = workspace.installed_packs[0]
    changed_record = replace(record, installed_at="2026-08-22T13:01:00Z")
    changed_workspace = parse_workspace(
        replace(
            workspace, installed_packs=(changed_record, *workspace.installed_packs[1:])
        ).to_dict()
    )

    with pytest.raises(ValueError, match="stale|match"):
        apply_lifecycle_operation(
            changed_workspace,
            responses,
            operation,
            expected_revision=workspace.revision,
            preview_fingerprint=preview.fingerprint,
        )
