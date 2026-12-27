from __future__ import annotations

from collections import defaultdict
from datetime import timedelta

from .models import utc_now
from .schema import SchemaError, validate_workspace_scorecard_document
from .workspace_models import (
    AttributeDefinition,
    AttributeScore,
    ConceptScoreGroup,
    ContributionRole,
    InsightKind,
    MeaningInsight,
    MeaningWorkspace,
    QuestionReviewState,
    ResponseEvent,
    ResponseEventKind,
    ReviewQuestionStatus,
    ReviewSummary,
    ScoreEvidence,
    SourceBreakdown,
    SubjectScope,
    TemporalClass,
    WorkspaceAnswer,
    WorkspaceQuestion,
    WorkspaceResponses,
    WorkspaceScorecard,
)
from .workspace_review import (
    build_question_review_states,
    latest_events_by_question,
    parse_timestamp,
    summarize_review_states,
)
from .workspace_validation import (
    parse_workspace,
    parse_workspace_responses,
    required_scope_for_node,
    scope_for_attribute_class,
)


def node_path(workspace: MeaningWorkspace, node_id: str) -> tuple[str, ...]:
    workspace = parse_workspace(workspace.to_dict())
    node_by_id = {node.id: node for node in workspace.nodes}
    if node_id not in node_by_id:
        raise ValueError(f"unknown workspace node: {node_id}")
    path: list[str] = []
    current = node_by_id[node_id]
    while True:
        path.append(current.title)
        if current.parent_id is None:
            break
        current = node_by_id[current.parent_id]
    return tuple(reversed(path))


def descendant_node_ids(
    workspace: MeaningWorkspace,
    node_id: str,
    *,
    include_archived: bool = False,
) -> tuple[str, ...]:
    workspace = parse_workspace(workspace.to_dict())
    node_by_id = {node.id: node for node in workspace.nodes}
    if node_id not in node_by_id:
        raise ValueError(f"unknown workspace node: {node_id}")

    children: dict[str, list[str]] = defaultdict(list)
    for node in workspace.nodes:
        if node.parent_id is not None:
            children[node.parent_id].append(node.id)
    for values in children.values():
        values.sort()

    result: list[str] = []
    stack = [node_id]
    while stack:
        current_id = stack.pop()
        current = node_by_id[current_id]
        if current_id == node_id or include_archived or not current.archived:
            result.append(current_id)
            stack.extend(reversed(children.get(current_id, [])))
    return tuple(result)


def _normalize(raw_score: float, minimum: float, maximum: float) -> float | None:
    if maximum == minimum:
        return None
    normalized = round((raw_score - minimum) / (maximum - minimum) * 100, 2)
    return min(100.0, max(0.0, normalized))


def _validate_scoring_scopes(
    workspace: MeaningWorkspace,
    questions: tuple[WorkspaceQuestion, ...],
) -> None:
    attribute_by_id = {attribute.id: attribute for attribute in workspace.attributes}
    for question in questions:
        if question.subject_scope is SubjectScope.LEGACY:
            for contribution in question.contributions:
                attribute = attribute_by_id[contribution.attribute_id]
                if (
                    attribute.subject_scope is not SubjectScope.LEGACY
                    or scope_for_attribute_class(attribute.attribute_class) is not None
                ):
                    raise SchemaError(
                        f"question {question.id} uses legacy scope with modern measure "
                        f"{attribute.id}"
                    )
            continue
        required_scope = required_scope_for_node(workspace, question.node_id)
        if required_scope is not None and question.subject_scope is not required_scope:
            raise SchemaError(
                f"question {question.id} has {question.subject_scope.value} scope inside a "
                f"{required_scope.value}-scoped node"
            )
        for contribution in question.contributions:
            attribute = attribute_by_id[contribution.attribute_id]
            class_scope = scope_for_attribute_class(attribute.attribute_class)
            if attribute.subject_scope is SubjectScope.LEGACY or class_scope is None:
                raise SchemaError(
                    f"question {question.id} uses modern scope with legacy measure {attribute.id}"
                )
            if (
                question.subject_scope is not attribute.subject_scope
                or class_scope is not attribute.subject_scope
            ):
                raise SchemaError(
                    f"question {question.id} cannot apply {question.subject_scope.value} "
                    f"evidence to measure {attribute.id}"
                )


