from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from math import ceil, floor

from .models import utc_now
from .workspace_models import (
    MeaningWorkspace,
    QuestionReviewState,
    ResponseEvent,
    ReviewMode,
    ReviewQuestionStatus,
    ReviewSession,
    ReviewSessionStatus,
    ReviewSummary,
    WorkspaceAnswer,
    WorkspaceResponses,
)
from .workspace_validation import parse_workspace, parse_workspace_responses


def parse_timestamp(value: str) -> datetime:
    normalized = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        raise ValueError("timestamp must include a timezone")
    return parsed.astimezone(UTC)


def render_timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _node_paths(workspace: MeaningWorkspace) -> dict[str, tuple[str, ...]]:
    node_by_id = {node.id: node for node in workspace.nodes}
    paths: dict[str, tuple[str, ...]] = {}
    for node in workspace.nodes:
        titles: list[str] = []
        current = node
        while True:
            titles.append(current.title)
            if current.parent_id is None:
                break
            current = node_by_id[current.parent_id]
        paths[node.id] = tuple(reversed(titles))
    return paths


def _node_preorder(workspace: MeaningWorkspace) -> dict[str, int]:
    node_by_id = {node.id: node for node in workspace.nodes}
    children: dict[str, list[str]] = defaultdict(list)
    for node in workspace.nodes:
        if node.parent_id is not None:
            children[node.parent_id].append(node.id)
    for siblings in children.values():
        siblings.sort(
            key=lambda node_id: (
                node_by_id[node_id].order,
                node_by_id[node_id].title,
                node_id,
            )
        )

    order: dict[str, int] = {}
    stack = [workspace.human_id]
    while stack:
        node_id = stack.pop()
        order[node_id] = len(order)
        stack.extend(reversed(children.get(node_id, [])))
    return order


def _scope_node_ids(workspace: MeaningWorkspace, node_id: str) -> set[str]:
    node_by_id = {node.id: node for node in workspace.nodes}
    if node_id not in node_by_id:
        raise ValueError(f"unknown workspace node: {node_id}")
    children: dict[str, list[str]] = defaultdict(list)
    for node in workspace.nodes:
        if node.parent_id is not None:
            children[node.parent_id].append(node.id)
    result: set[str] = set()
    stack = [node_id]
    while stack:
        current_id = stack.pop()
        current = node_by_id[current_id]
        if current_id == node_id or not current.archived:
            result.add(current_id)
            stack.extend(reversed(sorted(children.get(current_id, []))))
    return result


def latest_events_by_question(
    responses: WorkspaceResponses,
) -> dict[str, ResponseEvent]:
    result: dict[str, ResponseEvent] = {}
    for event in responses.events:
        result[event.question_id] = event
    return result


def response_history(
    responses: WorkspaceResponses,
    *,
    question_id: str | None = None,
    session_id: str | None = None,
) -> tuple[ResponseEvent, ...]:
    return tuple(
        event
        for event in reversed(responses.events)
        if (question_id is None or event.question_id == question_id)
        and (session_id is None or event.session_id == session_id)
    )


