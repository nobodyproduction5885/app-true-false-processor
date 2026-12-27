from __future__ import annotations

import html
import json
import re
from typing import Any, TypeAlias, cast

from .workspace_follow_through import (
    NON_CAUSALITY_NOTICE,
    FollowThroughOrigin,
    FollowThroughRecord,
    FollowThroughRecordType,
    FollowThroughStatus,
    compare_longitudinal_measure,
)
from .workspace_follow_through_store import WorkspaceFollowThroughService
from .workspace_longitudinal import (
    build_longitudinal_measure_series,
    build_project_comparison_matrix,
)
from .workspace_models import MeaningWorkspace, WorkspaceResponses
from .workspace_scoring import build_workspace_scorecard
from .workspace_snapshots import list_workspace_snapshots

_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_EXTERNAL_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,127}$")
_INSIGHT_REFERENCE = re.compile(
    r"^insight:[a-z0-9_]+:(?:[a-z0-9][a-z0-9_-]{0,63}|none):"
    r"(?:[a-z0-9][a-z0-9_-]{0,127}(?:,[a-z0-9][a-z0-9_-]{0,127})*|none)$"
)
Query: TypeAlias = dict[str, list[str]]


class FollowThroughRequestError(ValueError):
    """A fixed, audited client diagnostic that is safe to return over HTTP."""


def _reject_unknown_fields(payload: dict[str, Any], allowed: set[str]) -> None:
    unknown = sorted(set(payload) - allowed)
    if unknown:
        raise FollowThroughRequestError("request contains unsupported fields")


def _reject_unknown_query(query: Query, allowed: set[str]) -> None:
    unknown = sorted(set(query) - allowed)
    if unknown:
        raise FollowThroughRequestError("query contains unsupported fields")


def _query_value(
    query: Query,
    key: str,
    *,
    required: bool = False,
) -> str | None:
    values = query.get(key, [])
    if len(values) > 1:
        raise FollowThroughRequestError(f"{key} must be supplied at most once")
    value = values[0].strip() if values else ""
    if required and not value:
        raise FollowThroughRequestError(f"{key} must be a non-empty string")
    return value or None


