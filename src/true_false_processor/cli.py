from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .authoring import (
    answers_template,
    initialize_project,
    package_version,
    questionnaire_summary,
    render_json,
)
from .diagnostics import audit_questionnaire
from .engine import evaluate
from .io_utils import atomic_write_text
from .loader import load_questionnaire
from .persistence import compare_runs, load_run, save_run
from .reporting import build_report, save_report
from .schema import SchemaError, load_schema
from .truth_cli import add_truth_parser, run_truth_command
from .workspace_acceptance import run_rendered_acceptance
from .workspace_diagnostics import audit_workspace, audit_workspace_responses
from .workspace_export import export_scorecard
from .workspace_follow_through_cli import (
    add_follow_through_parsers,
    run_follow_through_command,
)
from .workspace_follow_through_store import FollowThroughStore
from .workspace_lifecycle_cli import add_lifecycle_parsers, run_lifecycle_command
from .workspace_pack_io import save_assessment_pack
from .workspace_pack_service import WorkspacePackService
from .workspace_scoring import build_workspace_scorecard
from .workspace_server import serve_workspace
from .workspace_service import WorkspaceService
from .workspace_snapshots import (
    compare_workspace_snapshot,
    list_workspace_snapshots,
    save_workspace_snapshot,
)
from .workspace_store import RevisionConflict, WorkspaceStore


def _load_object(path: str | Path) -> dict[str, Any]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return data


