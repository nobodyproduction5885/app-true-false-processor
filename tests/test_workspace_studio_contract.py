from __future__ import annotations

from copy import deepcopy
from importlib import import_module

import pytest

from true_false_processor.workspace_defaults import default_responses, default_workspace
from true_false_processor.workspace_models import NodeKind


def _studio_module():
    return import_module("true_false_processor.workspace_studio")


def _project_parent_id() -> str:
    workspace = default_workspace()
    return next(node.id for node in workspace.nodes if node.id == "projects")


def _project_node_id() -> str:
    workspace = default_workspace()
    return next(node.id for node in workspace.nodes if node.kind is NodeKind.PROJECT)


def _project_child_id() -> str:
    workspace = default_workspace()
    project_id = _project_node_id()
    return next(node.id for node in workspace.nodes if node.parent_id == project_id)


def _valid_question_operation(studio, workspace):
    measure = next(
        item
        for item in workspace.attributes
        if item.subject_scope.value == "project" and not item.archived
    )
    return studio.StudioOperation(
        kind=studio.StudioOperationKind.CREATE_QUESTION,
        target_ids=(),
        payload={
            "id": "strict_studio_question",
            "node_id": _project_child_id(),
            "text": "Strict Studio inputs remain explicit.",
            "description": "",
            "order": 901,
            "active": True,
            "tags": ["studio"],
            "subject_scope": "project",
            "temporal_class": "current_state",
            "review_cadence_days": 30,
            "true_answer_text": "Yes",
            "false_answer_text": "No",
            "contributions": [
                {
                    "attribute_id": measure.id,
                    "true_points": 1,
                    "false_points": -1,
                    "role": "primary",
                    "rationale": "Explicit contract evidence.",
                    "true_explanation": "Supports the measure.",
                    "false_explanation": "Constrains the measure.",
                }
            ],
        },
        options={},
    )


def test_studio_operation_and_severity_contract_is_narrow() -> None:
    studio = _studio_module()

    assert {item.value for item in studio.StudioOperationKind} == {
        "create_node",
        "create_measure",
        "create_question",
        "bulk_questions_move",
        "bulk_questions_active",
        "bulk_questions_tags",
        "duplicate_questions",
    }
    assert {item.value for item in studio.StudioSeverity} == {"error", "warning", "info"}
    assert studio.STUDIO_OPERATION_VERSION == "1.0"


def test_create_node_preview_is_pure_and_apply_is_explicit() -> None:
    studio = _studio_module()
    workspace = default_workspace()
    responses = default_responses(workspace)
    before = deepcopy(workspace.to_dict())
    operation = studio.StudioOperation(
        kind=studio.StudioOperationKind.CREATE_NODE,
        target_ids=(),
        payload={
            "id": "studio_project",
            "kind": "project",
            "title": "Studio Project",
            "description": "Created only after preview and apply.",
            "parent_id": _project_parent_id(),
            "order": 90,
        },
        options={},
    )

    preview = studio.preview_studio_operation(workspace, responses, operation)

    assert workspace.to_dict() == before
    assert preview.workspace_id == workspace.id
    assert preview.workspace_revision == workspace.revision
    assert preview.operation == operation
    assert preview.fingerprint
    assert preview.hypothetical is True
    assert "studio_project" in preview.created_node_ids

    result = studio.apply_studio_operation(
        workspace,
        responses,
        operation,
        expected_revision=workspace.revision,
        preview_fingerprint=preview.fingerprint,
    )

    created = next(node for node in result.workspace.nodes if node.id == "studio_project")
    assert created.kind is NodeKind.PROJECT
    assert created.parent_id == _project_parent_id()
    assert result.preview.fingerprint == preview.fingerprint


def test_create_node_without_id_uses_exact_collision_bound_candidate() -> None:
    studio = _studio_module()
    workspace = default_workspace()
    responses = default_responses(workspace)
    operation = studio.StudioOperation(
        kind=studio.StudioOperationKind.CREATE_NODE,
        target_ids=(),
        payload={
            "kind": "project",
            "title": "Northstar Documentation",
            "description": "Synthetic automatic-ID evidence.",
            "parent_id": _project_parent_id(),
            "order": 91,
        },
        options={},
    )

    preview = studio.preview_studio_operation(workspace, responses, operation)

    assert preview.created_node_ids == ("northstar_documentation",)
    assert preview.id_mode == "automatic"
    assert preview.to_dict()["operation"]["id_mode"] == "automatic"
    first = studio.apply_studio_operation(
        workspace,
        responses,
        operation,
        expected_revision=workspace.revision,
        preview_fingerprint=preview.fingerprint,
    )
    assert any(item.id == "northstar_documentation" for item in first.workspace.nodes)

    collision_preview = studio.preview_studio_operation(first.workspace, responses, operation)
    assert collision_preview.created_node_ids == ("northstar_documentation_2",)
    assert collision_preview.fingerprint != preview.fingerprint