def _answer_explanation(
    *,
    question_text: str,
    true_answer_text: str,
    false_answer_text: str,
    answer: WorkspaceAnswer,
    true_explanation: str,
    false_explanation: str,
    impact: float,
    legacy_semantics: bool,
) -> str:
    if answer is WorkspaceAnswer.UNANSWERED:
        return "No answer has been recorded for this evidence yet."
    explicit = true_explanation if answer is WorkspaceAnswer.TRUE else false_explanation
    if explicit:
        return explicit
    answer_text = true_answer_text if answer is WorkspaceAnswer.TRUE else false_answer_text
    if answer_text:
        return answer_text
    if legacy_semantics:
        return ""
    direction = "supports" if impact > 0 else "limits" if impact < 0 else "does not change"
    return f"Your {answer.value.title()} answer {direction} this measure: {question_text}"


def _interpretation(
    attribute: AttributeDefinition,
    score: float | None,
    completeness: float,
) -> str:
    if score is None:
        if completeness < 50:
            return (
                "There is not enough differentiating answered evidence to interpret this "
                f"measure; with {completeness:.0f}% answered, it remains provisional."
            )
        return "There is not enough differentiating answered evidence to interpret this measure."
    if completeness < 50:
        return (
            f"The current evidence is incomplete ({completeness:.0f}% answered), so this "
            "measure should be treated as provisional."
        )
    if score >= 70:
        return f"Current answered evidence leans toward {attribute.high_label}."
    if score <= 30:
        return f"Current answered evidence leans toward {attribute.low_label}."
    return (
        f"Current answered evidence is mixed between {attribute.low_label} and "
        f"{attribute.high_label}."
    )


def _review_summary_for_question_ids(
    question_ids: set[str],
    review_state_by_question: dict[str, QuestionReviewState],
) -> ReviewSummary:
    return summarize_review_states(
        review_state_by_question[question_id] for question_id in sorted(question_ids)
    )


def _source_breakdown(
    evidence: tuple[ScoreEvidence, ...],
    *,
    review_state_by_question: dict[str, QuestionReviewState],
) -> tuple[SourceBreakdown, ...]:
    grouped: dict[str, list[ScoreEvidence]] = defaultdict(list)
    for item in evidence:
        grouped[item.node_id].append(item)

    result: list[SourceBreakdown] = []
    for node_id, items in sorted(grouped.items()):
        answered = [item for item in items if item.answer is not WorkspaceAnswer.UNANSWERED]
        raw = round(sum(item.contribution for item in answered), 4)
        minimum = round(sum(item.minimum for item in answered), 4)
        maximum = round(sum(item.maximum for item in answered), 4)
        question_ids = {item.question_id for item in items}
        answered_ids = {item.question_id for item in answered}
        result.append(
            SourceBreakdown(
                node_id=node_id,
                node_title=items[0].node_title,
                raw_score=raw,
                answered_minimum=minimum,
                answered_maximum=maximum,
                normalized_score=_normalize(raw, minimum, maximum) if answered else None,
                completeness=round(len(answered_ids) / len(question_ids) * 100, 2),
                answered_count=len(answered_ids),
                question_count=len(question_ids),
                evidence_count=len(items),
                review_summary=_review_summary_for_question_ids(
                    question_ids,
                    review_state_by_question,
                ),
            )
        )
    return tuple(result)


