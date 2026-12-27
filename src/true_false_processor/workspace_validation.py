from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .schema import (
    SchemaError,
    validate_workspace_document,
    validate_workspace_responses_document,
)
from .workspace_models import (
    AttributeClass,
    AttributeContribution,
    AttributeDefinition,
    ContributionRole,
    DefinitionFingerprint,
    InstalledPackRecord,
    MeaningWorkspace,
    NodeKind,
    ResponseEvent,
    ResponseEventKind,
    ResponseOrigin,
    ReviewMode,
    ReviewSession,
    ReviewSessionStatus,
    SubjectScope,
    TemporalClass,
    WorkspaceAnswer,
    WorkspaceNode,
    WorkspaceQuestion,
    WorkspaceResponses,
)

_ALLOWED_PARENTS: dict[NodeKind, set[NodeKind]] = {
    NodeKind.HUMAN: set(),
    NodeKind.DOMAIN: {NodeKind.HUMAN, NodeKind.DOMAIN},
    NodeKind.PROJECT: {NodeKind.HUMAN, NodeKind.DOMAIN},
    NodeKind.CATEGORY: {
        NodeKind.HUMAN,
        NodeKind.DOMAIN,
        NodeKind.PROJECT,
        NodeKind.CATEGORY,
    },
}

_ATTRIBUTE_CLASS_SCOPES = {
    AttributeClass.PERSONAL_DISPOSITION: SubjectScope.PERSON,
    AttributeClass.OPERATING_CAPACITY: SubjectScope.PERSON,
    AttributeClass.PROJECT_HEALTH: SubjectScope.PROJECT,
    AttributeClass.PORTFOLIO_FIT: SubjectScope.PORTFOLIO,
    AttributeClass.RELATIONSHIP_FIT: SubjectScope.RELATIONSHIP,
}


def scope_for_attribute_class(attribute_class: AttributeClass) -> SubjectScope | None:
    return _ATTRIBUTE_CLASS_SCOPES.get(attribute_class)


def required_scope_for_node(workspace: MeaningWorkspace, node_id: str) -> SubjectScope | None:
    node_by_id = {node.id: node for node in workspace.nodes}
    node = node_by_id.get(node_id)
    if node is None:
        raise ValueError(f"unknown workspace node: {node_id}")
    current = node
    while True:
        if current.kind is NodeKind.PROJECT:
            return SubjectScope.PROJECT
        if current.id == "portfolio_review":
            return SubjectScope.PORTFOLIO
        if current.id == "personal_profile":
            return SubjectScope.PERSON
        if current.parent_id is None:
            return None
        current = node_by_id[current.parent_id]


