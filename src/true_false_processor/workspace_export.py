from __future__ import annotations

import html
import json
import math
from pathlib import Path

from .io_utils import atomic_write_text
from .workspace_models import AttributeScore, ReviewSummary, ScoreEvidence, WorkspaceScorecard


def render_scorecard_json(scorecard: WorkspaceScorecard) -> str:
    return json.dumps(scorecard.to_dict(), indent=2, sort_keys=True) + "\n"


def _points(value: float) -> str:
    magnitude = abs(value)
    unit = "point" if magnitude == 1 else "points"
    prefix = "+" if value > 0 else ""
    return f"{prefix}{value:g} {unit}"


def _score_text(value: float | None) -> str:
    return "Not scored" if value is None else f"{value:.1f}"


def _freshness_text(value: float | None) -> str:
    return "Not available" if value is None else f"{value:.1f}%"


def _timestamp_text(value: str | None, *, empty: str = "Not recorded") -> str:
    return html.escape(value) if value else empty


def _latest_event_text(evidence: ScoreEvidence) -> str:
    return (
        html.escape(evidence.latest_event_kind.value.title())
        if evidence.latest_event_kind
        else "None"
    )


def _session_text(evidence: ScoreEvidence) -> str:
    return html.escape(evidence.session_id) if evidence.session_id else "—"


def _review_summary_text(summary: ReviewSummary) -> str:
    return (
        f"Freshness {_freshness_text(summary.freshness)} · {summary.current_count} current · "
        f"{summary.due_count} due · {summary.untracked_count} untracked · "
        f"{summary.unanswered_count} unanswered · {summary.unscheduled_count} unscheduled · "
        f"Earliest due {_timestamp_text(summary.earliest_due_at, empty='Not scheduled')}"
    )


def _radar_svg(scorecard: WorkspaceScorecard) -> str:
    scored = [item for item in scorecard.attribute_scores if item.normalized_score is not None][:10]
    if len(scored) < 3:
        return '<p class="empty">Answer more questions to unlock the scoped profile graph.</p>'

    center = 170.0
    radius = 125.0
    count = len(scored)
    axes: list[str] = []
    labels: list[str] = []
    points: list[str] = []
    for index, item in enumerate(scored):
        normalized_score = item.normalized_score
        assert normalized_score is not None
        angle = -math.pi / 2 + index * 2 * math.pi / count
        outer_x = center + radius * math.cos(angle)
        outer_y = center + radius * math.sin(angle)
        value_radius = radius * normalized_score / 100
        value_x = center + value_radius * math.cos(angle)
        value_y = center + value_radius * math.sin(angle)
        label_x = center + (radius + 24) * math.cos(angle)
        label_y = center + (radius + 24) * math.sin(angle)
        anchor = "middle"
        if label_x < center - 10:
            anchor = "end"
        elif label_x > center + 10:
            anchor = "start"
        axes.append(
            f'<line x1="{center:.1f}" y1="{center:.1f}" x2="{outer_x:.1f}" y2="{outer_y:.1f}" />'
        )
        labels.append(
            f'<text x="{label_x:.1f}" y="{label_y:.1f}" '
            f'text-anchor="{anchor}">{html.escape(item.title)}</text>'
        )
        points.append(f"{value_x:.1f},{value_y:.1f}")

    rings: list[str] = []
    for percentage in (25, 50, 75, 100):
        ring_points: list[str] = []
        ring_radius = radius * percentage / 100
        for index in range(count):
            angle = -math.pi / 2 + index * 2 * math.pi / count
            ring_points.append(
                f"{center + ring_radius * math.cos(angle):.1f},"
                f"{center + ring_radius * math.sin(angle):.1f}"
            )
        rings.append(f'<polygon points="{" ".join(ring_points)}" class="ring" />')

    return (
        '<svg class="radar" viewBox="0 0 340 340" role="img" '
        'aria-label="Scoped measure profile graph">'
        + "".join(rings)
        + '<g class="axes">'
        + "".join(axes)
        + "</g>"
        + f'<polygon points="{" ".join(points)}" class="profile" />'
        + '<g class="labels">'
        + "".join(labels)
        + "</g></svg>"
    )


