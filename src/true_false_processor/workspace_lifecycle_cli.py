from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .io_utils import atomic_write_text
from .workspace_backup import inspect_workspace_backup, restore_workspace_backup
from .workspace_lifecycle import parse_lifecycle_operation
from .workspace_lifecycle_service import WorkspaceLifecycleService
from .workspace_store import WorkspaceStore
from .workspace_templates import parse_workspace_template

LIFECYCLE_COMMANDS = frozenset(
    {
        "lifecycle-preview",
        "lifecycle-apply",
        "clone",
        "template-export",
        "template-inspect",
        "template-import-preview",
        "template-import",
        "backup",
        "backup-inspect",
        "restore",
        "search",
    }
)


def _json_document(path: str | Path) -> dict[str, Any]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return raw


def _render(document: object) -> str:
    return json.dumps(document, indent=2, sort_keys=True) + "\n"


def _write_or_print(document: object, output: str | None) -> None:
    rendered = _render(document)
    if output:
        atomic_write_text(output, rendered)
    else:
        print(rendered, end="")


def add_lifecycle_parsers(commands: argparse._SubParsersAction[Any]) -> None:
    preview = commands.add_parser(
        "lifecycle-preview",
        help="Preview a stable-ID lifecycle mutation without changing workspace files",
    )
    preview.add_argument("directory")
    preview.add_argument("operation")
    preview.add_argument("--output")

    apply = commands.add_parser(
        "lifecycle-apply",
        help="Apply an exact previously previewed lifecycle mutation",
    )
    apply.add_argument("directory")
    apply.add_argument("operation")
    apply.add_argument("--expected-revision", type=int, required=True)
    apply.add_argument("--preview-fingerprint", required=True)
    apply.add_argument("--output")

    clone = commands.add_parser("clone", help="Clone a project or category definition subtree")
    clone.add_argument("directory")
    clone.add_argument("node")
    clone.add_argument("--parent")
    clone.add_argument("--title")
    clone.add_argument("--expected-revision", type=int, required=True)
    clone.add_argument("--output")

    template_export = commands.add_parser(
        "template-export",
        help="Export one reusable definition-only workspace template",
    )
    template_export.add_argument("directory")
    template_export.add_argument("node")
    template_export.add_argument("--title")
    template_export.add_argument("--description", default="")
    template_export.add_argument("--author", default="")
    template_export.add_argument("--tag", action="append", default=[])
    template_export.add_argument("--created-at")
    template_export.add_argument("--include-archived", action="store_true")
    template_export.add_argument("--output", required=True)

    template_inspect = commands.add_parser(
        "template-inspect",
        help="Validate and inspect a definition-only workspace template",
    )
    template_inspect.add_argument("template")
    template_inspect.add_argument("--output")

    template_preview = commands.add_parser(
        "template-import-preview",
        help="Preview template mappings and conflicts without mutation",
    )
    template_preview.add_argument("directory")
    template_preview.add_argument("template")
    template_preview.add_argument("--parent", required=True)
    template_preview.add_argument("--output")

    template_import = commands.add_parser(
        "template-import",
        help="Import an exact previously previewed definition template",
    )
    template_import.add_argument("directory")
    template_import.add_argument("template")
    template_import.add_argument("--parent", required=True)
    template_import.add_argument("--expected-revision", type=int, required=True)
    template_import.add_argument("--preview-fingerprint", required=True)
    template_import.add_argument("--output")

    backup = commands.add_parser("backup", help="Create a complete portable local workspace backup")
    backup.add_argument("directory")
    backup.add_argument("--output", required=True)
    backup.add_argument("--created-at")
    backup.add_argument("--overwrite", action="store_true")

    backup_inspect = commands.add_parser(
        "backup-inspect",
        help="Verify a portable backup without extracting it",
    )
    backup_inspect.add_argument("backup")
    backup_inspect.add_argument("--output")

    restore = commands.add_parser(
        "restore",
        help="Restore a verified backup into a new non-existing directory",
    )
    restore.add_argument("backup")
    restore.add_argument("destination")
    restore.add_argument("--output")

    search = commands.add_parser(
        "search", help="Search local workspace definitions and review state"
    )
    search.add_argument("directory")
    search.add_argument("query", nargs="?", default="")
    search.add_argument("--type", action="append", default=[])
    search.add_argument("--scope", action="append", default=[])
    search.add_argument("--answer", action="append", default=[])
    search.add_argument("--review-status", action="append", default=[])
    search.add_argument("--node")
    search.add_argument("--concept")
    search.add_argument("--as-of")
    state = search.add_mutually_exclusive_group()
    state.add_argument("--archived", action="store_true")
    state.add_argument("--live", action="store_true")
    search.add_argument("--output")


