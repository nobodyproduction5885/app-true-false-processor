from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

import yaml

from .io_utils import atomic_write_text
from .truth_backup import create_truth_backup, inspect_truth_backup, restore_truth_backup
from .truth_bindings import (
    TruthBinding,
    TruthBindingStore,
    inspect_repository_context,
)
from .truth_models import RepositoryIdentity
from .truth_operations import (
    TruthOperation,
    TruthOperationKind,
    parse_truth_operation,
)
from .truth_plans import parse_truth_plan
from .truth_service import TruthService
from .truth_store import TruthLedgerStore
from .truth_sync import TruthPollingWatcher, reconcile_truth_bindings
from .truth_validation import parse_truth_json_object


def _directory(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("directory", help="Directory containing truth-ledger.json")


def _output(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--output")


def _bindings(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--bindings", help="Trusted machine-local truth binding file")


def add_truth_parser(subparsers: argparse._SubParsersAction[Any]) -> None:
    truth = subparsers.add_parser("truth", help="Manage the local Boolean Context Ledger")
    commands = truth.add_subparsers(dest="truth_command", required=True)

    init = commands.add_parser("init", help="Explicitly initialize an empty ledger")
    _directory(init)
    init.add_argument("--ledger-id", required=True)

    scope = commands.add_parser("scope", help="Preview a scope mutation")
    _directory(scope)
    scope.add_argument("action", choices=("create", "update", "archive", "rescope"))
    scope.add_argument("scope_id")
    scope.add_argument("--kind", choices=("project", "branch"), default="project")
    scope.add_argument("--parent-id", default="global")
    scope.add_argument("--title", default="Scope")
    scope.add_argument("--order", type=int, default=0)
    scope.add_argument("--ref")
    _output(scope)

    define = commands.add_parser("define", help="Preview a truth definition mutation")
    _directory(define)
    define.add_argument("truth_id")
    define.add_argument("--statement", required=True)
    define.add_argument("--context", action="append", default=[])
    define.add_argument("--domain", action="append", required=True)
    define.add_argument("--order", type=int, default=0)
    define.add_argument(
        "--change-control",
        choices=("owner_only", "scope_override", "editable"),
        default="editable",
    )
    _output(define)

    assign = commands.add_parser("assign", help="Preview an explicit Boolean assignment")
    _directory(assign)
    assign.add_argument("truth_id")
    assign.add_argument("scope_id")
    assign.add_argument("value", choices=("true", "false"))
    _output(assign)

    unset = commands.add_parser("unset", help="Preview removal of a local assignment")
    _directory(unset)
    unset.add_argument("truth_id")
    unset.add_argument("scope_id")
    _output(unset)

    preview = commands.add_parser("preview", help="Preview an exact operation JSON document")
    _directory(preview)
    preview.add_argument("operation")
    _bindings(preview)
    _output(preview)

    apply = commands.add_parser("apply", help="Apply an exact revision/fingerprint-bound preview")
    _directory(apply)
    apply.add_argument("operation")
    apply.add_argument("--expected-revision", type=int, required=True)
    apply.add_argument("--fingerprint", required=True)
    _bindings(apply)
    _output(apply)

    plan = commands.add_parser("plan", help="Preview or apply one exact ordered operation plan")
    _directory(plan)
    plan.add_argument("action", choices=("preview", "apply"))
    plan.add_argument("plan", help="Strict plan JSON file; owner plans apply in the local browser")
    plan.add_argument("--fingerprint")
    _bindings(plan)
    _output(plan)

    resolve = commands.add_parser("resolve", help="Resolve broad-to-specific context")
    _directory(resolve)
    resolve.add_argument("scope_id")
    resolve.add_argument("--format", choices=("json", "yaml", "markdown"), default="json")
    _output(resolve)

    bind = commands.add_parser("bind", help="Add a trusted local repository binding")
    _directory(bind)
    bind.add_argument("bindings")
    bind.add_argument("binding_id")
    bind.add_argument("project_scope_id")
    bind.add_argument("repository_path")
    bind.add_argument("--provider", choices=("auto", "github", "git", "local"), default="auto")
    bind.add_argument("--full-name")
    bind.add_argument("--hostname")
    bind.add_argument("--repository-id")

    materialize = commands.add_parser("materialize", help="Preview or apply exact .truth refresh")
    _directory(materialize)
    materialize.add_argument("bindings")
    materialize.add_argument("action", choices=("preview", "apply"))
    materialize.add_argument("binding_id")
    materialize.add_argument("--expected-revision", type=int)
    materialize.add_argument("--fingerprint")
    materialize.add_argument("--discard-working-change", action="store_true")
    _output(materialize)

    sync = commands.add_parser("sync", help="Inspect external edits and create proposals")
    _directory(sync)
    sync.add_argument("bindings")
    _output(sync)

    watch = commands.add_parser("watch", help="Run an explicit foreground polling watcher")
    _directory(watch)
    watch.add_argument("bindings")
    watch.add_argument("--interval", type=float, default=1.0)

    proposal = commands.add_parser("proposal", help="Inspect or decide pending proposals")
    _directory(proposal)
    proposal.add_argument(
        "action", choices=("list", "preview", "reject-preview", "accept", "reject")
    )
    proposal.add_argument("proposal_id", nargs="?")
    proposal.add_argument("--expected-revision", type=int)
    proposal.add_argument("--fingerprint")
    proposal.add_argument("--withdrawal-choice", choices=("false", "unset", "archive", "reject"))
    _bindings(proposal)
    _output(proposal)

    history = commands.add_parser("history", help="Inspect append-only logical history")
    _directory(history)
    history.add_argument("--truth-id")
    _output(history)

    reaffirm = commands.add_parser("reaffirm", help="Preview reaffirmation of an assignment")
    _directory(reaffirm)
    reaffirm.add_argument("truth_id")
    reaffirm.add_argument("scope_id")
    _output(reaffirm)

    revert = commands.add_parser("revert", help="Preview an exact inverse as a new revision")
    _directory(revert)
    revert.add_argument("event_id")
    _output(revert)

    backup = commands.add_parser("backup", help="Create a portable canonical ledger backup")
    _directory(backup)
    backup.add_argument("output")

    inspect = commands.add_parser("backup-inspect", help="Inspect a ledger backup")
    inspect.add_argument("backup")
    _output(inspect)

    restore = commands.add_parser("restore", help="Restore a backup to a new directory")
    restore.add_argument("backup")
    restore.add_argument("directory")


def _render(document: Any) -> str:
    return json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _write(document: Any, output: str | None) -> None:
    rendered = document if isinstance(document, str) else _render(document)
    if output:
        atomic_write_text(output, rendered)
    else:
        print(rendered, end="")


def _operation_file(path: str) -> TruthOperation:
    return parse_truth_operation(
        parse_truth_json_object(Path(path).read_bytes(), label="truth operation")
    )


def _service(args: argparse.Namespace) -> TruthService:
    store = TruthLedgerStore(args.directory)
    binding_path = getattr(args, "bindings", None)
    bindings = TruthBindingStore(binding_path) if binding_path else None
    return TruthService(store, bindings)


def _convenience_operation(args: argparse.Namespace) -> TruthOperation | None:
    command = args.truth_command
    if command == "scope":
        kind = {
            "create": TruthOperationKind.CREATE_SCOPE,
            "update": TruthOperationKind.UPDATE_SCOPE,
            "archive": TruthOperationKind.ARCHIVE_SCOPE,
            "rescope": TruthOperationKind.RESCOPE,
        }[args.action]
        return TruthOperation.create(
            kind,
            scope_id=args.scope_id,
            payload={
                "kind": args.kind,
                "parent_id": args.parent_id,
                "title": args.title,
                "order": args.order,
                **({"ref": args.ref} if args.ref else {}),
            },
        )
    if command == "define":
        return TruthOperation.create(
            TruthOperationKind.CREATE_TRUTH,
            truth_id=args.truth_id,
            payload={
                "statement": args.statement,
                "context": args.context,
                "domain_path": args.domain,
                "order": args.order,
                "default_change_control": args.change_control,
            },
        )
    if command == "assign":
        return TruthOperation.create(
            TruthOperationKind.ASSIGN_TRUE
            if args.value == "true"
            else TruthOperationKind.ASSIGN_FALSE,
            truth_id=args.truth_id,
            scope_id=args.scope_id,
        )
    if command == "unset":
        return TruthOperation.create(
            TruthOperationKind.UNSET_ASSIGNMENT,
            truth_id=args.truth_id,
            scope_id=args.scope_id,
        )
    if command == "reaffirm":
        return TruthOperation.create(
            TruthOperationKind.REAFFIRM,
            truth_id=args.truth_id,
            scope_id=args.scope_id,
        )
    if command == "revert":
        return TruthOperation.create(TruthOperationKind.REVERT, target_event_id=args.event_id)
    return None


def run_truth_command(args: argparse.Namespace) -> int:
    if args.command != "truth":
        raise ValueError("truth command dispatcher received a different command")
    if args.truth_command == "init":
        ledger = TruthLedgerStore(args.directory).initialize(args.ledger_id)
        _write({"ledger_id": ledger.id, "revision": ledger.revision, "initialized": True}, None)
        return 0
    if args.truth_command == "backup-inspect":
        _write(inspect_truth_backup(args.backup).to_dict(), args.output)
        return 0
    if args.truth_command == "restore":
        restored = restore_truth_backup(args.backup, args.directory)
        ledger = restored.load()
        _write({"ledger_id": ledger.id, "revision": ledger.revision, "restored": True}, None)
        return 0

    service = _service(args)
    if args.truth_command == "plan":
        plan = parse_truth_plan(
            parse_truth_json_object(Path(args.plan).read_bytes(), label="truth plan")
        )
        if args.action == "preview":
            _write(service.preview_plan(plan).to_dict(), args.output)
        else:
            if not args.fingerprint:
                raise ValueError("truth plan apply requires an exact fingerprint")
            _write(service.apply_plan(plan, fingerprint=args.fingerprint).to_dict(), args.output)
        return 0
    if args.truth_command == "preview":
        _write(service.preview(_operation_file(args.operation)).to_dict(), args.output)
        return 0
    if args.truth_command == "apply":
        result = service.apply(
            _operation_file(args.operation),
            expected_revision=args.expected_revision,
            fingerprint=args.fingerprint,
        )
        _write(result.to_dict(), args.output)
        return 0
    operation = _convenience_operation(args)
    if operation is not None:
        _write(service.preview(operation).to_dict(), args.output)
        return 0
    if args.truth_command == "resolve":
        document = service.resolved(args.scope_id)
        if args.format == "json":
            rendered = _render(document)
        elif args.format == "yaml":
            rendered = yaml.safe_dump(document, sort_keys=False, allow_unicode=True)
        else:
            lines = ["# Resolved truths", ""]
            for item in document["truths"]:
                if item["value"] is True:
                    lines.append(f"- **{item['id']}** — {item['statement']}")
            rendered = "\n".join(lines).rstrip() + "\n"
        _write(rendered, args.output)
        return 0
    if args.truth_command == "bind":
        ledger = service.store.load()
        binding_store = TruthBindingStore(args.bindings)
        context = inspect_repository_context(Path(args.repository_path))
        detected = context.repository
        if args.provider == "auto":
            repository = detected or RepositoryIdentity(
                "local", args.full_name or f"local/{context.repository_root.name}"
            )
        else:
            if args.provider == "git" and detected is None and not args.hostname:
                raise ValueError("manual generic Git binding requires --hostname")
            if not args.full_name:
                raise ValueError("manual repository binding requires --full-name")
            repository = RepositoryIdentity(
                provider=args.provider,
                full_name=args.full_name,
                hostname=args.hostname,
            )
        if args.repository_id is not None:
            repository = RepositoryIdentity(
                repository.provider,
                repository.full_name,
                repository_id=args.repository_id,
                hostname=repository.hostname,
            )
        binding_store.add(
            ledger,
            TruthBinding(
                id=args.binding_id,
                project_scope_id=args.project_scope_id,
                repository_path=Path(args.repository_path),
                repository=repository,
                repository_stable_id=context.stable_id,
                git_common_dir_hash=context.git_common_dir_hash,
            ),
        )
        _write({"binding_id": args.binding_id, "created": True}, None)
        return 0
    if args.truth_command == "materialize":
        binding_store = TruthBindingStore(args.bindings)
        materialization_service = TruthService(service.store, binding_store)
        if args.action == "preview":
            _write(
                materialization_service.materialization_preview(
                    args.binding_id,
                    discard_working_change=args.discard_working_change,
                ),
                args.output,
            )
            return 0
        if args.expected_revision is None or not args.fingerprint:
            raise ValueError("materialization apply requires exact revision and fingerprint")
        _write(
            materialization_service.apply_materialization(
                args.binding_id,
                expected_revision=args.expected_revision,
                fingerprint=args.fingerprint,
                discard_working_change=args.discard_working_change,
            ),
            args.output,
        )
        return 0
    if args.truth_command == "sync":
        binding_store = TruthBindingStore(args.bindings)
        sync_results = reconcile_truth_bindings(
            TruthService(service.store, binding_store), binding_store
        )
        _write({"sync": [item.to_dict() for item in sync_results]}, args.output)
        return 0
    if args.truth_command == "watch":
        binding_store = TruthBindingStore(args.bindings)
        watcher = TruthPollingWatcher(
            TruthService(service.store, binding_store),
            binding_store,
            interval_seconds=args.interval,
        )
        watcher.start()
        try:
            while True:
                time.sleep(0.25)
        except KeyboardInterrupt:
            watcher.stop()
        return 0
    if args.truth_command == "proposal":
        if args.action == "list":
            _write(service.proposals(), args.output)
            return 0
        if args.action == "preview":
            if not args.proposal_id:
                raise ValueError("proposal preview requires proposal_id")
            _write(
                service.proposal_preview(
                    args.proposal_id, withdrawal_choice=args.withdrawal_choice
                ),
                args.output,
            )
            return 0
        if args.action == "reject-preview":
            if not args.proposal_id:
                raise ValueError("proposal rejection preview requires proposal_id")
            _write(service.proposal_rejection_preview(args.proposal_id), args.output)
            return 0
        if not args.proposal_id or args.expected_revision is None:
            raise ValueError("proposal decision requires proposal_id and --expected-revision")
        if args.action == "accept":
            if not args.fingerprint:
                raise ValueError("proposal acceptance requires --fingerprint")
            result = service.accept_proposal(
                args.proposal_id,
                expected_revision=args.expected_revision,
                fingerprint=args.fingerprint,
                withdrawal_choice=args.withdrawal_choice,
            )
            _write(result.to_dict(), args.output)
        else:
            if not args.fingerprint:
                raise ValueError("proposal rejection requires --fingerprint")
            result = service.reject_proposal(
                args.proposal_id,
                expected_revision=args.expected_revision,
                fingerprint=args.fingerprint,
            )
            _write({"proposal_id": args.proposal_id, **result.to_dict()}, args.output)
        return 0
    if args.truth_command == "history":
        _write(service.history(truth_id=args.truth_id), args.output)
        return 0
    if args.truth_command == "backup":
        _write(create_truth_backup(service.store, args.output).to_dict(), None)
        return 0
    raise ValueError("truth command is unsupported")