def _concept_groups(scores: tuple[AttributeScore, ...]) -> tuple[ConceptScoreGroup, ...]:
    grouped: dict[str, list[AttributeScore]] = defaultdict(list)
    for score in scores:
        grouped[score.resolved_concept_id].append(score)
    return tuple(
        ConceptScoreGroup(
            concept_id=concept_id,
            title=concept_id.replace("_", " ").title(),
            measure_ids=tuple(item.attribute_id for item in values),
        )
        for concept_id, values in sorted(grouped.items())
    )


def _evidence_ids(
    *scores: AttributeScore,
    node_id: str | None = None,
    answered_only: bool = True,
) -> tuple[str, ...]:
    return tuple(
        sorted(
            {
                evidence.question_id
                for score in scores
                for evidence in score.evidence
                if (node_id is None or evidence.node_id == node_id)
                and (not answered_only or evidence.answer is not WorkspaceAnswer.UNANSWERED)
            }
        )
    )


def _meaning_insights(
    scores: tuple[AttributeScore, ...],
    *,
    human_root: bool,
) -> tuple[MeaningInsight, ...]:
    insights: list[MeaningInsight] = []
    scored = [
        item for item in scores if item.normalized_score is not None and item.completeness >= 50
    ]
    for item in sorted(
        scored, key=lambda score: (-float(score.normalized_score or 0), score.attribute_id)
    )[:3]:
        if float(item.normalized_score or 0) < 70:
            break
        insights.append(
            MeaningInsight(
                kind=InsightKind.SIGNAL,
                title=f"Strong current signal: {item.title}",
                summary=item.interpretation,
                attribute_ids=(item.attribute_id,),
                evidence_ids=tuple(e.question_id for e in item.supporting_evidence),
            )
        )
    for item in sorted(
        scored, key=lambda score: (float(score.normalized_score or 0), score.attribute_id)
    )[:3]:
        if float(item.normalized_score or 0) > 35:
            break
        insights.append(
            MeaningInsight(
                kind=InsightKind.CONSTRAINT,
                title=f"Current constraint: {item.title}",
                summary=item.interpretation,
                attribute_ids=(item.attribute_id,),
                evidence_ids=tuple(e.question_id for e in item.limiting_evidence),
            )
        )
    for item in sorted(scores, key=lambda score: (score.completeness, score.attribute_id)):
        if item.completeness >= 50:
            continue
        insights.append(
            MeaningInsight(
                kind=InsightKind.MISSING_EVIDENCE,
                title=f"Missing evidence: {item.title}",
                summary=(
                    f"Only {item.answered_count} of {item.question_count} relevant questions "
                    "are answered, so this measure remains provisional."
                ),
                attribute_ids=(item.attribute_id,),
                evidence_ids=tuple(e.question_id for e in item.unanswered_evidence[:3]),
            )
        )
        if sum(i.kind is InsightKind.MISSING_EVIDENCE for i in insights) >= 3:
            break

    person_by_concept: dict[str, list[AttributeScore]] = defaultdict(list)
    project_by_concept: dict[str, list[AttributeScore]] = defaultdict(list)
    for item in scored:
        if item.subject_scope is SubjectScope.PERSON:
            person_by_concept[item.resolved_concept_id].append(item)
        elif item.subject_scope is SubjectScope.PROJECT:
            project_by_concept[item.resolved_concept_id].append(item)
    for concept_id in sorted(set(person_by_concept) & set(project_by_concept)):
        person, project = min(
            (
                (person_item, project_item)
                for person_item in person_by_concept[concept_id]
                for project_item in project_by_concept[concept_id]
            ),
            key=lambda pair: (
                -abs(float(pair[0].normalized_score or 0) - float(pair[1].normalized_score or 0)),
                pair[0].attribute_id,
                pair[1].attribute_id,
            ),
        )
        person_score = float(person.normalized_score or 0)
        project_score = float(project.normalized_score or 0)
        if person_score >= 70 and project_score <= 40:
            insights.append(
                MeaningInsight(
                    kind=InsightKind.TENSION,
                    title=(
                        "Personal capacity and project condition diverge: "
                        f"{concept_id.replace('_', ' ')}"
                    ),
                    summary=(
                        f"{person.title} is currently strong, while {project.title} is currently "
                        "constrained. This suggests the project condition—not the personal "
                        "capacity—may be the more useful intervention point."
                    ),
                    attribute_ids=(person.attribute_id, project.attribute_id),
                    evidence_ids=_evidence_ids(person, project),
                )
            )
        elif project_score >= 70 and person_score <= 40:
            insights.append(
                MeaningInsight(
                    kind=InsightKind.TENSION,
                    title=(
                        "Project condition and personal capacity diverge: "
                        f"{concept_id.replace('_', ' ')}"
                    ),
                    summary=(
                        f"{project.title} is currently strong, while {person.title} is currently "
                        "constrained. This separates the favorable project condition from the "
                        "personal capacity evidence that may need support."
                    ),
                    attribute_ids=(person.attribute_id, project.attribute_id),
                    evidence_ids=_evidence_ids(person, project),
                )
            )

    agency = next(
        (
            item
            for item in scored
            if item.subject_scope is SubjectScope.PERSON
            and item.resolved_concept_id == "agency"
            and float(item.normalized_score or 0) >= 70
        ),
        None,
    )
    clarity = next(
        (
            item
            for item in scored
            if item.subject_scope is SubjectScope.PROJECT
            and item.resolved_concept_id == "clarity"
            and float(item.normalized_score or 0) <= 40
        ),
        None,
    )
    if agency is not None and clarity is not None:
        insights.append(
            MeaningInsight(
                kind=InsightKind.TENSION,
                title="Personal agency exceeds current project clarity",
                summary=(
                    "You report capacity to initiate and own action, while the project lacks a "
                    "clear next step. Clarifying the project may unlock more value than trying "
                    "to increase personal motivation."
                ),
                attribute_ids=(agency.attribute_id, clarity.attribute_id),
                evidence_ids=_evidence_ids(agency, clarity),
            )
        )

    if human_root:
        for item in scores:
            total = sum(source.evidence_count for source in item.source_breakdown)
            if total < 3 or len(item.source_breakdown) < 2:
                continue
            largest = max(item.source_breakdown, key=lambda source: source.evidence_count)
            if largest.evidence_count / total >= 0.7:
                insights.append(
                    MeaningInsight(
                        kind=InsightKind.CONCENTRATION,
                        title=f"Source concentration: {item.title}",
                        summary=(
                            f"Most evidence for this measure comes from {largest.node_title}. "
                            "Treat the human-root result as source-concentrated rather than broad."
                        ),
                        attribute_ids=(item.attribute_id,),
                        evidence_ids=_evidence_ids(
                            item,
                            node_id=largest.node_id,
                            answered_only=False,
                        ),
                    )
                )

    return tuple(insights)