def build_question_review_states(
    workspace: MeaningWorkspace,
    responses: WorkspaceResponses,
    *,
    node_id: str | None = None,
    as_of: str | None = None,
    include_inactive: bool = False,
) -> tuple[QuestionReviewState, ...]:
    workspace = parse_workspace(workspace.to_dict())
    responses = parse_workspace_responses(responses.to_dict(), workspace)
    selected_node_id = node_id or workspace.human_id
    scope_ids = _scope_node_ids(workspace, selected_node_id)
    node_by_id = {node.id: node for node in workspace.nodes}
    paths = _node_paths(workspace)
    latest = latest_events_by_question(responses)
    now = parse_timestamp(as_of if as_of is not None else utc_now())

    states: list[QuestionReviewState] = []
    for question in workspace.questions:
        if question.node_id not in scope_ids:
            continue
        node = node_by_id[question.node_id]
        active = question.active and not node.archived
        if not active and not include_inactive:
            continue
        answer = responses.values.get(question.id, WorkspaceAnswer.UNANSWERED)
        event = latest.get(question.id)
        due_at: datetime | None = None
        days_until_due: int | None = None
        days_overdue: int | None = None

        if not active:
            status = ReviewQuestionStatus.INACTIVE
        elif answer is WorkspaceAnswer.UNANSWERED:
            status = ReviewQuestionStatus.UNANSWERED
        elif event is None:
            status = ReviewQuestionStatus.UNTRACKED
        elif question.review_cadence_days is None:
            status = ReviewQuestionStatus.UNSCHEDULED
        else:
            reviewed_at = parse_timestamp(event.reviewed_at)
            due_at = reviewed_at + timedelta(days=question.review_cadence_days)
            seconds = (due_at - now).total_seconds()
            if seconds <= 0:
                status = ReviewQuestionStatus.DUE
                days_overdue = max(0, floor(-seconds / 86400))
            else:
                status = ReviewQuestionStatus.CURRENT
                days_until_due = max(0, ceil(seconds / 86400))

        states.append(
            QuestionReviewState(
                question_id=question.id,
                question_text=question.text,
                node_id=node.id,
                node_title=node.title,
                node_path=paths[node.id],
                active=active,
                answer=answer,
                status=status,
                subject_scope=question.subject_scope,
                temporal_class=question.temporal_class,
                review_cadence_days=question.review_cadence_days,
                latest_event_id=event.id if event else None,
                latest_event_kind=event.kind if event else None,
                last_reviewed_at=event.reviewed_at if event else None,
                due_at=render_timestamp(due_at) if due_at else None,
                days_until_due=days_until_due,
                days_overdue=days_overdue,
                session_id=event.session_id if event else None,
            )
        )

    hierarchy_order = _node_preorder(workspace)
    question_by_id = {question.id: question for question in workspace.questions}
    states.sort(
        key=lambda item: (
            hierarchy_order[item.node_id],
            question_by_id[item.question_id].order,
            item.question_id,
        )
    )
    return tuple(states)


def summarize_review_states(states: Iterable[QuestionReviewState]) -> ReviewSummary:
    state_list = tuple(states)
    due_dates = [item.due_at for item in state_list if item.due_at is not None]
    overdue_days = [item.days_overdue for item in state_list if item.days_overdue is not None]
    return ReviewSummary(
        current_count=sum(item.status is ReviewQuestionStatus.CURRENT for item in state_list),
        due_count=sum(item.status is ReviewQuestionStatus.DUE for item in state_list),
        unanswered_count=sum(item.status is ReviewQuestionStatus.UNANSWERED for item in state_list),
        untracked_count=sum(item.status is ReviewQuestionStatus.UNTRACKED for item in state_list),
        unscheduled_count=sum(
            item.status is ReviewQuestionStatus.UNSCHEDULED for item in state_list
        ),
        inactive_count=sum(item.status is ReviewQuestionStatus.INACTIVE for item in state_list),
        earliest_due_at=min(due_dates) if due_dates else None,
        most_overdue_days=max(overdue_days) if overdue_days else None,
    )


def queue_question_ids(
    states: Iterable[QuestionReviewState],
    mode: ReviewMode,
) -> tuple[str, ...]:
    allowed: set[ReviewQuestionStatus]
    if mode is ReviewMode.DUE:
        allowed = {ReviewQuestionStatus.DUE, ReviewQuestionStatus.UNTRACKED}
    elif mode is ReviewMode.UNANSWERED:
        allowed = {ReviewQuestionStatus.UNANSWERED}
    elif mode is ReviewMode.DUE_OR_UNANSWERED:
        allowed = {
            ReviewQuestionStatus.DUE,
            ReviewQuestionStatus.UNTRACKED,
            ReviewQuestionStatus.UNANSWERED,
        }
    else:
        allowed = {
            ReviewQuestionStatus.DUE,
            ReviewQuestionStatus.UNTRACKED,
            ReviewQuestionStatus.UNANSWERED,
            ReviewQuestionStatus.CURRENT,
            ReviewQuestionStatus.UNSCHEDULED,
        }
    return tuple(item.question_id for item in states if item.status in allowed)


def active_review_session(responses: WorkspaceResponses) -> ReviewSession | None:
    active = [
        session
        for session in responses.review_sessions
        if session.status is ReviewSessionStatus.ACTIVE
    ]
    if len(active) > 1:
        raise ValueError("responses contain more than one active review session")
    return active[0] if active else None