def test_create_operations_generate_in_separate_definition_namespaces() -> None:
    studio = _studio_module()
    workspace = default_workspace()
    responses = default_responses(workspace)
    shared_title = "Shared Synthetic Signal"
    node_operation = studio.StudioOperation(
        studio.StudioOperationKind.CREATE_NODE,
        (),
        {
            "kind": "category",
            "title": shared_title,
            "description": "",
            "parent_id": _project_node_id(),
            "order": 92,
        },
        {},
    )
    measure_operation = studio.StudioOperation(
        studio.StudioOperationKind.CREATE_MEASURE,
        (),
        {
            "title": shared_title,
            "description": "",
            "concept_id": "shared_synthetic_signal",
            "group": "Synthetic",
            "order": 92,
            "attribute_class": "project_health",
            "subject_scope": "project",
            "low_label": "lower signal",
            "high_label": "higher signal",
        },
        {},
    )
    question_operation = _valid_question_operation(studio, workspace)
    question_operation = studio.StudioOperation(
        question_operation.kind,
        question_operation.target_ids,
        {**question_operation.payload, "id": "", "text": shared_title},
        {},
    )

    assert studio.preview_studio_operation(
        workspace, responses, node_operation
    ).created_node_ids == ("shared_synthetic_signal",)
    assert studio.preview_studio_operation(
        workspace, responses, measure_operation
    ).created_measure_ids == ("shared_synthetic_signal",)
    assert studio.preview_studio_operation(
        workspace, responses, question_operation
    ).created_question_ids == ("shared_synthetic_signal",)


def test_manual_create_id_is_exact_and_non_ascii_source_uses_safe_fallback() -> None:
    studio = _studio_module()
    workspace = default_workspace()
    responses = default_responses(workspace)
    manual = studio.StudioOperation(
        studio.StudioOperationKind.CREATE_NODE,
        (),
        {
            "id": "manual_northstar",
            "kind": "category",
            "title": "Northstar",
            "description": "",
            "parent_id": _project_node_id(),
            "order": 93,
        },
        {},
    )
    fallback = studio.StudioOperation(
        studio.StudioOperationKind.CREATE_NODE,
        (),
        {
            "kind": "category",
            "title": "— / —",
            "description": "",
            "parent_id": _project_node_id(),
            "order": 94,
        },
        {},
    )

    manual_preview = studio.preview_studio_operation(workspace, responses, manual)
    fallback_preview = studio.preview_studio_operation(workspace, responses, fallback)

    assert manual_preview.created_node_ids == ("manual_northstar",)
    assert manual_preview.id_mode == "manual"
    assert fallback_preview.created_node_ids == ("node",)
    assert fallback_preview.id_mode == "automatic"


def test_create_measure_exposes_complete_scoped_contract() -> None:
    studio = _studio_module()
    workspace = default_workspace()
    responses = default_responses(workspace)
    operation = studio.StudioOperation(
        kind=studio.StudioOperationKind.CREATE_MEASURE,
        target_ids=(),
        payload={
            "id": "studio_project_signal",
            "title": "Studio Project Signal",
            "description": "A transparent project-health measure authored in Studio.",
            "concept_id": "studio_signal",
            "group": "Studio",
            "order": 900,
            "attribute_class": "project_health",
            "subject_scope": "project",
            "low_label": "lower current studio signal",
            "high_label": "higher current studio signal",
        },
        options={},
    )

    preview = studio.preview_studio_operation(workspace, responses, operation)
    result = studio.apply_studio_operation(
        workspace,
        responses,
        operation,
        expected_revision=workspace.revision,
        preview_fingerprint=preview.fingerprint,
    )

    measure = next(
        item for item in result.workspace.attributes if item.id == "studio_project_signal"
    )
    assert measure.concept_id == "studio_signal"
    assert measure.attribute_class.value == "project_health"
    assert measure.subject_scope.value == "project"
    assert measure.low_label == "lower current studio signal"
    assert measure.high_label == "higher current studio signal"