def _evidence_card(evidence: ScoreEvidence, *, kind: str) -> str:
    explanation = evidence.answer_explanation or evidence.question_text
    rationale = html.escape(evidence.rationale or "No rationale recorded.")
    return (
        f'<article class="evidence-card {kind}">'
        f"<strong>{html.escape(explanation)}</strong>"
        f"<p>{html.escape(evidence.node_title)} · {html.escape(evidence.role.value)} · "
        f"{html.escape(evidence.temporal_class.value.replace('_', ' '))}</p>"
        f"<small>{html.escape(evidence.question_text)} — {html.escape(evidence.answer.value)} "
        f"→ {_points(evidence.contribution)}</small>"
        '<p class="review-meta">'
        f"{html.escape(evidence.review_status.value.replace('_', ' ').title())} · "
        f"Last reviewed {_timestamp_text(evidence.last_reviewed_at)} · "
        f"Due {_timestamp_text(evidence.due_at, empty='Not scheduled')} · Latest event "
        f"{_latest_event_text(evidence)}"
        f"{' · Session ' + html.escape(evidence.session_id) if evidence.session_id else ''}</p>"
        f"<details><summary>Why this contributes</summary><p>{rationale}</p>"
        f"<p>Answered range: {evidence.minimum:g} to {evidence.maximum:g}; impact from midpoint: "
        f"{evidence.impact:+g}</p></details>"
        "</article>"
    )


def _measure_card(item: AttributeScore) -> str:
    score = item.normalized_score
    width = 0 if score is None else score
    score_text = _score_text(score)
    sources = "".join(
        "<tr>"
        f"<td>{html.escape(source.node_title)}</td>"
        f"<td>{_score_text(source.normalized_score)}</td>"
        f"<td>{source.completeness:.1f}%</td>"
        f"<td>{_freshness_text(source.review_summary.freshness)}</td>"
        f"<td>{source.review_summary.current_count}</td>"
        f"<td>{source.review_summary.due_count}</td>"
        f"<td>{source.review_summary.untracked_count}</td>"
        f"<td>{source.review_summary.unanswered_count}</td>"
        f"<td>{source.evidence_count}</td>"
        "</tr>"
        for source in item.source_breakdown
    )
    supporting = "".join(
        _evidence_card(evidence, kind="support") for evidence in item.supporting_evidence
    )
    limiting = "".join(
        _evidence_card(evidence, kind="limit") for evidence in item.limiting_evidence
    )
    unanswered = "".join(
        _evidence_card(evidence, kind="unanswered") for evidence in item.unanswered_evidence[:5]
    )
    return (
        '<article class="measure">'
        '<header class="measure-header">'
        "<div>"
        f'<p class="badge">{html.escape(item.subject_scope.value)} · '
        f"{html.escape(item.attribute_class.value.replace('_', ' '))}</p>"
        f"<h3>{html.escape(item.title)}</h3>"
        f"<p>{html.escape(item.interpretation)}</p>"
        "</div>"
        f'<strong class="score">{score_text}</strong>'
        "</header>"
        '<div class="track"><div class="fill" '
        f'style="width:{width:.2f}%"></div></div>'
        f"<p><small>{item.completeness:.1f}% complete · {item.answered_count}/"
        f"{item.question_count} answered · {item.primary_evidence_count} primary · "
        f"{item.secondary_evidence_count} secondary</small></p>"
        f'<p class="review-meta">{_review_summary_text(item.review_summary)}</p>'
        "<details open><summary>Source breakdown</summary>"
        '<div class="table-wrap"><table><thead><tr><th>Source</th><th>Score</th>'
        "<th>Complete</th><th>Freshness</th><th>Current</th><th>Due</th><th>Untracked</th>"
        f"<th>Unanswered</th><th>Evidence</th></tr></thead><tbody>{sources}</tbody></table></div>"
        "</details>"
        '<div class="evidence-grid">'
        f"<section><h4>Strongest support</h4>{supporting or '<p>None yet.</p>'}</section>"
        f"<section><h4>Largest constraints</h4>{limiting or '<p>None yet.</p>'}</section>"
        f"<section><h4>Unanswered evidence</h4>{unanswered or '<p>None.</p>'}</section>"
        "</div></article>"
    )


def _recent_review_evidence(scorecard: WorkspaceScorecard) -> str:
    by_question: dict[str, ScoreEvidence] = {}
    for attribute in scorecard.attribute_scores:
        for evidence in attribute.evidence:
            if evidence.latest_event_kind is None or evidence.latest_event_kind.value not in {
                "changed",
                "reaffirmed",
            }:
                continue
            existing = by_question.get(evidence.question_id)
            if existing is None or (evidence.last_reviewed_at or "") > (
                existing.last_reviewed_at or ""
            ):
                by_question[evidence.question_id] = evidence
    recent = sorted(
        by_question.values(),
        key=lambda item: (item.last_reviewed_at or "", item.question_id),
        reverse=True,
    )[:12]
    return "".join(_evidence_card(item, kind="recent") for item in recent)