def run_lifecycle_command(args: argparse.Namespace) -> int | None:
    command = getattr(args, "workspace_command", None)
    if command not in LIFECYCLE_COMMANDS:
        return None

    if command == "template-inspect":
        template = parse_workspace_template(_json_document(args.template))
        _write_or_print(
            {
                "valid": True,
                "template_id": template["template_id"],
                "title": template["title"],
                "root_node_id": template["root_node_id"],
                "node_count": len(template["nodes"]),
                "measure_count": len(template["attributes"]),
                "question_count": len(template["questions"]),
                "content_sha256": template["content_sha256"],
            },
            args.output,
        )
        return 0
    if command == "backup-inspect":
        _write_or_print(inspect_workspace_backup(args.backup).to_dict(), args.output)
        return 0
    if command == "restore":
        restored = restore_workspace_backup(args.backup, args.destination)
        workspace, responses = restored.validate()
        _write_or_print(
            {
                "directory": str(restored.directory),
                "workspace_id": workspace.id,
                "workspace_revision": workspace.revision,
                "responses_revision": responses.revision,
            },
            args.output,
        )
        return 0

    service = WorkspaceLifecycleService(WorkspaceStore(args.directory))
    if command == "lifecycle-preview":
        operation = parse_lifecycle_operation(_json_document(args.operation))
        _write_or_print(service.preview(operation).to_dict(), args.output)
        return 0
    if command == "lifecycle-apply":
        operation = parse_lifecycle_operation(_json_document(args.operation))
        result = service.apply(
            operation,
            expected_revision=args.expected_revision,
            preview_fingerprint=args.preview_fingerprint,
        )
        _write_or_print(result.to_dict(), args.output)
        return 0
    if command == "clone":
        clone_result = service.clone(
            node_id=args.node,
            parent_id=args.parent,
            title=args.title,
            expected_revision=args.expected_revision,
        )
        _write_or_print(clone_result.to_dict(), args.output)
        return 0
    if command == "template-export":
        template = service.export_template(
            node_id=args.node,
            title=args.title,
            description=args.description,
            author=args.author,
            tags=tuple(args.tag),
            created_at=args.created_at,
            include_archived=args.include_archived,
        )
        atomic_write_text(args.output, _render(template))
        print(
            _render(
                {"output": str(Path(args.output)), "content_sha256": template["content_sha256"]}
            ),
            end="",
        )
        return 0
    if command == "template-import-preview":
        preview = service.preview_template_import(
            _json_document(args.template),
            parent_id=args.parent,
        )
        _write_or_print(preview.to_dict(), args.output)
        return 0
    if command == "template-import":
        template_result = service.import_template(
            _json_document(args.template),
            parent_id=args.parent,
            expected_revision=args.expected_revision,
            preview_fingerprint=args.preview_fingerprint,
        )
        _write_or_print(template_result.to_dict(), args.output)
        return 0
    if command == "backup":
        inspection = service.backup(
            args.output,
            created_at=args.created_at,
            overwrite=args.overwrite,
        )
        print(_render(inspection.to_dict()), end="")
        return 0

    archived: bool | None = None
    if args.archived:
        archived = True
    elif args.live:
        archived = False
    results = service.search(
        query=args.query,
        entity_types=tuple(args.type),
        subject_scopes=tuple(args.scope),
        archived=archived,
        answer_states=tuple(args.answer),
        review_statuses=tuple(args.review_status),
        node_id=args.node,
        concept_id=args.concept,
        as_of=args.as_of,
    )
    _write_or_print(
        {"result_count": len(results), "results": [item.to_dict() for item in results]}, args.output
    )
    return 0