def _required_text(data: dict[str, Any], key: str, path: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise SchemaError(f"{path}.{key} must be a non-empty string")
    return value.strip()


def _optional_text(data: dict[str, Any], key: str, default: str = "") -> str:
    value = data.get(key, default)
    return str(value).strip() if value is not None else default


def _load_json(path: str | Path) -> dict[str, Any]:
    source = Path(path)
    raw = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise SchemaError(f"{source} must contain a JSON object")
    return raw


def _validate_hierarchy(
    nodes: tuple[WorkspaceNode, ...],
    human_id: str,
) -> None:
    node_by_id = {node.id: node for node in nodes}
    humans = [node for node in nodes if node.kind is NodeKind.HUMAN]
    if len(humans) != 1:
        raise SchemaError("workspace must contain exactly one human node")
    if humans[0].id != human_id:
        raise SchemaError("workspace.human_id must reference the single human node")
    if humans[0].parent_id is not None:
        raise SchemaError("human node must not have a parent")

    for node in nodes:
        if node.kind is NodeKind.HUMAN:
            continue
        if node.parent_id is None:
            raise SchemaError(f"node {node.id} must have a parent")
        parent = node_by_id.get(node.parent_id)
        if parent is None:
            raise SchemaError(f"node {node.id} references unknown parent {node.parent_id}")
        if parent.kind not in _ALLOWED_PARENTS[node.kind]:
            raise SchemaError(
                f"node {node.id} of kind {node.kind.value} cannot be a child of {parent.kind.value}"
            )

    for node in nodes:
        visited: set[str] = set()
        current = node
        while current.parent_id is not None:
            if current.id in visited:
                raise SchemaError(f"workspace hierarchy contains a cycle at node {current.id}")
            visited.add(current.id)
            current = node_by_id[current.parent_id]
        if current.id != human_id:
            raise SchemaError(f"node {node.id} is not reachable from human root {human_id}")


def parse_workspace(raw: dict[str, Any]) -> MeaningWorkspace:
    validate_workspace_document(raw)

    nodes: list[WorkspaceNode] = []
    node_ids: set[str] = set()
    for index, item in enumerate(raw["nodes"]):
        path = f"workspace.nodes[{index}]"
        node_id = _required_text(item, "id", path)
        if node_id in node_ids:
            raise SchemaError(f"duplicate workspace node id: {node_id}")
        node_ids.add(node_id)
        nodes.append(
            WorkspaceNode(
                id=node_id,
                kind=NodeKind(item["kind"]),
                title=_required_text(item, "title", path),
                parent_id=item["parent_id"],
                description=str(item["description"]),
                order=int(item["order"]),
                archived=bool(item["archived"]),
            )
        )

    human_id = _required_text(raw, "human_id", "workspace")
    parsed_nodes = tuple(sorted(nodes, key=lambda node: (node.order, node.id)))
    _validate_hierarchy(parsed_nodes, human_id)

    attributes: list[AttributeDefinition] = []
    attribute_ids: set[str] = set()
    for index, item in enumerate(raw["attributes"]):
        path = f"workspace.attributes[{index}]"
        attribute_id = _required_text(item, "id", path)
        if attribute_id in attribute_ids:
            raise SchemaError(f"duplicate workspace attribute id: {attribute_id}")
        attribute_ids.add(attribute_id)
        attributes.append(
            AttributeDefinition(
                id=attribute_id,
                title=_required_text(item, "title", path),
                group=_required_text(item, "group", path),
                description=str(item["description"]),
                order=int(item["order"]),
                concept_id=_optional_text(item, "concept_id", attribute_id) or attribute_id,
                attribute_class=AttributeClass(
                    item.get("attribute_class", AttributeClass.LEGACY_MIXED.value)
                ),
                subject_scope=SubjectScope(item.get("subject_scope", SubjectScope.LEGACY.value)),
                low_label=_optional_text(item, "low_label", "lower current signal")
                or "lower current signal",
                high_label=_optional_text(item, "high_label", "higher current signal")
                or "higher current signal",
                archived=bool(item.get("archived", False)),
            )
        )

    questions: list[WorkspaceQuestion] = []
    question_ids: set[str] = set()
    for index, item in enumerate(raw["questions"]):
        path = f"workspace.questions[{index}]"
        question_id = _required_text(item, "id", path)
        if question_id in question_ids:
            raise SchemaError(f"duplicate workspace question id: {question_id}")
        question_ids.add(question_id)
        node_id = _required_text(item, "node_id", path)
        if node_id not in node_ids:
            raise SchemaError(f"question {question_id} references unknown node {node_id}")

        contributions: list[AttributeContribution] = []
        contribution_ids: set[str] = set()
        for contribution_index, contribution in enumerate(item["contributions"]):
            contribution_path = f"{path}.contributions[{contribution_index}]"
            attribute_id = _required_text(contribution, "attribute_id", contribution_path)
            if attribute_id not in attribute_ids:
                raise SchemaError(
                    f"question {question_id} references unknown attribute {attribute_id}"
                )
            if attribute_id in contribution_ids:
                raise SchemaError(
                    f"question {question_id} contains duplicate contribution for {attribute_id}"
                )
            contribution_ids.add(attribute_id)
            contributions.append(
                AttributeContribution(
                    attribute_id=attribute_id,
                    true_points=float(contribution["true_points"]),
                    false_points=float(contribution["false_points"]),
                    role=ContributionRole(
                        contribution.get("role", ContributionRole.LEGACY_UNSPECIFIED.value)
                    ),
                    rationale=_optional_text(contribution, "rationale"),
                    true_explanation=_optional_text(contribution, "true_explanation"),
                    false_explanation=_optional_text(contribution, "false_explanation"),
                )
            )

        cadence = item.get("review_cadence_days")
        questions.append(
            WorkspaceQuestion(
                id=question_id,
                node_id=node_id,
                text=_required_text(item, "text", path),
                description=str(item["description"]),
                order=int(item["order"]),
                active=bool(item["active"]),
                tags=tuple(str(tag) for tag in item["tags"]),
                contributions=tuple(contributions),
                subject_scope=SubjectScope(item.get("subject_scope", SubjectScope.LEGACY.value)),
                temporal_class=TemporalClass(
                    item.get("temporal_class", TemporalClass.LEGACY_UNSPECIFIED.value)
                ),
                review_cadence_days=int(cadence) if cadence is not None else None,
                true_answer_text=_optional_text(item, "true_answer_text"),
                false_answer_text=_optional_text(item, "false_answer_text"),
            )
        )

    raw_installed_packs = raw.get("installed_packs", [])
    installed_packs: list[InstalledPackRecord] = []
    installation_ids: set[str] = set()
    for index, item in enumerate(raw_installed_packs):
        path = f"workspace.installed_packs[{index}]"
        installation_id = _required_text(item, "installation_id", path)
        if installation_id in installation_ids:
            raise SchemaError(f"duplicate installed-pack installation id: {installation_id}")
        installation_ids.add(installation_id)
        component_ids = tuple(str(value) for value in item["component_ids"])
        root_node_ids = tuple(str(value) for value in item["root_node_ids"])
        component_hashes = item["component_definition_hashes"]
        fingerprints: list[DefinitionFingerprint] = []
        fingerprint_ids: set[tuple[str, str]] = set()
        for fingerprint in item["definition_fingerprints"]:
            fingerprint_key = (str(fingerprint["kind"]), str(fingerprint["id"]))
            if fingerprint_key in fingerprint_ids:
                raise SchemaError(
                    "duplicate installed-pack definition fingerprint: "
                    f"{fingerprint_key[0]}:{fingerprint_key[1]}"
                )
            fingerprint_ids.add(fingerprint_key)
            fingerprints.append(
                DefinitionFingerprint(
                    kind=fingerprint_key[0],
                    id=fingerprint_key[1],
                    content_sha256=str(fingerprint["content_sha256"]),
                )
            )
        installed_packs.append(
            InstalledPackRecord(
                installation_id=installation_id,
                pack_id=_required_text(item, "pack_id", path),
                pack_version=_required_text(item, "pack_version", path),
                content_sha256=_required_text(item, "content_sha256", path),
                installed_at=_required_text(item, "installed_at", path),
                component_ids=component_ids,
                root_node_ids=root_node_ids,
                source_kind=_required_text(item, "source_kind", path),
                source_package_version=_required_text(item, "source_package_version", path),
                definition_sha256=_required_text(item, "definition_sha256", path),
                component_definition_hashes=tuple(
                    sorted((str(key), str(value)) for key, value in component_hashes.items())
                ),
                definition_fingerprints=tuple(
                    sorted(fingerprints, key=lambda value: (value.kind, value.id))
                ),
            )
        )

    known_definition_ids = {
        "node": node_ids,
        "measure": attribute_ids,
        "question": question_ids,
    }
    for record in installed_packs:
        unknown_roots = sorted(set(record.root_node_ids) - node_ids)
        if unknown_roots:
            raise SchemaError(
                "installed-pack provenance references unknown root node ids: "
                + ", ".join(unknown_roots)
            )
        for fingerprint in record.definition_fingerprints:
            if fingerprint.id not in known_definition_ids[fingerprint.kind]:
                raise SchemaError(
                    "installed-pack provenance references unknown "
                    f"{fingerprint.kind} id: {fingerprint.id}"
                )

    return MeaningWorkspace(
        id=_required_text(raw, "id", "workspace"),
        title=_required_text(raw, "title", "workspace"),
        description=str(raw["description"]),
        human_id=human_id,
        revision=int(raw["revision"]),
        created_at=str(raw["created_at"]),
        updated_at=str(raw["updated_at"]),
        nodes=parsed_nodes,
        attributes=tuple(sorted(attributes, key=lambda item: (item.order, item.id))),
        questions=tuple(sorted(questions, key=lambda item: (item.order, item.id))),
        installed_packs=tuple(
            sorted(installed_packs, key=lambda item: (item.installation_id, item.pack_id))
        ),
    )


def load_workspace(path: str | Path) -> MeaningWorkspace:
    return parse_workspace(_load_json(path))


def _expected_event_kind(
    previous: WorkspaceAnswer,
    value: WorkspaceAnswer,
) -> ResponseEventKind:
    if previous is value:
        return ResponseEventKind.REAFFIRMED
    if value is WorkspaceAnswer.UNANSWERED:
        return ResponseEventKind.CLEARED
    return ResponseEventKind.CHANGED


def parse_workspace_responses(
    raw: dict[str, Any],
    workspace: MeaningWorkspace,
) -> WorkspaceResponses:
    validate_workspace_responses_document(raw)
    if raw["workspace_id"] != workspace.id:
        raise SchemaError("responses workspace_id does not match workspace")
    revision = int(raw["revision"])
    if int(raw["workspace_revision"]) > workspace.revision:
        raise SchemaError("responses reference a future workspace revision")

    question_by_id = {question.id: question for question in workspace.questions}
    known_questions = set(question_by_id)
    node_by_id = {node.id: node for node in workspace.nodes}
    values: dict[str, WorkspaceAnswer] = {}
    for question_id, value in raw["values"].items():
        if question_id not in known_questions:
            raise SchemaError(f"responses contain unknown question id: {question_id}")
        values[question_id] = WorkspaceAnswer(value)

    raw_sessions = raw.get("review_sessions", [])
    session_ids: set[str] = set()
    for item in raw_sessions:
        session_id = str(item["id"])
        if session_id in session_ids:
            raise SchemaError(f"duplicate review session id: {session_id}")
        session_ids.add(session_id)

    if "event_history_start_revision" in raw:
        history_start = raw["event_history_start_revision"]
        event_history_start_revision = int(history_start) if history_start is not None else None
    elif "events" not in raw:
        event_history_start_revision = None
    elif raw["events"]:
        event_history_start_revision = (
            min(int(item["response_revision"]) for item in raw["events"]) - 1
        )
    else:
        event_history_start_revision = None
    if event_history_start_revision is not None and event_history_start_revision > revision:
        raise SchemaError("event history starts at a future response revision")

    events: list[ResponseEvent] = []
    event_ids: set[str] = set()
    latest_event_by_question: dict[str, ResponseEvent] = {}
    previous_event_revision = 1
    for item in raw.get("events", []):
        event_id = str(item["id"])
        if event_id in event_ids:
            raise SchemaError(f"duplicate response event id: {event_id}")
        event_ids.add(event_id)
        previous = WorkspaceAnswer(item["previous_value"])
        value = WorkspaceAnswer(item["value"])
        kind = ResponseEventKind(item["kind"])
        expected_kind = _expected_event_kind(previous, value)
        if kind is not expected_kind:
            raise SchemaError(
                f"response event {event_id} kind {kind.value} does not match "
                f"{previous.value} to {value.value}"
            )
        event_revision = int(item["response_revision"])
        if event_revision <= previous_event_revision:
            raise SchemaError("response event revisions must be strictly increasing")
        if event_revision > revision:
            raise SchemaError(f"response event {event_id} references a future response revision")
        if (
            event_history_start_revision is not None
            and event_revision <= event_history_start_revision
        ):
            raise SchemaError(
                f"response event {event_id} does not follow the event-history start revision"
            )
        previous_event_revision = event_revision
        session_id = item["session_id"]
        if session_id is not None and session_id not in session_ids:
            raise SchemaError(f"response event {event_id} references unknown session {session_id}")
        question_id = str(item["question_id"])
        earlier = latest_event_by_question.get(question_id)
        if earlier is not None and previous is not earlier.value:
            raise SchemaError(
                f"response event {event_id} previous value does not continue event {earlier.id}"
            )
        event = ResponseEvent(
            id=event_id,
            question_id=question_id,
            previous_value=previous,
            value=value,
            kind=kind,
            reviewed_at=str(item["reviewed_at"]),
            response_revision=event_revision,
            origin=ResponseOrigin(item["origin"]),
            session_id=session_id,
        )
        events.append(event)
        latest_event_by_question[question_id] = event

    for question_id, event in latest_event_by_question.items():
        if question_id not in known_questions:
            continue
        current_value = values.get(question_id, WorkspaceAnswer.UNANSWERED)
        if current_value is not event.value:
            raise SchemaError(f"current response for {question_id} does not match its latest event")

    events_by_session: dict[str, list[ResponseEvent]] = {}
    for event in events:
        if event.session_id is not None:
            events_by_session.setdefault(event.session_id, []).append(event)

    sessions: list[ReviewSession] = []
    active_count = 0
    for item in raw_sessions:
        session_id = str(item["id"])
        status = ReviewSessionStatus(item["status"])
        end_value = item["end_response_revision"]
        end_revision = int(end_value) if end_value is not None else None
        question_ids = tuple(str(value) for value in item["question_ids"])
        reviewed_ids = tuple(str(value) for value in item["reviewed_question_ids"])
        if not set(reviewed_ids) <= set(question_ids):
            raise SchemaError(
                f"review session {session_id} reviewed questions outside its captured queue"
            )
        start_revision = int(item["start_response_revision"])
        if start_revision >= revision:
            raise SchemaError(
                f"review session {session_id} must start before the current response revision"
            )
        if status is ReviewSessionStatus.ACTIVE:
            active_count += 1
            if item["completed_at"] is not None or end_revision is not None:
                raise SchemaError(
                    f"active review session {session_id} must not have completion fields"
                )
            unknown = set(question_ids) - known_questions
            if unknown:
                raise SchemaError(
                    f"active review session {session_id} references unknown questions: "
                    + ", ".join(sorted(unknown))
                )
            if not question_ids:
                raise SchemaError(f"active review session {session_id} has an empty queue")
            selected_node = node_by_id.get(str(item["node_id"]))
            if selected_node is None or selected_node.archived:
                raise SchemaError(
                    f"active review session {session_id} references an unavailable scope"
                )
            selected_ids = {selected_node.id}
            changed = True
            while changed:
                changed = False
                for node in workspace.nodes:
                    if node.parent_id in selected_ids and node.id not in selected_ids:
                        selected_ids.add(node.id)
                        changed = True
            invalid_queue = sorted(
                question_id
                for question_id in question_ids
                if not question_by_id[question_id].active
                or node_by_id[question_by_id[question_id].node_id].archived
                or question_by_id[question_id].node_id not in selected_ids
            )
            if invalid_queue:
                raise SchemaError(
                    f"active review session {session_id} contains unavailable questions: "
                    + ", ".join(invalid_queue)
                )
            path: list[str] = []
            current_node = selected_node
            while True:
                path.append(current_node.title)
                if current_node.parent_id is None:
                    break
                current_node = node_by_id[current_node.parent_id]
            expected_path = tuple(reversed(path))
            if tuple(str(value) for value in item["node_path"]) != expected_path:
                raise SchemaError(
                    f"active review session {session_id} node_path does not match its scope"
                )
        else:
            if item["completed_at"] is None or end_revision is None:
                raise SchemaError(
                    f"closed review session {session_id} requires completion timestamp and revision"
                )
            if end_revision > revision:
                raise SchemaError(f"review session {session_id} ends at a future response revision")
            if end_revision <= start_revision:
                raise SchemaError(f"review session {session_id} must end after its start revision")
        session_events = events_by_session.get(session_id, [])
        for event in session_events:
            if event.response_revision <= start_revision:
                raise SchemaError(f"response event {event.id} predates review session {session_id}")
            if (
                status is not ReviewSessionStatus.ACTIVE
                and end_revision is not None
                and event.response_revision > end_revision
            ):
                raise SchemaError(
                    f"response event {event.id} follows closed review session {session_id}"
                )
        event_reviewed_ids = tuple(dict.fromkeys(event.question_id for event in session_events))
        if tuple(reviewed_ids) != event_reviewed_ids:
            raise SchemaError(
                f"review session {session_id} reviewed_question_ids do not match its event history"
            )
        counts = {
            ResponseEventKind.CHANGED: sum(
                event.kind is ResponseEventKind.CHANGED for event in session_events
            ),
            ResponseEventKind.REAFFIRMED: sum(
                event.kind is ResponseEventKind.REAFFIRMED for event in session_events
            ),
            ResponseEventKind.CLEARED: sum(
                event.kind is ResponseEventKind.CLEARED for event in session_events
            ),
        }
        if int(item["changed_count"]) != counts[ResponseEventKind.CHANGED]:
            raise SchemaError(f"review session {session_id} changed_count is inconsistent")
        if int(item["reaffirmed_count"]) != counts[ResponseEventKind.REAFFIRMED]:
            raise SchemaError(f"review session {session_id} reaffirmed_count is inconsistent")
        if int(item["cleared_count"]) != counts[ResponseEventKind.CLEARED]:
            raise SchemaError(f"review session {session_id} cleared_count is inconsistent")
        if status is ReviewSessionStatus.ACTIVE:
            unanswered_count = sum(
                values.get(question_id, WorkspaceAnswer.UNANSWERED) is WorkspaceAnswer.UNANSWERED
                for question_id in question_ids
            )
            if int(item["unanswered_count"]) != unanswered_count:
                raise SchemaError(f"review session {session_id} unanswered_count is inconsistent")
        sessions.append(
            ReviewSession(
                id=session_id,
                node_id=str(item["node_id"]),
                node_path=tuple(str(value) for value in item["node_path"]),
                mode=ReviewMode(item["mode"]),
                question_ids=question_ids,
                started_at=str(item["started_at"]),
                start_response_revision=int(item["start_response_revision"]),
                status=status,
                completed_at=item["completed_at"],
                end_response_revision=item["end_response_revision"],
                reviewed_question_ids=reviewed_ids,
                changed_count=int(item["changed_count"]),
                reaffirmed_count=int(item["reaffirmed_count"]),
                cleared_count=int(item["cleared_count"]),
                unanswered_count=int(item["unanswered_count"]),
            )
        )
    if active_count > 1:
        raise SchemaError("responses may contain only one active review session")

    return WorkspaceResponses(
        workspace_id=workspace.id,
        workspace_revision=int(raw["workspace_revision"]),
        revision=revision,
        updated_at=str(raw["updated_at"]),
        values=values,
        events=tuple(events),
        review_sessions=tuple(sessions),
        event_history_start_revision=event_history_start_revision,
    )


def load_workspace_responses(
    path: str | Path,
    workspace: MeaningWorkspace,
) -> WorkspaceResponses:
    return parse_workspace_responses(_load_json(path), workspace)