def _technical_ledger(scorecard: WorkspaceScorecard) -> str:
    rows = "".join(
        "<tr>"
        f"<td>{html.escape(attribute.title)}</td>"
        f"<td>{html.escape(evidence.node_title)}</td>"
        f"<td>{html.escape(evidence.question_text)}</td>"
        f"<td>{html.escape(evidence.answer.value)}</td>"
        f"<td>{html.escape(evidence.role.value)}</td>"
        f"<td>{_points(evidence.contribution)}</td>"
        f"<td>{html.escape(evidence.review_status.value.replace('_', ' ').title())}</td>"
        f"<td>{_timestamp_text(evidence.last_reviewed_at)}</td>"
        f"<td>{_timestamp_text(evidence.due_at, empty='Not scheduled')}</td>"
        f"<td>{_latest_event_text(evidence)}</td>"
        f"<td>{_session_text(evidence)}</td>"
        f"<td>{html.escape(evidence.rationale or 'Not recorded')}</td>"
        "</tr>"
        for attribute in scorecard.attribute_scores
        for evidence in attribute.evidence
    )
    return (
        '<div class="table-wrap"><table><thead><tr><th>Measure</th><th>Node</th>'
        "<th>Question</th><th>Answer</th><th>Role</th><th>Points</th><th>Review status</th>"
        "<th>Last reviewed</th><th>Due date</th><th>Latest event</th><th>Session</th>"
        f"<th>Rationale</th></tr></thead><tbody>{rows}</tbody></table></div>"
    )


def _review_overview(summary: ReviewSummary) -> str:
    counts = (
        ("Current", summary.current_count),
        ("Due", summary.due_count),
        ("Unanswered", summary.unanswered_count),
        ("Untracked", summary.untracked_count),
        ("Unscheduled", summary.unscheduled_count),
    )
    cards = "".join(
        f'<article class="review-count"><strong>{value}</strong><span>{label}</span></article>'
        for label, value in counts
    )
    if summary.most_overdue_days is None:
        most_overdue = "None"
    else:
        suffix = "" if summary.most_overdue_days == 1 else "s"
        most_overdue = f"{summary.most_overdue_days} day{suffix}"
    return (
        f'<p class="freshness"><strong>Freshness {_freshness_text(summary.freshness)}</strong></p>'
        f'<div class="review-counts">{cards}</div>'
        '<p class="review-meta">'
        f"Next due: {_timestamp_text(summary.earliest_due_at, empty='Not scheduled')} · "
        f"Most overdue: {most_overdue}</p>"
    )