def _load_object_array(path: str | Path, *, label: str) -> list[dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        raise ValueError(f"{label} must be a JSON array of objects")
    return data


def _load_pack_bindings(path: str | None) -> dict[str, dict[str, Any]]:
    if path is None:
        return {}
    raw = _load_object(path)
    bindings: dict[str, dict[str, Any]] = {}
    for component_id, binding in raw.items():
        if not isinstance(component_id, str) or not component_id:
            raise ValueError("pack bindings require non-empty component IDs")
        if not isinstance(binding, dict):
            raise ValueError(f"pack binding for {component_id} must be a JSON object")
        unknown = sorted(set(binding) - {"parent_id", "root_title"})
        if unknown:
            raise ValueError(
                f"pack binding for {component_id} contains unsupported fields: "
                + ", ".join(unknown)
            )
        bindings[component_id] = dict(binding)
    return bindings


def _resolve_cli_pack(
    reference: str,
    supplied_source_kind: str | None,
) -> tuple[dict[str, Any], str]:
    pack, inferred_source_kind = WorkspacePackService.resolve(reference)
    return pack, supplied_source_kind or inferred_source_kind


def _collect_answers(questionnaire_path: str | Path) -> dict[str, Any]:
    questionnaire = load_questionnaire(questionnaire_path)
    answers: dict[str, Any] = {}
    for question in questionnaire.questions:
        raw = input(f"{question.text} [y/n/skip]: ").strip()
        answers[question.id] = raw
    return answers


def _add_output(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--output")


def _add_expected_revision(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--expected-revision", type=int)


def _add_workspace_parser(subparsers: argparse._SubParsersAction[Any]) -> None:
    workspace_parser = subparsers.add_parser(
        "workspace",
        help="Manage the local human-centered meaning workspace",
        description=(
            "Manage the local human-centered meaning workspace, including pack-list, "
            "pack-inspect, pack-preview, pack-install, pack-status, pack-export, "
            "pack-audit, pack-diff, and the workspace-pack schema."
        ),
    )
    commands = workspace_parser.add_subparsers(dest="workspace_command", required=True)

    init_parser = commands.add_parser("init", help="Create a meaningful local workspace")
    init_parser.add_argument("directory")
    init_parser.add_argument("--title")
    init_parser.add_argument("--force", action="store_true")
    init_parser.add_argument("--profile", choices=("standard", "minimal"), default="standard")

    pack_list_parser = commands.add_parser("pack-list", help="List packaged local assessment packs")
    _add_output(pack_list_parser)

    pack_inspect_parser = commands.add_parser(
        "pack-inspect", help="Inspect a built-in pack ID or explicit local JSON pack"
    )
    pack_inspect_parser.add_argument("pack")
    _add_output(pack_inspect_parser)

    pack_audit_parser = commands.add_parser(
        "pack-audit", help="Run deterministic structural diagnostics for one assessment pack"
    )
    pack_audit_parser.add_argument("pack")
    _add_output(pack_audit_parser)
    pack_audit_parser.add_argument("--fail-on-warning", action="store_true")

    pack_preview_parser = commands.add_parser(
        "pack-preview", help="Preview a revision-bound definition-only pack installation"
    )
    pack_preview_parser.add_argument("directory")
    pack_preview_parser.add_argument("pack")
    pack_preview_parser.add_argument("--source-kind", choices=("builtin", "local"))
    pack_preview_parser.add_argument("--bindings")
    _add_output(pack_preview_parser)

    pack_install_parser = commands.add_parser(
        "pack-install", help="Install a previewed definition-only local assessment pack"
    )
    pack_install_parser.add_argument("directory")
    pack_install_parser.add_argument("pack")
    pack_install_parser.add_argument("--source-kind", choices=("builtin", "local"))
    pack_install_parser.add_argument("--bindings")
    pack_install_parser.add_argument("--expected-workspace-revision", type=int, required=True)
    pack_install_parser.add_argument("--expected-responses-revision", type=int, required=True)
    pack_install_parser.add_argument("--preview-fingerprint", required=True)
    pack_install_parser.add_argument("--installed-at")
    _add_output(pack_install_parser)

    pack_status_parser = commands.add_parser(
        "pack-status", help="Show local installed-pack provenance and divergence status"
    )
    pack_status_parser.add_argument("directory")
    _add_output(pack_status_parser)

    pack_diff_parser = commands.add_parser(
        "pack-diff", help="Compare one pack with its local installed definitions"
    )
    pack_diff_parser.add_argument("directory")
    pack_diff_parser.add_argument("pack")
    _add_output(pack_diff_parser)

    pack_export_parser = commands.add_parser(
        "pack-export", help="Export one or more workspace subtrees as a definition-only pack"
    )
    pack_export_parser.add_argument("directory")
    pack_export_parser.add_argument("node_ids", nargs="+")
    pack_export_parser.add_argument("--pack-id", required=True)
    pack_export_parser.add_argument("--pack-version", required=True)
    pack_export_parser.add_argument("--title", required=True)
    pack_export_parser.add_argument("--purpose", required=True)
    pack_export_parser.add_argument("--limitation", action="append", required=True)
    pack_export_parser.add_argument("--description", default="")
    pack_export_parser.add_argument("--author", default="")
    pack_export_parser.add_argument("--tag", action="append", default=[])
    pack_export_parser.add_argument("--created-at")
    pack_export_parser.add_argument("--output", required=True)

    validate_parser = commands.add_parser("validate", help="Validate workspace storage")
    validate_parser.add_argument("directory")

    audit_parser = commands.add_parser("audit", help="Report workspace quality warnings")
    audit_parser.add_argument("directory")
    _add_output(audit_parser)
    audit_parser.add_argument("--fail-on-warning", action="store_true")

    response_audit_parser = commands.add_parser(
        "response-audit",
        help="Report value-redacted answer-history and review-session warnings",
    )
    response_audit_parser.add_argument("directory")
    response_audit_parser.add_argument("--node")
    _add_output(response_audit_parser)
    response_audit_parser.add_argument("--fail-on-warning", action="store_true")

    scorecard_parser = commands.add_parser(
        "scorecard",
        help="Render a graph-ready scorecard as JSON",
    )
    scorecard_parser.add_argument("directory")
    scorecard_parser.add_argument("--node")
    _add_output(scorecard_parser)

    export_parser = commands.add_parser(
        "export",
        help="Export a scorecard as canonical JSON or self-contained HTML",
    )
    export_parser.add_argument("directory")
    export_parser.add_argument("--node")
    export_parser.add_argument("--format", choices=("json", "html"), required=True)
    export_parser.add_argument("--output", required=True)

    snapshot_parser = commands.add_parser("snapshot", help="Save an immutable scorecard snapshot")
    snapshot_parser.add_argument("directory")
    snapshot_parser.add_argument("--node")
    snapshot_parser.add_argument("--label")
    snapshot_parser.add_argument("--created-at")

    history_parser = commands.add_parser("history", help="List immutable scorecard snapshots")
    history_parser.add_argument("directory")
    history_parser.add_argument("--node")
    _add_output(history_parser)

    compare_snapshot_parser = commands.add_parser(
        "compare-snapshot",
        help="Compare current scoped scores with one saved snapshot",
    )
    compare_snapshot_parser.add_argument("directory")
    compare_snapshot_parser.add_argument("snapshot")
    _add_output(compare_snapshot_parser)

    review_status_parser = commands.add_parser(
        "review-status",
        help="Show deterministic due, current, unanswered, and untracked review state",
    )
    review_status_parser.add_argument("directory")
    review_status_parser.add_argument("--node")
    review_status_parser.add_argument("--as-of")
    review_status_parser.add_argument("--include-inactive", action="store_true")
    _add_output(review_status_parser)

    response_history_parser = commands.add_parser(
        "response-history",
        help="List immutable answer events newest first",
    )
    response_history_parser.add_argument("directory")
    response_history_parser.add_argument("--question")
    response_history_parser.add_argument("--session")
    _add_output(response_history_parser)

    review_start_parser = commands.add_parser(
        "review-start",
        help="Start one guided review session for a hierarchy scope",
    )
    review_start_parser.add_argument("directory")
    review_start_parser.add_argument("--node")
    review_start_parser.add_argument(
        "--mode",
        choices=("due", "unanswered", "due_or_unanswered", "all"),
        default="due_or_unanswered",
    )
    review_start_parser.add_argument("--as-of")
    _add_expected_revision(review_start_parser)

    answer_parser = commands.add_parser(
        "answer",
        help="Record one answer and append a changed, reaffirmed, or cleared event",
    )
    answer_parser.add_argument("directory")
    answer_parser.add_argument("question")
    answer_parser.add_argument("value", choices=("true", "false", "unanswered"))
    answer_parser.add_argument("--session")
    answer_parser.add_argument("--reviewed-at")
    _add_expected_revision(answer_parser)

    review_complete_parser = commands.add_parser(
        "review-complete",
        help="Complete an active review session while preserving partial progress",
    )
    review_complete_parser.add_argument("directory")
    review_complete_parser.add_argument("session")
    review_complete_parser.add_argument("--completed-at")
    _add_expected_revision(review_complete_parser)

    review_abandon_parser = commands.add_parser(
        "review-abandon",
        help="Abandon an active review session without deleting its answer events",
    )
    review_abandon_parser.add_argument("directory")
    review_abandon_parser.add_argument("session")
    review_abandon_parser.add_argument("--completed-at")
    _add_expected_revision(review_abandon_parser)

    review_sessions_parser = commands.add_parser(
        "review-sessions",
        help="List guided review sessions newest first",
    )
    review_sessions_parser.add_argument("directory")
    _add_output(review_sessions_parser)

    serve_parser = commands.add_parser("serve", help="Run the packaged local workspace app")
    serve_parser.add_argument("directory")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8765)
    serve_parser.add_argument("--no-browser", action="store_true")
    serve_parser.add_argument("--allow-network", action="store_true")
    serve_parser.add_argument("--truth-directory")
    serve_parser.add_argument("--truth-bindings")

    accept_parser = commands.add_parser(
        "accept",
        help="Run automated rendered desktop/mobile acceptance in Microsoft Edge",
    )
    accept_parser.add_argument("directory", help="New disposable directory for acceptance")
    accept_parser.add_argument("--artifacts")
    accept_parser.add_argument("--headed", action="store_true")
    accept_parser.add_argument("--browser-binary")
    accept_parser.add_argument("--driver-path")

    add_lifecycle_parsers(commands)
    add_follow_through_parsers(commands)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="true-false-processor",
        description=(
            "Build meaningful local True/False profiles or validate deterministic questionnaires."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {package_version()}",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    _add_workspace_parser(subparsers)
    add_truth_parser(subparsers)

    init_parser = subparsers.add_parser("init", help="Create a safe questionnaire starter")
    init_parser.add_argument("directory")
    init_parser.add_argument("--force", action="store_true")

    inspect_parser = subparsers.add_parser("inspect", help="Summarize questionnaire structure")
    inspect_parser.add_argument("questionnaire")
    inspect_parser.add_argument("--output")

    audit_parser = subparsers.add_parser("audit", help="Report questionnaire warnings")
    audit_parser.add_argument("questionnaire")
    audit_parser.add_argument("--output")
    audit_parser.add_argument("--fail-on-warning", action="store_true")

    answers_parser = subparsers.add_parser(
        "answers-template",
        help="Export one null answer entry for every questionnaire question",
    )
    answers_parser.add_argument("questionnaire")
    answers_parser.add_argument("--output")

    schema_parser = subparsers.add_parser("schema", help="Export a supported JSON Schema")
    schema_parser.add_argument(
        "kind",
        choices=(
            "questionnaire",
            "evaluation-run",
            "override",
            "workspace",
            "workspace-responses",
            "workspace-scorecard",
            "workspace-snapshot",
            "workspace-template",
            "workspace-backup-manifest",
            "workspace-pack",
            "workspace-follow-through",
            "truth-ledger",
            "truth-projection",
        ),
        nargs="?",
        default="questionnaire",
    )
    schema_parser.add_argument("--output")

    validate_parser = subparsers.add_parser("validate", help="Validate a questionnaire")
    validate_parser.add_argument("questionnaire")

    evaluate_parser = subparsers.add_parser("evaluate", help="Evaluate answers")
    evaluate_parser.add_argument("questionnaire")
    source = evaluate_parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--answers", help="JSON object keyed by question id")
    source.add_argument("--interactive", action="store_true")
    evaluate_parser.add_argument("--overrides")
    evaluate_parser.add_argument("--retain-raw-answers", action="store_true")
    evaluate_parser.add_argument("--output-dir", default="evaluation-output")

    compare_parser = subparsers.add_parser("compare", help="Compare two saved runs")
    compare_parser.add_argument("left")
    compare_parser.add_argument("right")
    compare_parser.add_argument("--output")
    return parser


def _write_or_print(rendered: str, output: str | None) -> None:
    if output:
        atomic_write_text(output, rendered)
    else:
        print(rendered, end="")


def _expected_revision(store: WorkspaceStore, supplied: int | None) -> int:
    if supplied is not None:
        return supplied
    return store.load()[1].revision


def _run_workspace_command(args: argparse.Namespace) -> int:
    follow_through_result = run_follow_through_command(args)
    if follow_through_result is not None:
        return follow_through_result

    lifecycle_result = run_lifecycle_command(args)
    if lifecycle_result is not None:
        return lifecycle_result

    if args.workspace_command == "pack-list":
        _write_or_print(
            render_json({"packs": list(WorkspacePackService.list_builtin())}),
            args.output,
        )
        return 0
    if args.workspace_command == "pack-inspect":
        pack, _source_kind = _resolve_cli_pack(args.pack, None)
        _write_or_print(render_json(WorkspacePackService.inspect(pack)), args.output)
        return 0
    if args.workspace_command == "pack-audit":
        pack, _source_kind = _resolve_cli_pack(args.pack, None)
        pack_audit = WorkspacePackService.audit(pack)
        _write_or_print(render_json(pack_audit.to_dict()), args.output)
        return 2 if args.fail_on_warning and pack_audit.warning_count else 0

    store = WorkspaceStore(args.directory)
    service = WorkspaceService(store)
    if args.workspace_command == "init":
        created_paths = store.initialize(force=args.force, title=args.title, profile=args.profile)
        follow_through_path = FollowThroughStore(store).path
        paths: tuple[Path, ...] = (*created_paths, follow_through_path)
        print(
            render_json(
                {
                    "directory": str(Path(args.directory)),
                    "files": [str(path) for path in paths],
                    "next": f"true-false-processor workspace serve {Path(args.directory)}",
                }
            ),
            end="",
        )
        return 0
    pack_service = WorkspacePackService(store)
    if args.workspace_command == "pack-preview":
        pack, source_kind = _resolve_cli_pack(args.pack, args.source_kind)
        preview = pack_service.preview_install(
            pack,
            bindings=_load_pack_bindings(args.bindings),
            source_kind=source_kind,
        )
        _write_or_print(render_json(preview.to_dict()), args.output)
        return 0
    if args.workspace_command == "pack-install":
        pack, source_kind = _resolve_cli_pack(args.pack, args.source_kind)
        pack_result = pack_service.install(
            pack,
            expected_workspace_revision=args.expected_workspace_revision,
            expected_responses_revision=args.expected_responses_revision,
            preview_fingerprint=args.preview_fingerprint,
            bindings=_load_pack_bindings(args.bindings),
            source_kind=source_kind,
            installed_at=args.installed_at,
        )
        _write_or_print(render_json(pack_result.to_dict()), args.output)
        return 0
    if args.workspace_command == "pack-status":
        _write_or_print(render_json(pack_service.status()), args.output)
        return 0
    if args.workspace_command == "pack-diff":
        pack, _source_kind = _resolve_cli_pack(args.pack, None)
        _write_or_print(render_json(pack_service.diff(pack)), args.output)
        return 0
    if args.workspace_command == "pack-export":
        pack = pack_service.export(
            node_ids=tuple(args.node_ids),
            pack_id=args.pack_id,
            pack_version=args.pack_version,
            title=args.title,
            purpose=args.purpose,
            limitations=tuple(args.limitation),
            description=args.description,
            author=args.author,
            tags=tuple(args.tag),
            created_at=args.created_at,
        )
        output = save_assessment_pack(pack, args.output)
        print(
            render_json({"output": str(output), "content_sha256": pack["content_sha256"]}),
            end="",
        )
        return 0
    if args.workspace_command == "validate":
        workspace, responses = store.validate()
        follow_through = FollowThroughStore(store).validate()
        print(
            render_json(
                {
                    "valid": True,
                    "workspace_id": workspace.id,
                    "workspace_revision": workspace.revision,
                    "responses_revision": responses.revision,
                    "nodes": len(workspace.nodes),
                    "attributes": len(workspace.attributes),
                    "questions": len(workspace.questions),
                    "response_events": len(responses.events),
                    "review_sessions": len(responses.review_sessions),
                    "snapshots": len(list_workspace_snapshots(store)),
                    "follow_through_revision": follow_through.revision,
                    "follow_through_records": len(follow_through.records),
                    "follow_through_events": len(follow_through.events),
                }
            ),
            end="",
        )
        return 0
    if args.workspace_command == "audit":
        workspace, _ = store.load()
        audit = audit_workspace(workspace)
        _write_or_print(render_json(audit.to_dict()), args.output)
        return 2 if args.fail_on_warning and audit.findings else 0
    if args.workspace_command == "response-audit":
        workspace, responses = store.load()
        response_audit = audit_workspace_responses(workspace, responses, node_id=args.node)
        _write_or_print(render_json(response_audit.to_dict()), args.output)
        return 2 if args.fail_on_warning and response_audit.findings else 0
    if args.workspace_command == "scorecard":
        workspace, responses = store.load()
        scorecard = build_workspace_scorecard(workspace, responses, node_id=args.node)
        _write_or_print(render_json(scorecard.to_dict()), args.output)
        return 0
    if args.workspace_command == "export":
        workspace, responses = store.load()
        scorecard = build_workspace_scorecard(workspace, responses, node_id=args.node)
        output = export_scorecard(scorecard, args.output, format=args.format)
        print(render_json({"output": str(output), "format": args.format}), end="")
        return 0
    if args.workspace_command == "snapshot":
        snapshot, path = save_workspace_snapshot(
            store,
            node_id=args.node,
            label=args.label,
            created_at=args.created_at,
        )
        print(render_json({"snapshot": snapshot.to_dict(), "path": str(path)}), end="")
        return 0
    if args.workspace_command == "history":
        history = [
            {
                "snapshot_id": snapshot.snapshot_id,
                "label": snapshot.label,
                "created_at": snapshot.created_at,
                "node_id": snapshot.node_id,
                "node_path": list(snapshot.node_path),
                "workspace_revision": snapshot.workspace_revision,
                "responses_revision": snapshot.responses_revision,
                "path": str(path),
            }
            for snapshot, path in list_workspace_snapshots(store, node_id=args.node)
        ]
        _write_or_print(render_json({"snapshots": history}), args.output)
        return 0
    if args.workspace_command == "compare-snapshot":
        comparison = compare_workspace_snapshot(store, args.snapshot)
        _write_or_print(render_json(comparison.to_dict()), args.output)
        return 0
    if args.workspace_command == "review-status":
        result = service.review_status(
            node_id=args.node,
            as_of=args.as_of,
            include_inactive=args.include_inactive,
        )
        _write_or_print(render_json(result), args.output)
        return 0
    if args.workspace_command == "response-history":
        result = service.response_history(
            question_id=args.question,
            session_id=args.session,
        )
        _write_or_print(render_json(result), args.output)
        return 0
    if args.workspace_command == "review-start":
        session = service.start_review(
            node_id=args.node,
            mode=args.mode,
            expected_revision=_expected_revision(store, args.expected_revision),
            as_of=args.as_of,
        )
        print(render_json(session.to_dict()), end="")
        return 0
    if args.workspace_command == "answer":
        saved = service.set_response(
            question_id=args.question,
            value=args.value,
            expected_revision=_expected_revision(store, args.expected_revision),
            session_id=args.session,
            origin="cli",
            reviewed_at=args.reviewed_at,
        )
        print(
            render_json(
                {
                    "responses_revision": saved.revision,
                    "value": saved.values[args.question].value,
                    "event": saved.events[-1].to_dict(),
                }
            ),
            end="",
        )
        return 0
    if args.workspace_command == "review-complete":
        session = service.complete_review(
            session_id=args.session,
            expected_revision=_expected_revision(store, args.expected_revision),
            completed_at=args.completed_at,
        )
        print(render_json(session.to_dict()), end="")
        return 0
    if args.workspace_command == "review-abandon":
        session = service.abandon_review(
            session_id=args.session,
            expected_revision=_expected_revision(store, args.expected_revision),
            completed_at=args.completed_at,
        )
        print(render_json(session.to_dict()), end="")
        return 0
    if args.workspace_command == "review-sessions":
        _write_or_print(render_json(service.review_sessions()), args.output)
        return 0
    if args.workspace_command == "accept":
        report = run_rendered_acceptance(
            args.directory,
            artifacts_directory=args.artifacts,
            headless=not args.headed,
            browser_binary=args.browser_binary,
            driver_path=args.driver_path,
        )
        print(render_json(report.to_dict()), end="")
        return 0
    serve_workspace(
        store,
        host=args.host,
        port=args.port,
        open_browser=not args.no_browser,
        allow_network=args.allow_network,
        truth_directory=args.truth_directory,
        truth_bindings=args.truth_bindings,
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "workspace":
            return _run_workspace_command(args)
        if args.command == "truth":
            return run_truth_command(args)
        if args.command == "init":
            created = initialize_project(args.directory, force=args.force)
            print(
                render_json(
                    {
                        "directory": str(Path(args.directory)),
                        "files": [str(path) for path in created],
                    }
                ),
                end="",
            )
            return 0
        if args.command == "inspect":
            questionnaire = load_questionnaire(args.questionnaire)
            _write_or_print(render_json(questionnaire_summary(questionnaire)), args.output)
            return 0
        if args.command == "audit":
            questionnaire = load_questionnaire(args.questionnaire)
            audit = audit_questionnaire(questionnaire)
            _write_or_print(render_json(audit.to_dict()), args.output)
            return 2 if args.fail_on_warning and audit.warning_count else 0
        if args.command == "answers-template":
            questionnaire = load_questionnaire(args.questionnaire)
            _write_or_print(render_json(answers_template(questionnaire)), args.output)
            return 0
        if args.command == "schema":
            rendered = json.dumps(load_schema(args.kind), indent=2, sort_keys=True) + "\n"
            _write_or_print(rendered, args.output)
            return 0
        if args.command == "validate":
            questionnaire = load_questionnaire(args.questionnaire)
            print(
                json.dumps(
                    {
                        "valid": True,
                        "id": questionnaire.id,
                        "version": questionnaire.version,
                        "rules_version": questionnaire.rules_version,
                        "purpose": questionnaire.purpose,
                        "high_stakes": questionnaire.high_stakes,
                    },
                    indent=2,
                )
            )
            return 0
        if args.command == "evaluate":
            questionnaire = load_questionnaire(args.questionnaire)
            raw_answers = (
                _collect_answers(args.questionnaire)
                if args.interactive
                else _load_object(args.answers)
            )
            overrides = (
                _load_object_array(args.overrides, label="overrides") if args.overrides else []
            )
            run = evaluate(
                questionnaire,
                raw_answers,
                overrides=overrides,
                retain_raw_answers=args.retain_raw_answers,
            )
            run_path = save_run(run, args.output_dir)
            markdown_path, report_json_path = save_report(build_report(run), args.output_dir)
            print(
                json.dumps(
                    {
                        "run": str(run_path),
                        "report_markdown": str(markdown_path),
                        "report_json": str(report_json_path),
                        "issues": list(run.issues),
                        "raw_answers_retained": run.raw_answers_retained,
                        "human_review_decisions": len(run.overrides),
                    },
                    indent=2,
                )
            )
            return 2 if run.issues else 0
        left = load_run(args.left)
        right = load_run(args.right)
        comparison = compare_runs(left, right)
        rendered = json.dumps(comparison, indent=2, sort_keys=True) + "\n"
        _write_or_print(rendered, args.output)
        return 0
    except (OSError, ValueError, SchemaError, RevisionConflict, json.JSONDecodeError) as exc:
        parser.error(str(exc))
    return 2