_MAX_REVIEW_INSIGHTS_PER_CATEGORY = 2
_RECENT_CHANGE_WINDOW = timedelta(days=30)


def _review_insights(
    scores: tuple[AttributeScore, ...],
    *,
    response_events: tuple[ResponseEvent, ...],
    as_of: str,
) -> tuple[MeaningInsight, ...]:
    due_insights: list[MeaningInsight] = []
    untracked_insights: list[MeaningInsight] = []
    low_freshness_insights: list[MeaningInsight] = []
    recent_change_insights: list[MeaningInsight] = []
    review_moment = parse_timestamp(as_of)
    recent_changed_answers = {
        (event.question_id, event.value)
        for event in response_events
        if event.kind is ResponseEventKind.CHANGED
        and timedelta(0)
        <= review_moment - parse_timestamp(event.reviewed_at)
        <= _RECENT_CHANGE_WINDOW
    }

    for score in sorted(scores, key=lambda item: item.attribute_id):
        due_ids = tuple(
            sorted(
                {
                    item.question_id
                    for item in score.evidence
                    if item.review_status is ReviewQuestionStatus.DUE
                }
            )
        )
        if due_ids:
            count = len(due_ids)
            due_subject = "answer has" if count == 1 else "answers have"
            due_values = (
                "Its current value remains" if count == 1 else "Their current values remain"
            )
            due_insights.append(
                MeaningInsight(
                    kind=InsightKind.REVIEW_DUE,
                    title=f"Review due: {score.title}",
                    summary=(
                        f"{count} currently scored {due_subject} reached the configured review "
                        f"interval. {due_values} "
                        "included until you deliberately review the evidence."
                    ),
                    attribute_ids=(score.attribute_id,),
                    evidence_ids=due_ids,
                )
            )

        untracked_ids = tuple(
            sorted(
                {
                    item.question_id
                    for item in score.evidence
                    if item.review_status is ReviewQuestionStatus.UNTRACKED
                }
            )
        )
        if untracked_ids:
            count = len(untracked_ids)
            untracked_subject = "answer has" if count == 1 else "answers have"
            untracked_values = "value remains" if count == 1 else "values remain"
            untracked_insights.append(
                MeaningInsight(
                    kind=InsightKind.UNTRACKED_EVIDENCE,
                    title=f"Review timing unknown: {score.title}",
                    summary=(
                        f"{count} currently scored {untracked_subject} no tracked review "
                        f"timestamp. The current {untracked_values} included, while "
                        "freshness cannot treat the evidence as recently reviewed."
                    ),
                    attribute_ids=(score.attribute_id,),
                    evidence_ids=untracked_ids,
                )
            )

        freshness = score.review_summary.freshness
        if (
            score.normalized_score is not None
            and score.normalized_score >= 70
            and freshness is not None
            and freshness < 50
        ):
            tracked_ids = tuple(
                sorted(
                    {
                        item.question_id
                        for item in score.evidence
                        if item.review_status
                        in {ReviewQuestionStatus.CURRENT, ReviewQuestionStatus.DUE}
                    }
                )
            )
            low_freshness_insights.append(
                MeaningInsight(
                    kind=InsightKind.REVIEW_DUE,
                    title=f"High score with low freshness: {score.title}",
                    summary=(
                        f"The current normalized score is {score.normalized_score:.2f}, while "
                        f"{freshness:.2f}% of tracked scheduled evidence is within its review "
                        "interval. Freshness describes review recency, not truth, accuracy, or "
                        "validity."
                    ),
                    attribute_ids=(score.attribute_id,),
                    evidence_ids=tracked_ids,
                )
            )

        recent_changed_ids: set[str] = set()
        for evidence in score.evidence:
            if (
                evidence.answer is WorkspaceAnswer.UNANSWERED
                or evidence.impact == 0
                or (evidence.question_id, evidence.answer) not in recent_changed_answers
            ):
                continue
            recent_changed_ids.add(evidence.question_id)
        if recent_changed_ids:
            evidence_ids = tuple(sorted(recent_changed_ids))
            count = len(evidence_ids)
            recent_subject = "answer changed" if count == 1 else "answers changed"
            recent_change_insights.append(
                MeaningInsight(
                    kind=InsightKind.RECENT_CHANGE,
                    title=f"Recently changed evidence: {score.title}",
                    summary=(
                        f"{count} materially contributing {recent_subject} "
                        "within the last 30 days. This records recent self-reported movement; it "
                        "does not establish a diagnosis or validity claim."
                    ),
                    attribute_ids=(score.attribute_id,),
                    evidence_ids=evidence_ids,
                )
            )

    selected = (
        due_insights[:_MAX_REVIEW_INSIGHTS_PER_CATEGORY]
        + untracked_insights[:_MAX_REVIEW_INSIGHTS_PER_CATEGORY]
        + low_freshness_insights[:_MAX_REVIEW_INSIGHTS_PER_CATEGORY]
        + recent_change_insights[:_MAX_REVIEW_INSIGHTS_PER_CATEGORY]
    )
    result: list[MeaningInsight] = []
    seen: set[tuple[InsightKind, str, tuple[str, ...], tuple[str, ...]]] = set()
    for insight in selected:
        key = (insight.kind, insight.title, insight.attribute_ids, insight.evidence_ids)
        if key in seen:
            continue
        seen.add(key)
        result.append(insight)
    return tuple(result)