def _required_string(payload: dict[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise FollowThroughRequestError(f"{key} must be a non-empty string")
    return value.strip()


def _optional_string(payload: dict[str, Any], key: str) -> str | None:
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise FollowThroughRequestError(f"{key} must be a string or null")
    return value.strip() or None


def _structured_id(value: str, label: str, *, external: bool = False) -> str:
    pattern = _EXTERNAL_ID if external else _ID
    if not pattern.fullmatch(value):
        raise FollowThroughRequestError(f"{label} must be a path-free structured identifier")
    return value


def _required_id(payload: dict[str, Any], key: str, *, external: bool = False) -> str:
    return _structured_id(_required_string(payload, key), key, external=external)


def _optional_id(payload: dict[str, Any], key: str, *, external: bool = False) -> str | None:
    value = _optional_string(payload, key)
    return _structured_id(value, key, external=external) if value is not None else None


def _query_id(
    query: Query,
    key: str,
    *,
    required: bool = False,
    external: bool = False,
) -> str | None:
    value = _query_value(query, key, required=required)
    return _structured_id(value, key, external=external) if value is not None else None


def _required_revision(payload: dict[str, Any]) -> int:
    value = payload.get("expected_revision")
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise FollowThroughRequestError("expected_revision must be a positive integer")
    return value


def _string_array(
    payload: dict[str, Any],
    key: str,
    *,
    identifiers: bool = False,
    external_identifiers: bool = False,
) -> tuple[str, ...]:
    value = payload.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise FollowThroughRequestError(f"{key} must be a JSON array of strings")
    if identifiers and any(not item.strip() for item in value):
        raise FollowThroughRequestError(f"{key} must not contain blank identifiers")
    normalized = tuple(dict.fromkeys(item.strip() for item in value if item.strip()))
    if identifiers:
        for item in normalized:
            _structured_id(item, key, external=external_identifiers)
    return normalized


def _insight_reference(payload: dict[str, Any], key: str) -> str | None:
    value = _optional_string(payload, key)
    if value is not None and not _INSIGHT_REFERENCE.fullmatch(value):
        raise FollowThroughRequestError(f"{key} must be a deterministic insight reference")
    return value


def _review_session_links(payload: dict[str, Any]) -> tuple[str, ...]:
    singular_present = "linked_review_session_id" in payload
    plural_present = "linked_review_session_ids" in payload
    singular = (
        _optional_id(payload, "linked_review_session_id", external=True)
        if singular_present
        else None
    )
    plural = (
        _string_array(
            payload,
            "linked_review_session_ids",
            identifiers=True,
            external_identifiers=True,
        )
        if plural_present
        else ()
    )
    if singular_present and plural_present and singular is not None:
        if not plural or plural[0] != singular:
            raise FollowThroughRequestError("singular and plural review-session links must agree")
    return plural if plural_present else ((singular,) if singular is not None else ())


def _origin(has_browser_origin: bool) -> FollowThroughOrigin:
    return FollowThroughOrigin.BROWSER if has_browser_origin else FollowThroughOrigin.API


def _follow_through_status(value: str, *, label: str = "status") -> FollowThroughStatus:
    try:
        return FollowThroughStatus(value)
    except ValueError:
        raise FollowThroughRequestError(
            f"{label} must be a supported follow-through status"
        ) from None


def _follow_through_record_type(
    value: str,
    *,
    label: str = "record_type",
) -> FollowThroughRecordType:
    try:
        return FollowThroughRecordType(value)
    except ValueError:
        raise FollowThroughRequestError(
            f"{label} must be a supported follow-through record type"
        ) from None


def _snapshot_documents(
    service: WorkspaceFollowThroughService,
    *,
    workspace: MeaningWorkspace,
    responses: WorkspaceResponses,
) -> tuple[dict[str, Any], ...]:
    store = service.store.workspace_store
    return tuple(
        snapshot.to_dict()
        for snapshot, _path in list_workspace_snapshots(
            store,
            workspace=workspace,
            responses=responses,
        )
    )


def _record_matches(
    record: FollowThroughRecord,
    *,
    search: str | None,
    attribute_id: str | None,
    question_id: str | None,
) -> bool:
    if attribute_id is not None and attribute_id not in record.linked_attribute_ids:
        return False
    if question_id is not None and question_id not in record.linked_question_ids:
        return False
    if search is None:
        return True
    needle = search.casefold()
    values = (
        record.id,
        record.title,
        record.description,
        record.rationale,
        record.resolution_note,
        *record.tags,
    )
    return any(needle in value.casefold() for value in values)


def _filtered_records(
    records: tuple[FollowThroughRecord, ...],
    query: Query,
) -> tuple[FollowThroughRecord, ...]:
    status_value = _query_value(query, "status")
    type_value = _query_value(query, "type")
    node_id = _query_id(query, "node_id")
    attribute_id = _query_id(query, "attribute_id")
    question_id = _query_id(query, "question_id")
    search = _query_value(query, "q")
    status = _follow_through_status(status_value) if status_value else None
    record_type = _follow_through_record_type(type_value, label="type") if type_value else None
    return tuple(
        sorted(
            (
                record
                for record in records
                if (status is None or record.status is status)
                and (record_type is None or record.record_type is record_type)
                and (node_id is None or record.node_id == node_id)
                and _record_matches(
                    record,
                    search=search,
                    attribute_id=attribute_id,
                    question_id=question_id,
                )
            ),
            key=lambda item: (item.status.value, item.updated_at, item.id),
        )
    )


def _snapshot_summary(snapshot: dict[str, Any] | None) -> dict[str, Any] | None:
    if snapshot is None:
        return None
    return {
        "snapshot_id": snapshot["snapshot_id"],
        "label": snapshot.get("label", snapshot["snapshot_id"]),
        "created_at": snapshot["created_at"],
        "node_id": snapshot["node_id"],
        "node_path": snapshot.get("node_path", []),
        "workspace_revision": snapshot["workspace_revision"],
        "responses_revision": snapshot["responses_revision"],
    }


def _project_matrix_document(
    service: WorkspaceFollowThroughService,
    attribute_ids: tuple[str, ...] | None = None,
    *,
    workspace: MeaningWorkspace | None = None,
    responses: WorkspaceResponses | None = None,
) -> dict[str, Any]:
    store = service.store.workspace_store
    if (workspace is None) != (responses is None):
        raise FollowThroughRequestError(
            "workspace and responses matrix context must be supplied together"
        )
    if workspace is None or responses is None:
        workspace, responses = store.load()
    project_nodes = tuple(
        node for node in workspace.nodes if node.kind.value == "project" and not node.archived
    )
    scorecards = tuple(
        build_workspace_scorecard(workspace, responses, node_id=node.id).to_dict()
        for node in project_nodes
    )
    return {
        "workspace_revision": workspace.revision,
        "responses_revision": responses.revision,
        "matrix": build_project_comparison_matrix(
            scorecards,
            attribute_ids=attribute_ids,
        ).to_dict(),
    }


def build_follow_through_export(
    service: WorkspaceFollowThroughService,
    query: Query | None = None,
) -> dict[str, Any]:
    """Build the canonical source-linked, non-causal follow-through report."""

    selected_query = dict(query or {})
    _reject_unknown_query(
        selected_query,
        {
            "record_id",
            "status",
            "type",
            "node_id",
            "attribute_id",
            "question_id",
            "q",
            "include_project_matrix",
            "format",
        },
    )
    format_name = _query_value(selected_query, "format")
    if format_name not in {None, "json", "html"}:
        raise FollowThroughRequestError("format must be json or html")
    record_id = _query_id(selected_query, "record_id")
    document, workspace, responses = service.store.load_with_context()
    filtered_records = _filtered_records(document.records, selected_query)
    records: tuple[FollowThroughRecord, ...]
    if record_id is not None:
        record = service._record_by_id(document, record_id)
        records = (record,) if any(item.id == record_id for item in filtered_records) else ()
    else:
        records = filtered_records

    nodes = {item.id: item for item in workspace.nodes}
    attributes = {item.id: item for item in workspace.attributes}
    questions = {item.id: item for item in workspace.questions}
    snapshots = _snapshot_documents(
        service,
        workspace=workspace,
        responses=responses,
    )
    snapshots_by_id = {str(item["snapshot_id"]): item for item in snapshots}
    exported_records: list[dict[str, Any]] = []
    selected_ids = {item.id for item in records}
    selected_events = tuple(event for event in document.events if event.record_id in selected_ids)
    for record in records:
        baseline = snapshots_by_id.get(record.baseline_snapshot_id or "")
        follow_up = snapshots_by_id.get(record.follow_up_snapshot_id or "")
        comparisons = []
        if baseline is not None and follow_up is not None:
            for attribute_id in record.linked_attribute_ids:
                comparisons.append(
                    compare_longitudinal_measure(
                        baseline,
                        follow_up,
                        attribute_id=attribute_id,
                        follow_through_record_ids=(record.id,),
                        response_events=tuple(item.to_dict() for item in responses.events),
                        event_history_start_revision=responses.event_history_start_revision,
                    ).to_dict()
                )
        node = nodes.get(record.node_id)
        linked_events = tuple(event for event in selected_events if event.record_id == record.id)
        enriched = record.to_dict()
        enriched.update(
            {
                "linked_node": node.to_dict() if node is not None else None,
                "linked_measures": [
                    attributes[item].to_dict()
                    for item in record.linked_attribute_ids
                    if item in attributes
                ],
                "linked_questions": [
                    questions[item].to_dict()
                    for item in record.linked_question_ids
                    if item in questions
                ],
                "events": [item.to_dict() for item in linked_events],
                "observations": [
                    item.to_dict()
                    for item in linked_events
                    if item.kind.value == "observation_added"
                ],
                "baseline_snapshot": _snapshot_summary(baseline),
                "follow_up_snapshot": _snapshot_summary(follow_up),
                "comparisons": comparisons,
            }
        )
        exported_records.append(enriched)

    include_matrix = _query_value(selected_query, "include_project_matrix")
    if include_matrix not in {None, "true", "false"}:
        raise FollowThroughRequestError("include_project_matrix must be true or false")
    matrix_attribute_id = _query_id(selected_query, "attribute_id")
    attribute_ids = (matrix_attribute_id,) if matrix_attribute_id is not None else None
    matrix = (
        _project_matrix_document(
            service,
            attribute_ids,
            workspace=workspace,
            responses=responses,
        )["matrix"]
        if include_matrix == "true"
        else None
    )
    return {
        "export_version": "1.0",
        "workspace_id": workspace.id,
        "workspace_revision": workspace.revision,
        "responses_revision": responses.revision,
        "follow_through_revision": document.revision,
        "generated_from_updated_at": document.updated_at,
        "record_count": len(exported_records),
        "records": exported_records,
        "events": [item.to_dict() for item in selected_events],
        "project_matrix": matrix,
        "notice": NON_CAUSALITY_NOTICE,
    }


def render_follow_through_json(document: dict[str, Any]) -> str:
    return json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def render_follow_through_html(document: dict[str, Any]) -> str:
    """Render a safely escaped, script-free, external-asset-free printable report."""

    def escape(value: object) -> str:
        return html.escape(str(value), quote=True)

    def snapshot_details(snapshot: dict[str, Any] | None, label: str) -> str:
        if snapshot is None:
            return f"<p><strong>{escape(label)}:</strong> Not linked.</p>"
        return (
            f"<p><strong>{escape(label)}:</strong> "
            f"{escape(snapshot.get('label', snapshot.get('snapshot_id', '')))} · "
            f"<code>{escape(snapshot.get('snapshot_id', ''))}</code><br>"
            f"Created {escape(snapshot.get('created_at', ''))}; "
            f"source node <code>{escape(snapshot.get('node_id', ''))}</code>; "
            f"workspace revision {escape(snapshot.get('workspace_revision', ''))}; "
            f"responses revision {escape(snapshot.get('responses_revision', ''))}.</p>"
        )

    def definition_compatible(comparison: dict[str, Any]) -> bool:
        return comparison.get("previous_definition_sha256") == comparison.get(
            "current_definition_sha256"
        )

    sections: list[str] = []
    records = cast(list[dict[str, Any]], document.get("records", []))
    for record in records:
        node = cast(dict[str, Any], record.get("linked_node") or {})
        measures = cast(list[dict[str, Any]], record.get("linked_measures", []))
        questions = cast(list[dict[str, Any]], record.get("linked_questions", []))
        events = cast(list[dict[str, Any]], record.get("events", []))
        comparisons = cast(list[dict[str, Any]], record.get("comparisons", []))
        link_items = (
            "".join(
                f"<li><strong>{escape(item.get('title', item.get('id', '')))}</strong> "
                f"<code>{escape(item.get('id', ''))}</code></li>"
                for item in measures
            )
            or "<li>No linked measures.</li>"
        )
        question_items = (
            "".join(
                f"<li>{escape(item.get('text', item.get('id', '')))} "
                f"<code>{escape(item.get('id', ''))}</code></li>"
                for item in questions
            )
            or "<li>No linked questions.</li>"
        )
        event_items = (
            "".join(
                f"<li><time>{escape(item.get('occurred_at', ''))}</time> — "
                f"<strong>{escape(item.get('kind', ''))}</strong> — "
                f"{escape(item.get('note', ''))}</li>"
                for item in events
            )
            or "<li>No events.</li>"
        )
        comparison_items = (
            "".join(
                "<li>"
                f"{escape(item.get('title', item.get('attribute_id', '')))}: "
                f"score {escape(item.get('previous_score'))} → "
                f"{escape(item.get('current_score'))} "
                f"(Δ {escape(item.get('score_delta'))}); "
                f"completeness Δ {escape(item.get('completeness_delta'))}; "
                f"freshness Δ {escape(item.get('freshness_delta'))}; "
                f"due Δ {escape(item.get('due_count_delta'))}; "
                f"unanswered Δ {escape(item.get('unanswered_count_delta'))}; "
                f"evidence Δ {escape(item.get('evidence_count_delta'))}; "
                f"direction {escape(item.get('direction', ''))}; "
                f"definition compatible {escape(definition_compatible(item))}; "
                f"comparable {escape(item.get('comparable', False))}. "
                f"{escape(item.get('reason', ''))}"
                "</li>"
                for item in comparisons
            )
            or "<li>No comparable baseline/follow-up measure pair is linked.</li>"
        )
        baseline = cast(dict[str, Any] | None, record.get("baseline_snapshot"))
        follow_up = cast(dict[str, Any] | None, record.get("follow_up_snapshot"))
        sections.append(
            "<article>"
            f"<h2>{escape(record.get('title', 'Untitled record'))}</h2>"
            f"<p><strong>ID:</strong> <code>{escape(record.get('id', ''))}</code> · "
            f"<strong>Type:</strong> {escape(record.get('record_type', ''))} · "
            f"<strong>Status:</strong> {escape(record.get('status', ''))}</p>"
            f"<p><strong>Hierarchy:</strong> {escape(node.get('title', record.get('node_id', '')))}"
            f" · <strong>Target:</strong> {escape(record.get('target_date') or 'None')}</p>"
            f"<p><strong>Created:</strong> {escape(record.get('created_at', ''))} · "
            f"<strong>Updated:</strong> {escape(record.get('updated_at', ''))}</p>"
            f"<p>{escape(record.get('description', ''))}</p>"
            f"<h3>Rationale</h3><p>{escape(record.get('rationale', ''))}</p>"
            f"<h3>Linked measures</h3><ul>{link_items}</ul>"
            f"<h3>Linked questions</h3><ul>{question_items}</ul>"
            f"<h3>Event timeline and observations</h3><ol>{event_items}</ol>"
            "<h3>Snapshot evidence</h3>"
            f"{snapshot_details(baseline, 'Baseline')}"
            f"{snapshot_details(follow_up, 'Follow-up')}"
            f"<h3>Comparable differences</h3><ul>{comparison_items}</ul>"
            f"<p class=notice>{escape(document.get('notice', NON_CAUSALITY_NOTICE))}</p>"
            "</article>"
        )
    matrix = document.get("project_matrix")
    matrix_section = ""
    if matrix is not None:
        matrix_section = (
            "<section><h2>Project comparison matrix</h2><pre>"
            + escape(json.dumps(matrix, indent=2, sort_keys=True, ensure_ascii=False))
            + "</pre></section>"
        )
    body = "".join(sections) or "<p>No follow-through records matched this export.</p>"
    return (
        "<!doctype html><html lang=en><head><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1'>"
        "<title>Follow-through evidence report</title><style>"
        ":root{font-family:system-ui,sans-serif;color:#182026;background:#fff}"
        "body{max-width:74rem;margin:auto;padding:2rem;line-height:1.5}"
        "article,section{border:1px solid #ccd5dc;border-radius:.5rem;padding:1.25rem;"
        "margin:1rem 0;break-inside:avoid}code,pre{overflow-wrap:anywhere;white-space:pre-wrap}"
        ".notice{border-left:.3rem solid #6750a4;padding:.75rem;background:#f5f1ff}"
        "@media(max-width:40rem){body{padding:.75rem}article{padding:.8rem}}"
        "@media print{body{max-width:none;padding:0}article,section{border-color:#777}}"
        "</style></head><body><header><h1>Follow-through evidence report</h1>"
        f"<p>Workspace revision {escape(document.get('workspace_revision', ''))}; "
        f"responses revision {escape(document.get('responses_revision', ''))}; "
        f"follow-through revision {escape(document.get('follow_through_revision', ''))}.</p>"
        f"<p class=notice>{escape(document.get('notice', NON_CAUSALITY_NOTICE))}</p>"
        f"</header><main>{body}{matrix_section}</main></body></html>\n"
    )


class WorkspaceFollowThroughApi:
    """Path-free fixed-route payload adapter for follow-through browser APIs."""

    def __init__(self, service: WorkspaceFollowThroughService) -> None:
        self.service = service

    def list(self, query: Query) -> dict[str, Any]:
        _reject_unknown_query(
            query,
            {"status", "type", "node_id", "attribute_id", "question_id", "q"},
        )
        document = self.service.store.load()
        records = _filtered_records(document.records, query)
        counts = {
            status.value: sum(record.status is status for record in document.records)
            for status in FollowThroughStatus
        }
        return {
            "follow_through_revision": document.revision,
            "record_count": len(records),
            "status_counts": counts,
            "records": [item.to_dict() for item in records],
        }

    def show(self, record_id: str) -> dict[str, Any]:
        record_id = _structured_id(record_id, "record_id")
        document = self.service.store.load()
        record = self.service._record_by_id(document, record_id)
        events = [item for item in document.events if item.record_id == record_id]
        return {
            "follow_through_revision": document.revision,
            "record": record.to_dict(),
            "events": [item.to_dict() for item in events],
        }

    def timeline(self, query: Query) -> dict[str, Any]:
        _reject_unknown_query(query, {"record_id"})
        record_id = _query_id(query, "record_id")
        document = self.service.store.load()
        if record_id is not None:
            self.service._record_by_id(document, record_id)
        events = (
            [item for item in document.events if item.record_id == record_id]
            if record_id
            else list(document.events)
        )
        events.sort(key=lambda item: (item.follow_through_revision, item.id), reverse=True)
        return {
            "follow_through_revision": document.revision,
            "event_count": len(events),
            "events": [item.to_dict() for item in events],
        }

    def longitudinal(self, query: Query) -> dict[str, Any]:
        _reject_unknown_query(query, {"record_id", "attribute_id"})
        record_id = _query_id(query, "record_id")
        attribute_id = _query_id(query, "attribute_id")
        document, workspace, responses = self.service.store.load_with_context()
        records: tuple[FollowThroughRecord, ...] = document.records
        source_node_id: str | None = None
        if record_id is not None:
            record = self.service._record_by_id(document, record_id)
            records = (record,)
            if attribute_id is None:
                if len(record.linked_attribute_ids) != 1:
                    raise FollowThroughRequestError(
                        "attribute_id is required unless the record links exactly one measure"
                    )
                attribute_id = record.linked_attribute_ids[0]
            elif attribute_id not in record.linked_attribute_ids:
                raise FollowThroughRequestError("attribute_id is not linked to the selected record")
        if attribute_id is None:
            raise FollowThroughRequestError("attribute_id must be a non-empty string")
        available_snapshots = tuple(
            snapshot.to_dict()
            for snapshot, _path in list_workspace_snapshots(
                self.service.store.workspace_store,
                workspace=workspace,
                responses=responses,
            )
        )
        if record_id is not None:
            linked_ids = {
                item
                for item in (record.baseline_snapshot_id, record.follow_up_snapshot_id)
                if item is not None
            }
            linked_nodes = {
                str(snapshot["node_id"])
                for snapshot in available_snapshots
                if snapshot["snapshot_id"] in linked_ids
            }
            if len(linked_nodes) > 1:
                raise FollowThroughRequestError("linked snapshots use different source nodes")
            source_node_id = next(iter(linked_nodes), record.node_id)
        else:
            source_nodes = {
                str(snapshot["node_id"])
                for snapshot in available_snapshots
                if any(
                    isinstance(item, dict) and item.get("attribute_id") == attribute_id
                    for item in snapshot["scorecard"].get("attributes", [])
                )
            }
            if len(source_nodes) > 1:
                raise FollowThroughRequestError(
                    "record_id is required when a measure appears in multiple snapshot scopes"
                )
            source_node_id = next(iter(source_nodes), None)
        snapshots = tuple(
            snapshot
            for snapshot in available_snapshots
            if source_node_id is None or snapshot["node_id"] == source_node_id
        )
        series = build_longitudinal_measure_series(
            snapshots,
            attribute_id=attribute_id,
            follow_through_records=records,
            follow_through_events=document.events,
            response_events=tuple(item.to_dict() for item in responses.events),
            event_history_start_revision=responses.event_history_start_revision,
        )
        return {
            "workspace_revision": workspace.revision,
            "responses_revision": responses.revision,
            "follow_through_revision": document.revision,
            "series": series.to_dict(),
        }

    def project_matrix(self, query: Query) -> dict[str, Any]:
        _reject_unknown_query(query, {"attribute_id"})
        attribute_ids = tuple(
            _structured_id(value, "attribute_id") for value in query.get("attribute_id", [])
        )
        return _project_matrix_document(self.service, attribute_ids or None)

    def export(self, query: Query) -> dict[str, Any]:
        return build_follow_through_export(self.service, query)

    def create(self, payload: dict[str, Any], *, has_browser_origin: bool) -> dict[str, Any]:
        _reject_unknown_fields(
            payload,
            {
                "expected_revision",
                "record_id",
                "record_type",
                "node_id",
                "title",
                "description",
                "target_date",
                "linked_attribute_ids",
                "linked_question_ids",
                "linked_insight_id",
                "linked_review_session_id",
                "linked_review_session_ids",
                "rationale",
                "tags",
                "occurred_at",
            },
        )
        saved, record, event = self.service.create(
            expected_revision=_required_revision(payload),
            record_type=_follow_through_record_type(_required_string(payload, "record_type")),
            node_id=_required_id(payload, "node_id"),
            title=_required_string(payload, "title"),
            description=_optional_string(payload, "description") or "",
            target_date=_optional_string(payload, "target_date"),
            linked_attribute_ids=_string_array(payload, "linked_attribute_ids", identifiers=True),
            linked_question_ids=_string_array(payload, "linked_question_ids", identifiers=True),
            linked_insight_id=_insight_reference(payload, "linked_insight_id"),
            linked_review_session_id=_optional_id(
                payload, "linked_review_session_id", external=True
            ),
            linked_review_session_ids=_review_session_links(payload),
            rationale=_optional_string(payload, "rationale") or "",
            tags=_string_array(payload, "tags"),
            occurred_at=_optional_string(payload, "occurred_at"),
            origin=_origin(has_browser_origin),
            record_id=_optional_id(payload, "record_id"),
        )
        return {
            "follow_through_revision": saved.revision,
            "record": record.to_dict(),
            "event": event.to_dict(),
        }

    def update(self, payload: dict[str, Any], *, has_browser_origin: bool) -> dict[str, Any]:
        _reject_unknown_fields(
            payload,
            {"expected_revision", "record_id", "changes", "occurred_at"},
        )
        raw_changes = payload.get("changes")
        if not isinstance(raw_changes, dict):
            raise FollowThroughRequestError("changes must be a JSON object")
        allowed_changes = {
            "title",
            "description",
            "target_date",
            "linked_attribute_ids",
            "linked_question_ids",
            "linked_insight_id",
            "linked_review_session_id",
            "linked_review_session_ids",
            "rationale",
            "tags",
        }
        _reject_unknown_fields(raw_changes, allowed_changes)
        changes = dict(raw_changes)
        if "title" in changes:
            changes["title"] = _required_string(changes, "title")
        for key in ("description", "rationale"):
            if key in changes and not isinstance(changes[key], str):
                raise FollowThroughRequestError(f"changes.{key} must be a string")
        if "target_date" in changes:
            changes["target_date"] = _optional_string(changes, "target_date")
        for key in ("linked_attribute_ids", "linked_question_ids"):
            if key in changes:
                changes[key] = list(_string_array(changes, key, identifiers=True))
        if "tags" in changes:
            changes["tags"] = list(_string_array(changes, "tags"))
        if {
            "linked_review_session_id",
            "linked_review_session_ids",
        } & changes.keys():
            changes["linked_review_session_ids"] = list(_review_session_links(changes))
            changes.pop("linked_review_session_id", None)
        if "linked_insight_id" in changes:
            changes["linked_insight_id"] = _insight_reference(changes, "linked_insight_id")
        saved, record, event = self.service.update(
            _required_id(payload, "record_id"),
            expected_revision=_required_revision(payload),
            changes=changes,
            occurred_at=_optional_string(payload, "occurred_at"),
            origin=_origin(has_browser_origin),
        )
        return {
            "follow_through_revision": saved.revision,
            "record": record.to_dict(),
            "event": event.to_dict(),
        }

    def _transition(
        self,
        payload: dict[str, Any],
        *,
        operation: str,
        has_browser_origin: bool,
    ) -> dict[str, Any]:
        _reject_unknown_fields(
            payload,
            {"expected_revision", "record_id", "note", "occurred_at"},
        )
        method = getattr(self.service, operation)
        note = (
            _required_string(payload, "note")
            if operation in {"complete", "abandon"}
            else _optional_string(payload, "note") or ""
        )
        saved, record, event = method(
            _required_id(payload, "record_id"),
            expected_revision=_required_revision(payload),
            note=note,
            occurred_at=_optional_string(payload, "occurred_at"),
            origin=_origin(has_browser_origin),
        )
        return {
            "follow_through_revision": saved.revision,
            "record": record.to_dict(),
            "event": event.to_dict(),
        }

    def activate(self, payload: dict[str, Any], *, has_browser_origin: bool) -> dict[str, Any]:
        return self._transition(
            payload, operation="activate", has_browser_origin=has_browser_origin
        )

    def complete(self, payload: dict[str, Any], *, has_browser_origin: bool) -> dict[str, Any]:
        return self._transition(
            payload, operation="complete", has_browser_origin=has_browser_origin
        )

    def abandon(self, payload: dict[str, Any], *, has_browser_origin: bool) -> dict[str, Any]:
        return self._transition(payload, operation="abandon", has_browser_origin=has_browser_origin)

    def observe(self, payload: dict[str, Any], *, has_browser_origin: bool) -> dict[str, Any]:
        _reject_unknown_fields(
            payload,
            {"expected_revision", "record_id", "note", "occurred_at"},
        )
        saved, event = self.service.observe(
            _required_id(payload, "record_id"),
            expected_revision=_required_revision(payload),
            note=_required_string(payload, "note"),
            occurred_at=_optional_string(payload, "occurred_at"),
            origin=_origin(has_browser_origin),
        )
        return {
            "follow_through_revision": saved.revision,
            "event": event.to_dict(),
        }

    def link_snapshot(
        self,
        payload: dict[str, Any],
        *,
        has_browser_origin: bool,
    ) -> dict[str, Any]:
        _reject_unknown_fields(
            payload,
            {"expected_revision", "record_id", "snapshot_id", "slot", "note", "occurred_at"},
        )
        slot = _required_string(payload, "slot")
        if slot not in {"baseline", "follow_up"}:
            raise FollowThroughRequestError("slot must be baseline or follow_up")
        saved, record, event = self.service.link_snapshot(
            _required_id(payload, "record_id"),
            _required_id(payload, "snapshot_id", external=True),
            slot=slot,
            expected_revision=_required_revision(payload),
            note=_optional_string(payload, "note") or "",
            occurred_at=_optional_string(payload, "occurred_at"),
            origin=_origin(has_browser_origin),
        )
        return {
            "follow_through_revision": saved.revision,
            "record": record.to_dict(),
            "event": event.to_dict(),
        }