def test_create_question_supports_multiple_explicit_contributions() -> None:
    studio = _studio_module()
    workspace = default_workspace()
    responses = default_responses(workspace)
    project_measures = [
        item
        for item in workspace.attributes
        if item.subject_scope.value == "project" and not item.archived
    ]
    primary, secondary = project_measures[:2]
    operation = studio.StudioOperation(
        kind=studio.StudioOperationKind.CREATE_QUESTION,
        target_ids=(),
        payload={
            "id": "studio_question",
            "node_id": _project_child_id(),
            "text": "The Studio-authored next step is explicit and reviewable.",
            "description": "Full contribution-contract acceptance question.",
            "order": 900,
            "active": True,
            "tags": ["studio", "acceptance"],
            "subject_scope": "project",
            "temporal_class": "current_state",
            "review_cadence_days": 30,
            "true_answer_text": "Yes, it is explicit",
            "false_answer_text": "No, it remains unclear",
            "contributions": [
                {
                    "attribute_id": primary.id,
                    "true_points": 2,
                    "false_points": -2,
                    "role": "primary",
                    "rationale": "Direct configured evidence for the primary project measure.",
                    "true_explanation": "A True answer supports the primary signal.",
                    "false_explanation": "A False answer constrains the primary signal.",
                },
                {
                    "attribute_id": secondary.id,
                    "true_points": 1,
                    "false_points": -1,
                    "role": "secondary",
                    "rationale": "A limited cross-loading affects the secondary project measure.",
                    "true_explanation": "A True answer modestly supports the secondary signal.",
                    "false_explanation": "A False answer modestly constrains the secondary signal.",
                },
            ],
        },
        options={},
    )

    preview = studio.preview_studio_operation(workspace, responses, operation)
    assert preview.hypothetical is True
    assert preview.diagnostics
    result = studio.apply_studio_operation(
        workspace,
        responses,
        operation,
        expected_revision=workspace.revision,
        preview_fingerprint=preview.fingerprint,
    )

    question = next(item for item in result.workspace.questions if item.id == "studio_question")
    assert question.review_cadence_days == 30
    assert question.true_answer_text == "Yes, it is explicit"
    assert question.false_answer_text == "No, it remains unclear"
    assert [item.role.value for item in question.contributions] == ["primary", "secondary"]
    assert [item.true_points for item in question.contributions] == [2, 1]
    assert [item.false_points for item in question.contributions] == [-2, -1]


def test_preview_fingerprint_rejects_workspace_or_response_drift() -> None:
    studio = _studio_module()
    workspace = default_workspace()
    responses = default_responses(workspace)
    operation = studio.StudioOperation(
        kind=studio.StudioOperationKind.CREATE_NODE,
        target_ids=(),
        payload={
            "id": "stale_studio_category",
            "kind": "category",
            "title": "Stale Studio Category",
            "parent_id": _project_node_id(),
            "description": "",
            "order": 900,
        },
        options={},
    )
    preview = studio.preview_studio_operation(workspace, responses, operation)
    drifted_responses = type(responses)(
        **{
            **responses.__dict__,
            "revision": responses.revision + 1,
        }
    )

    with pytest.raises(studio.StudioConflictError, match="stale|fingerprint|revision"):
        studio.apply_studio_operation(
            workspace,
            drifted_responses,
            operation,
            expected_revision=workspace.revision,
            preview_fingerprint=preview.fingerprint,
        )


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("id", 7, "non-empty string"),
        ("id", "../question", "path-free structured identifier"),
        ("text", False, "non-empty string"),
        ("node_id", "first/project", "path-free structured identifier"),
        ("active", "false", "boolean"),
        ("tags", False, "array"),
        ("tags", ["studio", 7], "only strings"),
        ("order", 2.5, "integer"),
        ("review_cadence_days", "30", "integer"),
    ],
)
def test_question_creation_rejects_broad_typed_input_coercion(
    field: str,
    value: object,
    message: str,
) -> None:
    studio = _studio_module()
    workspace = default_workspace()
    responses = default_responses(workspace)
    operation = _valid_question_operation(studio, workspace)
    payload = deepcopy(operation.payload)
    payload[field] = value
    invalid = studio.StudioOperation(
        kind=operation.kind,
        target_ids=operation.target_ids,
        payload=payload,
        options=operation.options,
    )

    with pytest.raises(ValueError, match=message):
        studio.preview_studio_operation(workspace, responses, invalid)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("true_points", True, "finite number"),
        ("false_points", float("inf"), "finite number"),
        ("true_points", "1", "finite number"),
    ],
)
def test_question_creation_requires_finite_non_boolean_contribution_points(
    field: str,
    value: object,
    message: str,
) -> None:
    studio = _studio_module()
    workspace = default_workspace()
    responses = default_responses(workspace)
    operation = _valid_question_operation(studio, workspace)
    payload = deepcopy(operation.payload)
    payload["contributions"][0][field] = value
    invalid = studio.StudioOperation(operation.kind, (), payload, {})

    with pytest.raises(ValueError, match=message):
        studio.preview_studio_operation(workspace, responses, invalid)