def build_workspace_scorecard(
    workspace: MeaningWorkspace,
    responses: WorkspaceResponses,
    *,
    node_id: str | None = None,
    generated_at: str | None = None,
) -> WorkspaceScorecard:
    timestamp = generated_at if generated_at is not None else utc_now()
    workspace = parse_workspace(workspace.to_dict())
    responses = parse_workspace_responses(responses.to_dict(), workspace)
    selected_node_id = node_id or workspace.human_id
    scope_ids = set(descendant_node_ids(workspace, selected_node_id))
    node_by_id = {node.id: node for node in workspace.nodes}
    attribute_by_id = {attribute.id: attribute for attribute in workspace.attributes}
    questions = tuple(
        question
        for question in workspace.questions
        if question.active
        and question.node_id in scope_ids
        and (not node_by_id[question.node_id].archived or question.node_id == selected_node_id)
    )
    _validate_scoring_scopes(workspace, questions)
    review_states = build_question_review_states(
        workspace,
        responses,
        node_id=selected_node_id,
        as_of=timestamp,
        include_inactive=True,
    )
    review_state_by_question = {item.question_id: item for item in review_states}
    latest_event_by_question = latest_events_by_question(responses)
    answered_question_ids = {
        question.id
        for question in questions
        if responses.values.get(question.id, WorkspaceAnswer.UNANSWERED)
        is not WorkspaceAnswer.UNANSWERED
    }

    evidence_by_attribute: dict[str, list[ScoreEvidence]] = defaultdict(list)
    for question in questions:
        answer = responses.values.get(question.id, WorkspaceAnswer.UNANSWERED)
        node = node_by_id[question.node_id]
        review_state = review_state_by_question[question.id]
        latest_event = latest_event_by_question.get(question.id)
        for contribution in question.contributions:
            minimum = min(contribution.true_points, contribution.false_points)
            maximum = max(contribution.true_points, contribution.false_points)
            selected = 0.0
            if answer is WorkspaceAnswer.TRUE:
                selected = contribution.true_points
            elif answer is WorkspaceAnswer.FALSE:
                selected = contribution.false_points
            impact = (
                0.0
                if answer is WorkspaceAnswer.UNANSWERED
                else selected - ((minimum + maximum) / 2)
            )
            evidence_by_attribute[contribution.attribute_id].append(
                ScoreEvidence(
                    question_id=question.id,
                    question_text=question.text,
                    node_id=node.id,
                    node_title=node.title,
                    answer=answer,
                    contribution=selected,
                    minimum=minimum,
                    maximum=maximum,
                    role=contribution.role,
                    rationale=contribution.rationale,
                    question_description=question.description,
                    true_points=contribution.true_points,
                    false_points=contribution.false_points,
                    true_answer_text=question.true_answer_text,
                    false_answer_text=question.false_answer_text,
                    true_explanation=contribution.true_explanation,
                    false_explanation=contribution.false_explanation,
                    review_cadence_days=question.review_cadence_days,
                    answer_explanation=_answer_explanation(
                        question_text=question.text,
                        true_answer_text=question.true_answer_text,
                        false_answer_text=question.false_answer_text,
                        answer=answer,
                        true_explanation=contribution.true_explanation,
                        false_explanation=contribution.false_explanation,
                        impact=impact,
                        legacy_semantics=(
                            question.subject_scope is SubjectScope.LEGACY
                            or question.temporal_class is TemporalClass.LEGACY_UNSPECIFIED
                            or contribution.role is ContributionRole.LEGACY_UNSPECIFIED
                        ),
                    ),
                    subject_scope=question.subject_scope,
                    temporal_class=question.temporal_class,
                    review_status=review_state.status,
                    latest_event_id=latest_event.id if latest_event else None,
                    latest_event_kind=latest_event.kind if latest_event else None,
                    last_reviewed_at=latest_event.reviewed_at if latest_event else None,
                    due_at=review_state.due_at,
                    session_id=latest_event.session_id if latest_event else None,
                )
            )

    scores: list[AttributeScore] = []
    for attribute in workspace.attributes:
        if attribute.archived:
            continue
        evidence = tuple(
            sorted(
                evidence_by_attribute.get(attribute.id, []),
                key=lambda item: (item.node_id, item.question_id),
            )
        )
        if not evidence:
            continue
        answered = tuple(item for item in evidence if item.answer is not WorkspaceAnswer.UNANSWERED)
        raw_score = round(sum(item.contribution for item in answered), 4)
        answered_minimum = round(sum(item.minimum for item in answered), 4)
        answered_maximum = round(sum(item.maximum for item in answered), 4)
        normalized = _normalize(raw_score, answered_minimum, answered_maximum) if answered else None
        centered = round(normalized * 2 - 100, 2) if normalized is not None else None
        completeness = round(len(answered) / len(evidence) * 100, 2)
        supporting = tuple(
            sorted(
                (item for item in answered if item.impact > 0),
                key=lambda item: (-item.impact, item.question_id),
            )[:3]
        )
        limiting = tuple(
            sorted(
                (item for item in answered if item.impact < 0),
                key=lambda item: (item.impact, item.question_id),
            )[:3]
        )
        unanswered = tuple(
            sorted(
                (item for item in evidence if item.answer is WorkspaceAnswer.UNANSWERED),
                key=lambda item: item.question_id,
            )
        )
        scores.append(
            AttributeScore(
                attribute_id=attribute.id,
                concept_id=attribute.resolved_concept_id,
                title=attribute.title,
                group=attribute.group,
                description=attribute.description,
                attribute_class=attribute.attribute_class,
                subject_scope=attribute.subject_scope,
                low_label=attribute.low_label,
                high_label=attribute.high_label,
                raw_score=raw_score,
                answered_minimum=answered_minimum,
                answered_maximum=answered_maximum,
                normalized_score=normalized,
                centered_score=centered,
                completeness=completeness,
                answered_count=len(answered),
                question_count=len(evidence),
                interpretation=_interpretation(attribute, normalized, completeness),
                source_breakdown=_source_breakdown(
                    evidence,
                    review_state_by_question=review_state_by_question,
                ),
                supporting_evidence=supporting,
                limiting_evidence=limiting,
                unanswered_evidence=unanswered,
                primary_evidence_count=sum(
                    item.role is ContributionRole.PRIMARY for item in answered
                ),
                secondary_evidence_count=sum(
                    item.role is ContributionRole.SECONDARY for item in answered
                ),
                review_summary=_review_summary_for_question_ids(
                    {item.question_id for item in evidence},
                    review_state_by_question,
                ),
                evidence=evidence,
            )
        )

    scores.sort(
        key=lambda item: (
            attribute_by_id[item.attribute_id].order,
            item.group,
            item.title,
            item.attribute_id,
        )
    )
    score_tuple = tuple(scores)
    scorecard = WorkspaceScorecard(
        workspace_id=workspace.id,
        workspace_revision=workspace.revision,
        responses_revision=responses.revision,
        node_id=selected_node_id,
        node_path=node_path(workspace, selected_node_id),
        generated_at=timestamp,
        attribute_scores=score_tuple,
        answered_question_count=len(answered_question_ids),
        question_count=len(questions),
        concept_groups=_concept_groups(score_tuple),
        insights=(
            _meaning_insights(
                score_tuple,
                human_root=selected_node_id == workspace.human_id,
            )
            + _review_insights(
                score_tuple,
                response_events=responses.events,
                as_of=timestamp,
            )
        ),
        review_summary=summarize_review_states(review_states),
    )
    validate_workspace_scorecard_document(scorecard.to_dict())
    return scorecard
