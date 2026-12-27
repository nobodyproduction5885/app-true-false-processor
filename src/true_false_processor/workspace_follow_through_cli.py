from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .io_utils import atomic_write_text
from .workspace_follow_through import (
    FollowThroughOrigin,
    FollowThroughRecordType,
    FollowThroughStatus,
)
from .workspace_follow_through_http import (
    WorkspaceFollowThroughApi,
    build_follow_through_export,
    render_follow_through_html,
    render_follow_through_json,
)
from .workspace_follow_through_store import (
    FollowThroughStore,
    WorkspaceFollowThroughService,
)
from .workspace_store import WorkspaceStore

FOLLOW_THROUGH_COMMANDS = frozenset(
    {
        "follow-list",
        "follow-create",
        "follow-show",
        "follow-update",
        "follow-activate",
        "follow-complete",
        "follow-abandon",
        "follow-observe",
        "follow-link-snapshot",
        "follow-timeline",
        "follow-compare",
        "follow-export",
    }
)


def _render(document: object) -> str:
    return json.dumps(document, indent=2, sort_keys=True) + "\n"


def _write_or_print(document: object, output: str | None) -> None:
    rendered = _render(document)
    if output:
        atomic_write_text(output, rendered)
    else:
        print(rendered, end="")


def _json_document(path: str | Path) -> dict[str, Any]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return raw