def render_scorecard_html(scorecard: WorkspaceScorecard) -> str:
    path = " / ".join(html.escape(part) for part in scorecard.node_path)
    score_by_id = {item.attribute_id: item for item in scorecard.attribute_scores}
    insight_cards = "".join(
        '<article class="insight">'
        f'<p class="badge">{html.escape(insight.kind.value.replace("_", " "))}</p>'
        f"<h3>{html.escape(insight.title)}</h3>"
        f"<p>{html.escape(insight.summary)}</p>"
        "</article>"
        for insight in scorecard.insights
    )
    concept_sections = "".join(
        '<section class="concept">'
        f"<h3>{html.escape(group.title)}</h3>"
        '<div class="concept-measures">'
        + "".join(
            '<div class="concept-measure">'
            f"<strong>{html.escape(score_by_id[measure_id].title)}</strong>"
            f"<span>{_score_text(score_by_id[measure_id].normalized_score)}</span>"
            f"<small>{html.escape(score_by_id[measure_id].subject_scope.value)}</small>"
            "</div>"
            for measure_id in group.measure_ids
            if measure_id in score_by_id
        )
        + "</div></section>"
        for group in scorecard.concept_groups
    )
    measures = "".join(_measure_card(item) for item in scorecard.attribute_scores)
    recent_review = _recent_review_evidence(scorecard)
    recent_review_content = (
        recent_review or '<p class="empty">No tracked changes or reaffirmations yet.</p>'
    )
    technical_ledger = _technical_ledger(scorecard)
    progress = (
        f"{scorecard.answered_question_count}/{scorecard.question_count} questions answered"
        f" · {scorecard.completeness:.1f}% complete"
    )
    revision_details = (
        f"Workspace revision {scorecard.workspace_revision}; responses revision "
        f"{scorecard.responses_revision}; generated {html.escape(scorecard.generated_at)}"
    )
    empty_insights = "<p>Answer more questions to generate evidence-linked meaning.</p>"
    empty_concepts = "<p>No scoped concepts apply yet.</p>"
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Scorecard — {path}</title>
<style>
:root {{ color-scheme: light dark; font-family: Inter, system-ui, sans-serif; }}
body {{ max-width: 1180px; margin: 0 auto; padding: 2rem; line-height: 1.5; }}
header.hero {{ border-bottom: 1px solid #8886; margin-bottom: 1.5rem; }}
.grid {{ display: grid; grid-template-columns: minmax(280px, 380px) 1fr; gap: 2rem; }}
.radar {{ width: 100%; max-width: 380px; overflow: visible; }}
.ring {{ fill: none; stroke: #8885; }}
.axes line {{ stroke: #8886; }}
.profile {{ fill: #4f7cff44; stroke: currentColor; stroke-width: 2; }}
.labels text {{ fill: currentColor; font-size: 10px; }}
.badge {{ text-transform: uppercase; letter-spacing: .08em; font-size: .72rem; opacity: .72; }}
.insights, .concept-measures, .evidence-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
  gap: 1rem;
}}
.insight, .concept, .measure, .evidence-card {{
  border: 1px solid #8886;
  border-radius: .75rem;
  padding: 1rem;
}}
.concept {{ margin: 1rem 0; }}
.concept-measure {{
  display: grid;
  gap: .25rem;
  padding: .7rem;
  background: #8881;
  border-radius: .5rem;
}}
.measure {{ margin: 1.25rem 0; }}
.measure-header {{ display: flex; justify-content: space-between; gap: 1rem; align-items: start; }}
.score {{ font-size: 2rem; }}
.track {{ height: .7rem; background: #8884; border-radius: 999px; overflow: hidden; }}
.fill {{ height: 100%; background: currentColor; opacity: .72; }}
.evidence-card {{ padding: .75rem; }}
.evidence-card.support {{ border-inline-start: .35rem solid #4a7; }}
.evidence-card.limit {{ border-inline-start: .35rem solid #c65; }}
.evidence-card.unanswered {{ border-inline-start: .35rem solid #999; }}
.evidence-card.recent {{ border-inline-start: .35rem solid #5876d8; }}
.review-counts {{ display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: .75rem; }}
.review-count {{ display: grid; gap: .2rem; padding: .75rem; border: 1px solid #8886;
  border-radius: .6rem; text-align: center; }}
.review-count strong {{ font-size: 1.35rem; }}
.review-meta {{ opacity: .78; font-size: .86rem; overflow-wrap: anywhere; }}
.freshness {{ font-size: 1.15rem; }}
.notice {{ border: 1px solid #8886; padding: 1rem; border-radius: .6rem; }}
table {{ width: 100%; border-collapse: collapse; margin-top: .75rem; }}
th, td {{ text-align: left; padding: .4rem; border-bottom: 1px solid #8884; vertical-align: top; }}
.table-wrap {{ max-width: 100%; overflow-x: auto; }}
details {{ margin: .75rem 0; }}
@media (max-width: 760px) {{
  .grid {{ grid-template-columns: 1fr; }}
  body {{ padding: 1rem; }}
  .measure-header {{ display: block; }}
  .review-counts {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
}}
@media print {{
  body {{ max-width: none; padding: 0; }}
  details {{ display: block; }}
  .table-wrap {{ overflow: visible; }}
  tr {{ break-inside: avoid; }}
}}
</style>
</head>
<body>
<header class="hero">
<p>True/False Processor scoped scorecard</p>
<h1>{path}</h1>
<p>{progress}</p>
<p><small>{revision_details}</small></p>
</header>
<section>
<h2>Meaning summary</h2>
<div class="insights">{insight_cards or empty_insights}</div>
</section>
<section>
<h2>Review freshness and evidence state</h2>
{_review_overview(scorecard.review_summary)}
<p class="notice">Freshness describes scheduled review recency, not truth or accuracy.</p>
</section>
<section class="grid">
<div>{_radar_svg(scorecard)}</div>
<div><h2>Concept families</h2>{concept_sections or empty_concepts}</div>
</section>
<section>
<h2>Scoped measures</h2>
{measures or '<p class="empty">No measures apply to this scope yet.</p>'}
</section>
<section>
<h2>Recently changed or reaffirmed evidence</h2>
<div class="evidence-grid">{recent_review_content}</div>
</section>
<section>
<h2>Full technical evidence ledger</h2>
{technical_ledger}
</section>
<p class="notice">{html.escape(scorecard.to_dict()["notice"])}</p>
</body>
</html>
"""


def export_scorecard(
    scorecard: WorkspaceScorecard,
    path: str | Path,
    *,
    format: str,
) -> Path:
    if format == "json":
        return atomic_write_text(path, render_scorecard_json(scorecard))
    if format == "html":
        return atomic_write_text(path, render_scorecard_html(scorecard))
    raise ValueError("scorecard format must be json or html")
