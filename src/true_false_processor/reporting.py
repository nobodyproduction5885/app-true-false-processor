from __future__ import annotations

import json
from pathlib import Path

from .io_utils import atomic_write_text
from .models import EvaluationRun, Report, utc_now


def build_report(run: EvaluationRun) -> Report:
    lines = [
        f"# Evaluation report: {run.questionnaire_id}",
        "",
        f"- Run ID: `{run.id}`",
        f"- Questionnaire version: `{run.questionnaire_version}`",
        f"- Rule version: `{run.rules_version}`",
        f"- Purpose: {run.questionnaire_purpose or 'Not recorded in legacy run.'}",
        f"- High-stakes: `{str(run.high_stakes).lower()}`",
        f"- Raw answers retained: `{str(run.raw_answers_retained).lower()}`",
        f"- Completed: `{run.completed_at}`",
        "",
        f"> {run.decision_support_notice}",
        "",
    ]

    if run.governance_review is not None:
        review = run.governance_review
        lines.extend(
            [
                "## Questionnaire governance review",
                "",
                f"- Reviewer: `{review.reviewer_id}`",
                f"- Reviewed: `{review.reviewed_at}`",
                f"- Retention policy: {review.retention_policy}",
                "- Protected-attribute review: `completed`",
                "- Proxy-discrimination review: `completed`",
                "- Data-minimization review: `completed`",
                "- Automatic consequential action: `prohibited`",
            ]
        )
        if review.notes:
            lines.append(f"- Notes: {review.notes}")
        lines.append("")

    lines.append("## Engine outcomes")
    if run.outcomes:
        for outcome in run.outcomes:
            lines.extend(
                [
                    f"### {outcome.title}",
                    "",
                    f"- ID: `{outcome.id}`",
                    f"- Status: `{outcome.status}`",
                    f"- Severity: `{outcome.severity}`",
                    "",
                    outcome.summary,
                    "",
                ]
            )
    else:
        lines.extend(["No rules produced an outcome.", ""])

    lines.append("## Data-quality issues")
    if run.issues:
        lines.extend(f"- {issue}" for issue in run.issues)
    else:
        lines.append("- None detected.")
    lines.extend(["", "## Rule explanations"])
    for explanation in run.explanations:
        state = "MATCHED" if explanation.matched else "NOT MATCHED"
        lines.extend([f"### {explanation.rule_id}: {state}", "", explanation.summary, ""])
        for evidence in explanation.evidence:
            lines.append(
                f"- `{evidence.question_id}`: actual `{evidence.actual.value}`, "
                f"expected `{evidence.expected.value}`, matched `{str(evidence.matched).lower()}`"
            )
        lines.append("")

    lines.extend(
        [
            "## Human review decisions",
            "",
            (
                "Human decisions are separate audit records. They do not rewrite the "
                "engine outcomes, normalized answers, rules, or evidence above."
            ),
            "",
        ]
    )
    if run.overrides:
        for override in run.overrides:
            lines.extend(
                [
                    f"### Outcome `{override.outcome_id}`: {override.decision.value.upper()}",
                    "",
                    f"- Reviewer: `{override.reviewer_id}`",
                    f"- Reviewed: `{override.reviewed_at}`",
                    f"- Reason: {override.reason}",
                    "",
                ]
            )
    else:
        lines.extend(["No human review decision records were supplied.", ""])

    summary = (
        f"{len(run.outcomes)} engine outcome(s), {len(run.issues)} issue(s), "
        f"{len(run.overrides)} human review decision(s)"
    )
    return Report(
        run_id=run.id,
        generated_at=utc_now(),
        title=f"Evaluation report for {run.questionnaire_id}",
        summary=summary,
        outcome_count=len(run.outcomes),
        issue_count=len(run.issues),
        content="\n".join(lines).rstrip() + "\n",
    )


def save_report(report: Report, output_dir: str | Path) -> tuple[Path, Path]:
    directory = Path(output_dir)
    markdown_path = directory / f"report-{report.run_id}.md"
    json_path = directory / f"report-{report.run_id}.json"
    atomic_write_text(markdown_path, report.content)
    atomic_write_text(
        json_path,
        json.dumps(report.to_dict(), indent=2, sort_keys=True) + "\n",
    )
    return markdown_path, json_path
