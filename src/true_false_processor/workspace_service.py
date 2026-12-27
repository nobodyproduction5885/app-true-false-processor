from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC
from typing import Any
from uuid import uuid4

from .models import utc_now
from .workspace_defaults import project_template_components
from .workspace_models import (
    AttributeClass,
    AttributeContribution,
    AttributeDefinition,
    ContributionRole,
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
from .workspace_review import (
    active_review_session,
    build_question_review_states,
    parse_timestamp,
    queue_question_ids,
    response_history,
    summarize_review_states,
)
from .workspace_scoring import build_workspace_scorecard, node_path
from .workspace_store import WorkspaceStore
from .workspace_validation import (
    parse_workspace,
    required_scope_for_node,
    scope_for_attribute_class,
)

_ID_PATTERN = re.compile(r"[^a-z0-9]+")


def _slug(value: str, *, maximum: int = 48) -> str:
    slug = _ID_PATTERN.sub("_", value.strip().lower()).strip("_")
    return slug[:maximum] or "item"


def _unique_id(base: str, existing: set[str], *, maximum: int = 64) -> str:
    candidate = base[:maximum].rstrip("_")
    suffix = 2
    while candidate in existing:
        rendered_suffix = f"_{suffix}"
        candidate = f"{base[: maximum - len(rendered_suffix)].rstrip('_')}{rendered_suffix}"
        suffix += 1
    return candidate


def _default_attribute_class(scope: SubjectScope) -> AttributeClass:
    if scope is SubjectScope.PERSON:
        return AttributeClass.OPERATING_CAPACITY
    if scope is SubjectScope.PROJECT:
        return AttributeClass.PROJECT_HEALTH
    if scope is SubjectScope.PORTFOLIO:
        return AttributeClass.PORTFOLIO_FIT
    if scope is SubjectScope.RELATIONSHIP:
        return AttributeClass.RELATIONSHIP_FIT
    return AttributeClass.LEGACY_MIXED


def _compact_timestamp(value: str) -> str:
    parsed = parse_timestamp(value).astimezone(UTC)
    return parsed.strftime("%Y%m%dt%H%M%S%fZ").casefold()


def _event_id(reviewed_at: str, question_id: str) -> str:
    return (
        f"evt_{_compact_timestamp(reviewed_at)}_{_slug(question_id, maximum=24)}_{uuid4().hex[:8]}"
    )


def _session_id(started_at: str) -> str:
    return f"review_{_compact_timestamp(started_at)}_{uuid4().hex[:8]}"


def _event_kind(previous: WorkspaceAnswer, value: WorkspaceAnswer) -> ResponseEventKind:
    if previous is value:
        return ResponseEventKind.REAFFIRMED
    if value is WorkspaceAnswer.UNANSWERED:
        return ResponseEventKind.CLEARED
    return ResponseEventKind.CHANGED


def _review_status_payload(
    workspace: MeaningWorkspace,
    responses: WorkspaceResponses,
    *,
    node_id: str | None,
    as_of: str,
    include_inactive: bool,
) -> dict[str, Any]:
    states = build_question_review_states(
        workspace,
        responses,
        node_id=node_id,
        as_of=as_of,
        include_inactive=include_inactive,
    )
    summary = summarize_review_states(states)
    return {
        "as_of": as_of,
        "node_id": node_id or workspace.human_id,
        "summary": summary.to_dict(),
        "questions": [item.to_dict() for item in states],
    }


class WorkspaceService:
    def __init__(self, store: WorkspaceStore) -> None:
        self.store = store

    def snapshot(self, *, node_id: str | None = None) -> dict[str, Any]:
        workspace, responses = self.store.load()
        moment = utc_now()
        scorecard = build_workspace_scorecard(
            workspace,
            responses,
            node_id=node_id,
            generated_at=moment,
        )
        active_session = active_review_session(responses)
        return {
            "workspace": workspace.to_dict(),
            "responses": responses.to_dict(),
            "scorecard": scorecard.to_dict(),
            "review": _review_status_payload(
                workspace,
                responses,
                node_id=node_id,
                as_of=moment,
                include_inactive=False,
            ),
            "active_review_session": active_session.to_dict() if active_session else None,
        }

    def review_status(
        self,
        *,
        node_id: str | None = None,
        as_of: str | None = None,
        include_inactive: bool = False,
    ) -> dict[str, Any]:
        workspace, responses = self.store.load()
        moment = as_of if as_of is not None else utc_now()
        return _review_status_payload(
            workspace,
            responses,
            node_id=node_id,
            as_of=moment,
            include_inactive=include_inactive,
        )

    def response_history(
        self,
        *,
        question_id: str | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        workspace, responses = self.store.load()
        if question_id is not None and question_id not in {
            question.id for question in workspace.questions
        }:
            historical_ids = {event.question_id for event in responses.events}
            if question_id not in historical_ids:
                raise ValueError(f"unknown workspace question: {question_id}")
        if session_id is not None and session_id not in {
            session.id for session in responses.review_sessions
        }:
            raise ValueError(f"unknown review session: {session_id}")
        events = response_history(
            responses,
            question_id=question_id,
            session_id=session_id,
        )
        return {
            "question_id": question_id,
            "session_id": session_id,
            "event_history_available": responses.event_history_start_revision is not None,
            "event_history_start_revision": responses.event_history_start_revision,
            "event_count": len(events),
            "events": [event.to_dict() for event in events],
        }

    def review_sessions(self) -> dict[str, Any]:
        _workspace, responses = self.store.load()
        active_session = active_review_session(responses)
        return {
            "active_session_id": active_session.id if active_session else None,
            "sessions": [session.to_dict() for session in reversed(responses.review_sessions)],
        }

    def set_response(
        self,
        *,
        question_id: str,
        value: str,
        expected_revision: int,
        session_id: str | None = None,
        origin: str = ResponseOrigin.API.value,
        reviewed_at: str | None = None,
    ) -> WorkspaceResponses:
        with self.store._mutation_reservation() as (workspace, responses):
            return self._set_response_reserved(
                workspace,
                responses,
                question_id=question_id,
                value=value,
                expected_revision=expected_revision,
                session_id=session_id,
                origin=origin,
                reviewed_at=reviewed_at,
            )

    def _set_response_reserved(
        self,
        workspace: MeaningWorkspace,
        responses: WorkspaceResponses,
        *,
        question_id: str,
        value: str,
        expected_revision: int,
        session_id: str | None,
        origin: str,
        reviewed_at: str | None,
    ) -> WorkspaceResponses:
        question_by_id = {question.id: question for question in workspace.questions}
        question = question_by_id.get(question_id)
        if question is None:
            raise ValueError(f"unknown workspace question: {question_id}")
        if not question.active:
            raise ValueError(f"inactive workspace question cannot be answered: {question_id}")
        node = next(node for node in workspace.nodes if node.id == question.node_id)
        if node.archived:
            raise ValueError(f"archived workspace question cannot be answered: {question_id}")

        session: ReviewSession | None = None
        if session_id is not None:
            session = next(
                (item for item in responses.review_sessions if item.id == session_id),
                None,
            )
            if session is None:
                raise ValueError(f"unknown review session: {session_id}")
            if session.status is not ReviewSessionStatus.ACTIVE:
                raise ValueError(f"review session is not active: {session_id}")
            if question_id not in session.question_ids:
                raise ValueError(
                    f"question {question_id} is not part of review session {session_id}"
                )

        answer = WorkspaceAnswer(value)
        previous = responses.values.get(question_id, WorkspaceAnswer.UNANSWERED)
        moment = reviewed_at if reviewed_at is not None else utc_now()
        parse_timestamp(moment)
        next_revision = responses.revision + 1
        event = ResponseEvent(
            id=_event_id(moment, question_id),
            question_id=question_id,
            previous_value=previous,
            value=answer,
            kind=_event_kind(previous, answer),
            reviewed_at=moment,
            response_revision=next_revision,
            origin=ResponseOrigin(origin),
            session_id=session_id,
        )
        values = dict(responses.values)
        values[question_id] = answer
        sessions = list(responses.review_sessions)
        if session is not None:
            index = sessions.index(session)
            reviewed = tuple(dict.fromkeys(session.reviewed_question_ids + (question_id,)))
            sessions[index] = replace(
                session,
                reviewed_question_ids=reviewed,
                changed_count=session.changed_count + int(event.kind is ResponseEventKind.CHANGED),
                reaffirmed_count=session.reaffirmed_count
                + int(event.kind is ResponseEventKind.REAFFIRMED),
                cleared_count=session.cleared_count + int(event.kind is ResponseEventKind.CLEARED),
                unanswered_count=sum(
                    values.get(item, WorkspaceAnswer.UNANSWERED) is WorkspaceAnswer.UNANSWERED
                    for item in session.question_ids
                ),
            )
        else:
            active_session = active_review_session(responses)
            if active_session is not None and question_id in active_session.question_ids:
                index = sessions.index(active_session)
                sessions[index] = replace(
                    active_session,
                    unanswered_count=sum(
                        values.get(item, WorkspaceAnswer.UNANSWERED) is WorkspaceAnswer.UNANSWERED
                        for item in active_session.question_ids
                    ),
                )
        history_start = responses.event_history_start_revision
        if history_start is None:
            history_start = responses.revision
        candidate = replace(
            responses,
            values=values,
            events=responses.events + (event,),
            review_sessions=tuple(sessions),
            event_history_start_revision=history_start,
        )
        return self.store._save_responses_reserved(
            candidate,
            expected_revision=expected_revision,
        )

    def start_review(
        self,
        *,
        node_id: str | None,
        mode: str,
        expected_revision: int,
        as_of: str | None = None,
    ) -> ReviewSession:
        with self.store._mutation_reservation() as (workspace, responses):
            return self._start_review_reserved(
                workspace,
                responses,
                node_id=node_id,
                mode=mode,
                expected_revision=expected_revision,
                as_of=as_of,
            )

    def _start_review_reserved(
        self,
        workspace: MeaningWorkspace,
        responses: WorkspaceResponses,
        *,
        node_id: str | None,
        mode: str,
        expected_revision: int,
        as_of: str | None,
    ) -> ReviewSession:
        if active_review_session(responses) is not None:
            raise ValueError("an active review session already exists")
        selected_node = node_id or workspace.human_id
        moment = as_of if as_of is not None else utc_now()
        parse_timestamp(moment)
        states = build_question_review_states(
            workspace,
            responses,
            node_id=selected_node,
            as_of=moment,
        )
        resolved_mode = ReviewMode(mode)
        question_ids = queue_question_ids(states, resolved_mode)
        if not question_ids:
            raise ValueError("review queue is empty for the selected mode and scope")
        session = ReviewSession(
            id=_session_id(moment),
            node_id=selected_node,
            node_path=node_path(workspace, selected_node),
            mode=resolved_mode,
            question_ids=question_ids,
            started_at=moment,
            start_response_revision=responses.revision,
            unanswered_count=sum(
                responses.values.get(item, WorkspaceAnswer.UNANSWERED) is WorkspaceAnswer.UNANSWERED
                for item in question_ids
            ),
        )
        candidate = replace(
            responses,
            review_sessions=responses.review_sessions + (session,),
        )
        saved = self.store._save_responses_reserved(
            candidate,
            expected_revision=expected_revision,
        )
        return next(item for item in saved.review_sessions if item.id == session.id)

    def _close_review(
        self,
        *,
        session_id: str,
        status: ReviewSessionStatus,
        expected_revision: int,
        completed_at: str | None,
    ) -> ReviewSession:
        workspace, responses = self.store.load()
        session = next(
            (item for item in responses.review_sessions if item.id == session_id),
            None,
        )
        if session is None:
            raise ValueError(f"unknown review session: {session_id}")
        if session.status is not ReviewSessionStatus.ACTIVE:
            raise ValueError(f"review session is already closed: {session_id}")
        moment = completed_at if completed_at is not None else utc_now()
        parse_timestamp(moment)
        sessions = list(responses.review_sessions)
        index = sessions.index(session)
        closed = replace(
            session,
            status=status,
            completed_at=moment,
            end_response_revision=responses.revision + 1,
            unanswered_count=sum(
                responses.values.get(item, WorkspaceAnswer.UNANSWERED) is WorkspaceAnswer.UNANSWERED
                for item in session.question_ids
            ),
        )
        sessions[index] = closed
        candidate = replace(responses, review_sessions=tuple(sessions))
        saved = self.store.save_responses(candidate, expected_revision=expected_revision)
        return next(item for item in saved.review_sessions if item.id == session_id)

    def complete_review(
        self,
        *,
        session_id: str,
        expected_revision: int,
        completed_at: str | None = None,
    ) -> ReviewSession:
        return self._close_review(
            session_id=session_id,
            status=ReviewSessionStatus.COMPLETED,
            expected_revision=expected_revision,
            completed_at=completed_at,
        )

    def abandon_review(
        self,
        *,
        session_id: str,
        expected_revision: int,
        completed_at: str | None = None,
    ) -> ReviewSession:
        return self._close_review(
            session_id=session_id,
            status=ReviewSessionStatus.ABANDONED,
            expected_revision=expected_revision,
            completed_at=completed_at,
        )

    def add_node(
        self,
        *,
        parent_id: str,
        kind: str,
        title: str,
        description: str = "",
        expected_revision: int,
    ) -> WorkspaceNode:
        workspace, _ = self.store.load()
        existing_ids = {node.id for node in workspace.nodes}
        node_id = _unique_id(_slug(title), existing_ids)
        siblings = [node for node in workspace.nodes if node.parent_id == parent_id]
        node = WorkspaceNode(
            id=node_id,
            kind=NodeKind(kind),
            title=title.strip(),
            parent_id=parent_id,
            description=description.strip(),
            order=max((item.order for item in siblings), default=0) + 10,
        )
        candidate = replace(workspace, nodes=workspace.nodes + (node,))
        validated = parse_workspace(candidate.to_dict())
        saved = self.store.save_workspace(validated, expected_revision=expected_revision)
        self.store.align_responses()
        return next(item for item in saved.nodes if item.id == node_id)

    def add_attribute(
        self,
        *,
        title: str,
        group: str,
        description: str = "",
        concept_id: str = "",
        attribute_class: str | None = None,
        subject_scope: str = SubjectScope.PERSON.value,
        low_label: str = "lower current signal",
        high_label: str = "higher current signal",
        expected_revision: int,
    ) -> AttributeDefinition:
        workspace, _ = self.store.load()
        existing_ids = {item.id for item in workspace.attributes}
        attribute_id = _unique_id(_slug(title), existing_ids)
        scope = SubjectScope(subject_scope)
        resolved_class = (
            AttributeClass(attribute_class)
            if attribute_class is not None
            else _default_attribute_class(scope)
        )
        expected_scope = scope_for_attribute_class(resolved_class)
        if scope is SubjectScope.LEGACY or expected_scope is None:
            raise ValueError("new attributes require an explicit non-legacy scoped meaning")
        if expected_scope is not scope:
            raise ValueError(
                f"attribute class {resolved_class.value} does not match subject scope {scope.value}"
            )
        attribute = AttributeDefinition(
            id=attribute_id,
            concept_id=_slug(concept_id or title),
            title=title.strip(),
            group=group.strip(),
            description=description.strip(),
            attribute_class=resolved_class,
            subject_scope=scope,
            low_label=low_label.strip(),
            high_label=high_label.strip(),
            order=max((item.order for item in workspace.attributes), default=0) + 10,
        )
        candidate = replace(workspace, attributes=workspace.attributes + (attribute,))
        validated = parse_workspace(candidate.to_dict())
        saved = self.store.save_workspace(validated, expected_revision=expected_revision)
        self.store.align_responses()
        return next(item for item in saved.attributes if item.id == attribute_id)

    def add_question(
        self,
        *,
        node_id: str,
        text: str,
        contributions: list[dict[str, Any]],
        description: str = "",
        subject_scope: str | None = None,
        temporal_class: str = TemporalClass.CURRENT_STATE.value,
        review_cadence_days: int | None = None,
        true_answer_text: str = "",
        false_answer_text: str = "",
        expected_revision: int,
    ) -> WorkspaceQuestion:
        workspace, _ = self.store.load()
        existing_ids = {item.id for item in workspace.questions}
        question_id = _unique_id(f"q_{_slug(text)}", existing_ids)
        siblings = [item for item in workspace.questions if item.node_id == node_id]
        required_scope = required_scope_for_node(workspace, node_id)
        parsed_contributions = tuple(
            AttributeContribution(
                attribute_id=str(item["attribute_id"]),
                true_points=float(item["true_points"]),
                false_points=float(item["false_points"]),
                role=ContributionRole(
                    item.get(
                        "role",
                        ContributionRole.PRIMARY.value
                        if index == 0
                        else ContributionRole.SECONDARY.value,
                    )
                ),
                rationale=str(
                    item.get(
                        "rationale",
                        "Custom contribution defined by the workspace author.",
                    )
                ).strip(),
                true_explanation=str(item.get("true_explanation", "")).strip(),
                false_explanation=str(item.get("false_explanation", "")).strip(),
            )
            for index, item in enumerate(contributions)
        )
        attribute_by_id = {attribute.id: attribute for attribute in workspace.attributes}
        contribution_scopes = {
            attribute_by_id[item.attribute_id].subject_scope
            for item in parsed_contributions
            if item.attribute_id in attribute_by_id
        }
        if subject_scope is not None:
            resolved_scope = SubjectScope(subject_scope)
        elif required_scope is not None:
            resolved_scope = required_scope
        elif len(contribution_scopes) == 1:
            resolved_scope = next(iter(contribution_scopes))
        else:
            raise ValueError("subject_scope is required when a node is not scope-constrained")
        if resolved_scope is SubjectScope.LEGACY:
            raise ValueError("new questions require an explicit non-legacy subject scope")
        if required_scope is not None and resolved_scope is not required_scope:
            raise ValueError(
                f"question subject scope {resolved_scope.value} does not match node scope "
                f"{required_scope.value}"
            )
        for contribution in parsed_contributions:
            attribute = attribute_by_id.get(contribution.attribute_id)
            if attribute is None:
                continue
            if attribute.archived:
                raise ValueError(
                    f"new questions cannot target archived scoped measure {attribute.id}"
                )
            class_scope = scope_for_attribute_class(attribute.attribute_class)
            if attribute.subject_scope is not resolved_scope or class_scope is not resolved_scope:
                raise ValueError(
                    f"question subject scope {resolved_scope.value} cannot target measure "
                    f"{attribute.id} with {attribute.subject_scope.value} scope"
                )
        question = WorkspaceQuestion(
            id=question_id,
            node_id=node_id,
            text=text.strip(),
            description=description.strip(),
            order=max((item.order for item in siblings), default=0) + 10,
            contributions=parsed_contributions,
            subject_scope=resolved_scope,
            temporal_class=TemporalClass(temporal_class),
            review_cadence_days=review_cadence_days,
            true_answer_text=true_answer_text.strip(),
            false_answer_text=false_answer_text.strip(),
        )
        candidate = replace(workspace, questions=workspace.questions + (question,))
        validated = parse_workspace(candidate.to_dict())
        saved = self.store.save_workspace(validated, expected_revision=expected_revision)
        self.store.align_responses()
        return next(item for item in saved.questions if item.id == question_id)

    def add_project_template(
        self,
        *,
        title: str,
        expected_revision: int,
        parent_id: str = "projects",
    ) -> WorkspaceNode:
        workspace, _ = self.store.load()
        existing_node_ids = {node.id for node in workspace.nodes}
        project_base = f"project_{_slug(title, maximum=24)}"
        project_id = _unique_id(project_base, existing_node_ids, maximum=32)
        siblings = [node for node in workspace.nodes if node.parent_id == parent_id]
        nodes, questions = project_template_components(
            project_id=project_id,
            title=title.strip(),
            parent_id=parent_id,
            order=max((item.order for item in siblings), default=0) + 10,
        )
        candidate = replace(
            workspace,
            nodes=workspace.nodes + nodes,
            questions=workspace.questions + questions,
        )
        validated = parse_workspace(candidate.to_dict())
        saved = self.store.save_workspace(validated, expected_revision=expected_revision)
        self.store.align_responses()
        return next(item for item in saved.nodes if item.id == project_id)

    def scorecard(self, *, node_id: str | None = None) -> dict[str, Any]:
        workspace, responses = self.store.load()
        return build_workspace_scorecard(workspace, responses, node_id=node_id).to_dict()