def test_question_creation_reports_missing_and_duplicate_contribution_fields() -> None:
    studio = _studio_module()
    workspace = default_workspace()
    responses = default_responses(workspace)
    operation = _valid_question_operation(studio, workspace)
    missing_payload = deepcopy(operation.payload)
    del missing_payload["contributions"][0]["true_points"]

    with pytest.raises(ValueError, match="contribution true_points is required"):
        studio.preview_studio_operation(
            workspace,
            responses,
            studio.StudioOperation(operation.kind, (), missing_payload, {}),
        )

    duplicate_payload = deepcopy(operation.payload)
    duplicate_payload["contributions"].append(deepcopy(duplicate_payload["contributions"][0]))
    with pytest.raises(ValueError, match="same measure more than once"):
        studio.preview_studio_operation(
            workspace,
            responses,
            studio.StudioOperation(operation.kind, (), duplicate_payload, {}),
        )


def test_question_creation_rejects_archived_and_scope_incompatible_targets() -> None:
    studio = _studio_module()
    workspace = default_workspace()
    responses = default_responses(workspace)
    operation = _valid_question_operation(studio, workspace)
    target_id = operation.payload["contributions"][0]["attribute_id"]
    archived = type(workspace)(
        **{
            **workspace.__dict__,
            "attributes": tuple(
                type(item)(**{**item.__dict__, "archived": True}) if item.id == target_id else item
                for item in workspace.attributes
            ),
        }
    )

    with pytest.raises(ValueError, match="archived scoped measure"):
        studio.preview_studio_operation(archived, default_responses(archived), operation)

    mismatched_payload = deepcopy(operation.payload)
    mismatched_payload["subject_scope"] = "person"
    with pytest.raises(ValueError, match="destination node|scope"):
        studio.preview_studio_operation(
            workspace,
            responses,
            studio.StudioOperation(operation.kind, (), mismatched_payload, {}),
        )


def test_studio_rejects_illegal_hierarchy_and_duplicate_bulk_targets() -> None:
    studio = _studio_module()
    workspace = default_workspace()
    responses = default_responses(workspace)
    illegal_node = studio.StudioOperation(
        kind=studio.StudioOperationKind.CREATE_NODE,
        target_ids=(),
        payload={
            "id": "nested_project",
            "kind": "project",
            "title": "Nested Project",
            "parent_id": _project_node_id(),
            "description": "",
            "order": 902,
        },
        options={},
    )
    with pytest.raises(ValueError, match="cannot be a child"):
        studio.preview_studio_operation(workspace, responses, illegal_node)

    question_id = workspace.questions[0].id
    duplicate_targets = studio.StudioOperation(
        kind=studio.StudioOperationKind.BULK_QUESTIONS_ACTIVE,
        target_ids=(question_id, question_id),
        payload={"active": False},
        options={},
    )
    with pytest.raises(ValueError, match="must not contain duplicates"):
        studio.preview_studio_operation(workspace, responses, duplicate_targets)


def test_studio_rejects_unknown_payload_and_option_fields() -> None:
    studio = _studio_module()
    workspace = default_workspace()
    responses = default_responses(workspace)
    operation = _valid_question_operation(studio, workspace)
    typo_payload = {**operation.payload, "subject_scpoe": "project"}

    with pytest.raises(ValueError, match="payload contains unsupported fields"):
        studio.preview_studio_operation(
            workspace,
            responses,
            studio.StudioOperation(operation.kind, (), typo_payload, {}),
        )
    with pytest.raises(ValueError, match="options contains unsupported fields"):
        studio.preview_studio_operation(
            workspace,
            responses,
            studio.StudioOperation(operation.kind, (), operation.payload, {"future": True}),
        )