def _add_output(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--output")


def _add_mutation_context(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--expected-revision", type=int, required=True)
    parser.add_argument("--occurred-at")
    _add_output(parser)


def add_follow_through_parsers(commands: argparse._SubParsersAction[Any]) -> None:
    listing = commands.add_parser("follow-list", help="List local human-authored follow-through")
    listing.add_argument("directory")
    listing.add_argument("--status", choices=tuple(item.value for item in FollowThroughStatus))
    listing.add_argument("--type", choices=tuple(item.value for item in FollowThroughRecordType))
    listing.add_argument("--node")
    _add_output(listing)

    create = commands.add_parser(
        "follow-create",
        help="Create one deliberate evidence-linked follow-through record",
    )
    create.add_argument("directory")
    create.add_argument("--record-id")
    create.add_argument(
        "--type",
        required=True,
        choices=tuple(item.value for item in FollowThroughRecordType),
    )
    create.add_argument("--node", required=True)
    create.add_argument("--title", required=True)
    create.add_argument("--description", default="")
    create.add_argument("--target-date")
    create.add_argument("--attribute", action="append", default=[])
    create.add_argument("--question", action="append", default=[])
    create.add_argument("--insight")
    create.add_argument("--review-session", action="append", default=[])
    create.add_argument("--rationale", default="")
    create.add_argument("--tag", action="append", default=[])
    _add_mutation_context(create)

    show = commands.add_parser("follow-show", help="Show one record and its event timeline")
    show.add_argument("directory")
    show.add_argument("record")
    _add_output(show)

    update = commands.add_parser("follow-update", help="Update editable record fields")
    update.add_argument("directory")
    update.add_argument("record")
    update.add_argument("changes", help="Path to a JSON object containing explicit field changes")
    _add_mutation_context(update)

    activate = commands.add_parser("follow-activate", help="Activate one planned record")
    activate.add_argument("directory")
    activate.add_argument("record")
    activate.add_argument("--note", default="")
    _add_mutation_context(activate)

    complete = commands.add_parser("follow-complete", help="Complete one planned or active record")
    complete.add_argument("directory")
    complete.add_argument("record")
    complete.add_argument("--note", required=True)
    _add_mutation_context(complete)

    abandon = commands.add_parser("follow-abandon", help="Abandon one planned or active record")
    abandon.add_argument("directory")
    abandon.add_argument("record")
    abandon.add_argument("--note", required=True)
    _add_mutation_context(abandon)

    observe = commands.add_parser("follow-observe", help="Append one human-authored observation")
    observe.add_argument("directory")
    observe.add_argument("record")
    observe.add_argument("--note", required=True)
    _add_mutation_context(observe)

    link_snapshot = commands.add_parser(
        "follow-link-snapshot",
        help="Link an immutable snapshot as baseline or follow-up",
    )
    link_snapshot.add_argument("directory")
    link_snapshot.add_argument("record")
    link_snapshot.add_argument("snapshot")
    link_snapshot.add_argument("--slot", required=True, choices=("baseline", "follow_up"))
    link_snapshot.add_argument("--note", default="")
    _add_mutation_context(link_snapshot)

    timeline = commands.add_parser(
        "follow-timeline",
        help="Render append-only follow-through events newest first",
    )
    timeline.add_argument("directory")
    timeline.add_argument("--record")
    _add_output(timeline)

    compare = commands.add_parser(
        "follow-compare",
        help="Report deterministic longitudinal evidence for one explicit record",
    )
    compare.add_argument("directory")
    compare.add_argument("record")
    compare.add_argument(
        "--attribute",
        help="Linked measure ID; may be omitted only when exactly one measure is linked",
    )
    _add_output(compare)

    export = commands.add_parser(
        "follow-export",
        help="Export human-authored follow-through evidence as JSON or safe standalone HTML",
    )
    export.add_argument("directory")
    export.add_argument("--status", choices=tuple(item.value for item in FollowThroughStatus))
    export.add_argument("--type", choices=tuple(item.value for item in FollowThroughRecordType))
    export.add_argument("--node")
    export.add_argument("--format", choices=("json", "html"), default="json")
    export.add_argument("--include-project-matrix", action="store_true")
    export.add_argument("--output", required=True)


def run_follow_through_command(args: argparse.Namespace) -> int | None:
    command = getattr(args, "workspace_command", None)
    if command not in FOLLOW_THROUGH_COMMANDS:
        return None

    follow_store = FollowThroughStore(WorkspaceStore(args.directory))
    service = WorkspaceFollowThroughService(follow_store)

    if command == "follow-list":
        document = follow_store.load()
        status = FollowThroughStatus(args.status) if args.status else None
        record_type = FollowThroughRecordType(args.type) if args.type else None
        records = tuple(
            sorted(
                (
                    record
                    for record in document.records
                    if (status is None or record.status is status)
                    and (record_type is None or record.record_type is record_type)
                    and (args.node is None or record.node_id == args.node)
                ),
                key=lambda item: (item.status.value, item.updated_at, item.id),
            )
        )
        _write_or_print(
            {
                "follow_through_revision": document.revision,
                "record_count": len(records),
                "records": [item.to_dict() for item in records],
            },
            args.output,
        )
        return 0

    if command == "follow-show":
        document = follow_store.load()
        record = service._record_by_id(document, args.record)
        events = [item for item in document.events if item.record_id == record.id]
        _write_or_print(
            {
                "follow_through_revision": document.revision,
                "record": record.to_dict(),
                "events": [item.to_dict() for item in events],
            },
            args.output,
        )
        return 0

    if command == "follow-create":
        saved, record, event = service.create(
            expected_revision=args.expected_revision,
            record_type=FollowThroughRecordType(args.type),
            node_id=args.node,
            title=args.title,
            description=args.description,
            target_date=args.target_date,
            linked_attribute_ids=tuple(args.attribute),
            linked_question_ids=tuple(args.question),
            linked_insight_id=args.insight,
            linked_review_session_ids=tuple(args.review_session),
            rationale=args.rationale,
            tags=tuple(args.tag),
            occurred_at=args.occurred_at,
            origin=FollowThroughOrigin.CLI,
            record_id=args.record_id,
        )
        _write_or_print(
            {
                "follow_through_revision": saved.revision,
                "record": record.to_dict(),
                "event": event.to_dict(),
            },
            args.output,
        )
        return 0

    if command == "follow-update":
        saved, record, event = service.update(
            args.record,
            expected_revision=args.expected_revision,
            changes=_json_document(args.changes),
            occurred_at=args.occurred_at,
            origin=FollowThroughOrigin.CLI,
        )
        _write_or_print(
            {
                "follow_through_revision": saved.revision,
                "record": record.to_dict(),
                "event": event.to_dict(),
            },
            args.output,
        )
        return 0

    if command == "follow-activate":
        saved, record, event = service.activate(
            args.record,
            expected_revision=args.expected_revision,
            note=args.note,
            occurred_at=args.occurred_at,
            origin=FollowThroughOrigin.CLI,
        )
    elif command == "follow-complete":
        saved, record, event = service.complete(
            args.record,
            expected_revision=args.expected_revision,
            note=args.note,
            occurred_at=args.occurred_at,
            origin=FollowThroughOrigin.CLI,
        )
    elif command == "follow-abandon":
        saved, record, event = service.abandon(
            args.record,
            expected_revision=args.expected_revision,
            note=args.note,
            occurred_at=args.occurred_at,
            origin=FollowThroughOrigin.CLI,
        )
    elif command == "follow-link-snapshot":
        saved, record, event = service.link_snapshot(
            args.record,
            args.snapshot,
            slot=args.slot,
            expected_revision=args.expected_revision,
            note=args.note,
            occurred_at=args.occurred_at,
            origin=FollowThroughOrigin.CLI,
        )
    elif command == "follow-observe":
        saved, event = service.observe(
            args.record,
            expected_revision=args.expected_revision,
            note=args.note,
            occurred_at=args.occurred_at,
            origin=FollowThroughOrigin.CLI,
        )
        _write_or_print(
            {"follow_through_revision": saved.revision, "event": event.to_dict()},
            args.output,
        )
        return 0
    elif command == "follow-timeline":
        document = follow_store.load()
        events = [
            item for item in document.events if args.record is None or item.record_id == args.record
        ]
        events.sort(key=lambda item: (item.follow_through_revision, item.id), reverse=True)
        _write_or_print(
            {
                "follow_through_revision": document.revision,
                "event_count": len(events),
                "events": [item.to_dict() for item in events],
            },
            args.output,
        )
        return 0
    elif command == "follow-compare":
        compare_query = {"record_id": [args.record]}
        if args.attribute:
            compare_query["attribute_id"] = [args.attribute]
        result = WorkspaceFollowThroughApi(service).longitudinal(compare_query)
        _write_or_print(result, args.output)
        return 0
    elif command == "follow-export":
        export_query: dict[str, list[str]] = {}
        for key, value in (("status", args.status), ("type", args.type), ("node_id", args.node)):
            if value:
                export_query[key] = [value]
        if args.include_project_matrix:
            export_query["include_project_matrix"] = ["true"]
        export_document = build_follow_through_export(service, export_query)
        rendered = (
            render_follow_through_json(export_document)
            if args.format == "json"
            else render_follow_through_html(export_document)
        )
        atomic_write_text(args.output, rendered)
        return 0
    else:
        return None

    _write_or_print(
        {
            "follow_through_revision": saved.revision,
            "record": record.to_dict(),
            "event": event.to_dict(),
        },
        args.output,
    )
    return 0