def test_bulk_preview_reports_existing_history_and_scope_impact() -> None:
    studio = _studio_module()
    workspace = default_workspace()
    responses = default_responses(workspace)
    question = workspace.questions[0]
    operation = studio.StudioOperation(
        kind=studio.StudioOperationKind.BULK_QUESTIONS_TAGS,
        target_ids=(question.id,),
        payload={"add": ["impact"], "remove": []},
        options={},
    )

    preview = studio.preview_studio_operation(workspace, responses, operation)
    document = preview.to_dict()

    current_answer = responses.values.get(question.id)
    expected_answered = (
        [question.id] if current_answer is not None and current_answer.value != "unanswered" else []
    )
    assert document["current_answered_question_ids"] == expected_answered
    assert document["historical_event_count"] == sum(
        event.question_id == question.id for event in responses.events
    )
    assert document["historical_session_count"] == sum(
        question.id in session.question_ids for session in responses.review_sessions
    )
    assert question.node_id in document["affected_scorecard_node_ids"]
    assert document["backup_recommended"] is True
    assert document["reversible_by_restore"] is False


@pytest.mark.parametrize("active", [False, True])
def test_bulk_question_archive_and_restore_are_reversible(active: bool) -> None:
    studio = _studio_module()
    workspace = default_workspace()
    responses = default_responses(workspace)
    question = workspace.questions[0]
    operation = studio.StudioOperation(
        kind=studio.StudioOperationKind.BULK_QUESTIONS_ACTIVE,
        target_ids=(question.id,),
        payload={"active": active},
        options={},
    )

    preview = studio.preview_studio_operation(workspace, responses, operation)

    assert preview.reversible_by_restore is True
    assert preview.to_dict()["reversible_by_restore"] is True


def test_bulk_move_preserves_question_identity_and_history_contract() -> None:
    studio = _studio_module()
    workspace = default_workspace()
    responses = default_responses(workspace)
    project_id = _project_node_id()
    child_ids = [node.id for node in workspace.nodes if node.parent_id == project_id]
    source = child_ids[0]
    destination = child_ids[1]
    source_questions = [question for question in workspace.questions if question.node_id == source]
    selected = tuple(question.id for question in source_questions[:2])
    operation = studio.StudioOperation(
        kind=studio.StudioOperationKind.BULK_QUESTIONS_MOVE,
        target_ids=selected,
        payload={"node_id": destination},
        options={},
    )

    preview = studio.preview_studio_operation(workspace, responses, operation)
    result = studio.apply_studio_operation(
        workspace,
        responses,
        operation,
        expected_revision=workspace.revision,
        preview_fingerprint=preview.fingerprint,
    )

    moved = {item.id: item for item in result.workspace.questions if item.id in selected}
    assert set(moved) == set(selected)
    assert all(item.node_id == destination for item in moved.values())
    assert set(responses.values) <= {item.id for item in result.workspace.questions}


def test_duplicate_questions_create_new_ids_without_response_copy() -> None:
    studio = _studio_module()
    workspace = default_workspace()
    responses = default_responses(workspace)
    source_question = workspace.questions[0]
    operation = studio.StudioOperation(
        kind=studio.StudioOperationKind.DUPLICATE_QUESTIONS,
        target_ids=(source_question.id,),
        payload={
            "node_id": source_question.node_id,
            "id_map": {source_question.id: "studio_duplicate_question"},
        },
        options={},
    )

    preview = studio.preview_studio_operation(workspace, responses, operation)
    result = studio.apply_studio_operation(
        workspace,
        responses,
        operation,
        expected_revision=workspace.revision,
        preview_fingerprint=preview.fingerprint,
    )

    duplicate = next(
        item for item in result.workspace.questions if item.id == "studio_duplicate_question"
    )
    assert duplicate.text == source_question.text
    assert duplicate.id != source_question.id
    assert "studio_duplicate_question" not in responses.values


def test_diagnostics_are_structural_not_psychometric_claims() -> None:
    studio = _studio_module()
    workspace = default_workspace()

    report = studio.audit_studio_workspace(workspace)
    document = report.to_dict()

    assert document["audit_version"] == "1.0"
    assert document["psychometric_validation"] is False
    assert document["scientific_validity"] is False
    assert document["population_norms"] is False
    assert all(item.severity in set(studio.StudioSeverity) for item in report.diagnostics)
