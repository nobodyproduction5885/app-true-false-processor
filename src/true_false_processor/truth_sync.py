from __future__ import annotations

import copy
import hashlib
import re
import threading
from dataclasses import dataclass
from typing import Any, cast

import yaml

from .schema import SchemaError
from .truth_bindings import (
    TRUTH_PROJECTION_FILENAME,
    TruthBinding,
    TruthBindingStore,
    binding_target_scope,
    inspect_repository_context,
    materialize_truth_binding,
)
from .truth_models import (
    TruthExternalProposalContext,
    TruthProposalOperation,
    TruthProposalOrigin,
    TruthProposalPlan,
    TruthProposalPlanStep,
    TruthProposalStatus,
    truth_proposal_plan_fingerprint,
)
from .truth_projection import validate_projection_privacy
from .truth_service import TruthService
from .truth_validation import MAX_TRUTH_DOCUMENT_BYTES, validate_truth_projection_document

_ABSOLUTE_PATH = re.compile(r"(?:^[A-Za-z]:[\\/]|^/(?:Users|home|var|tmp)/|^\\\\)")


class TruthProjectionConflict(ValueError):
    """External projection content is unsafe, stale, foreign, or tampered."""


@dataclass(frozen=True)
class TruthSyncResult:
    binding_id: str
    status: str
    proposal_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "binding_id": self.binding_id,
            "status": self.status,
            "proposal_ids": list(self.proposal_ids),
        }


class _UniqueKeyLoader(yaml.SafeLoader):
    pass


def _construct_mapping(loader: _UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False) -> Any:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise TruthProjectionConflict("truth projection contains duplicate mapping keys")
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def _parse_working_projection(content: bytes) -> dict[str, Any]:
    if len(content) > MAX_TRUTH_DOCUMENT_BYTES:
        raise TruthProjectionConflict("truth projection is outside the supported size limit")
    try:
        text = content.decode("utf-8", errors="strict")
        raw = yaml.load(text, Loader=_UniqueKeyLoader)
    except TruthProjectionConflict:
        raise
    except (UnicodeDecodeError, yaml.YAMLError, RecursionError) as exc:
        raise TruthProjectionConflict("truth projection is malformed") from exc
    if not isinstance(raw, dict):
        raise TruthProjectionConflict("truth projection must contain a mapping")
    document = cast(dict[str, Any], raw)
    _reject_path_content(document)
    return document


def _validate_working_shape(document: dict[str, Any]) -> None:
    normalized = copy.deepcopy(document)
    scopes = normalized.get("scopes")
    if isinstance(scopes, dict):
        for scope_name, domains in list(scopes.items()):
            if isinstance(domains, dict):
                for domain_name, blocks in list(domains.items()):
                    if isinstance(blocks, list):
                        for block in blocks:
                            if isinstance(block, dict) and block.get("value") is False:
                                block["value"] = True
                        if not blocks:
                            del domains[domain_name]
                if not domains:
                    del scopes[scope_name]
    try:
        validate_truth_projection_document(normalized)
    except SchemaError as exc:
        raise TruthProjectionConflict("truth projection does not match the required shape") from exc


def _reject_path_content(value: Any) -> None:
    try:
        validate_projection_privacy(value)
    except ValueError as exc:
        raise TruthProjectionConflict("truth projection contains private content") from exc
    if isinstance(value, dict):
        for key, item in value.items():
            if "path" in str(key).casefold() or "directory" in str(key).casefold():
                raise TruthProjectionConflict("truth projection contains path-bearing content")
            _reject_path_content(item)
    elif isinstance(value, list):
        for item in value:
            _reject_path_content(item)
    elif isinstance(value, str) and _ABSOLUTE_PATH.search(value):
        raise TruthProjectionConflict("truth projection contains path-bearing content")


def _flatten(document: dict[str, Any]) -> dict[str, tuple[str, str, dict[str, Any]]]:
    result: dict[str, tuple[str, str, dict[str, Any]]] = {}
    scopes = cast(dict[str, dict[str, list[dict[str, Any]]]], document["scopes"])
    for scope_kind, domains in scopes.items():
        for domain, blocks in domains.items():
            for block in blocks:
                block_id = str(block["id"])
                if block_id in result:
                    raise TruthProjectionConflict(
                        "truth projection contains duplicate truth blocks"
                    )
                result[block_id] = (scope_kind, domain, copy.deepcopy(block))
    return result


def _application_owned_matches(edited: dict[str, Any], base: dict[str, Any]) -> bool:
    for key in (
        "schema",
        "kind",
        "ledger_id",
        "ledger_revision",
        "resolved_for",
        "instructions",
    ):
        if edited.get(key) != base.get(key):
            return False
    return edited.get("projection_hash") == base.get("projection_hash")


def sync_truth_binding(
    service: TruthService,
    binding_store: TruthBindingStore,
    binding: TruthBinding,
) -> TruthSyncResult:
    ledger = service.store.load()
    state = binding_store.materialization_state(ledger_id=ledger.id, binding_id=binding.id)
    target = binding.repository_path / TRUTH_PROJECTION_FILENAME
    if not target.exists():
        materialize_truth_binding(ledger, binding_store, binding)
        return TruthSyncResult(binding.id, "rematerialized")
    if target.is_symlink() or not target.is_file():
        raise TruthProjectionConflict("truth projection target is not a regular file")
    content = target.read_bytes()
    file_hash = "sha256:" + hashlib.sha256(content).hexdigest().upper()
    if state is not None and state.get("file_sha256") == file_hash:
        if (
            int(state.get("ledger_revision", -1)) < ledger.revision
            or state.get("status") == "stale_after_commit"
        ):
            refreshed = materialize_truth_binding(
                ledger,
                binding_store,
                binding,
                expected_current_sha256=file_hash,
                enforce_expected_current=True,
            )
            return TruthSyncResult(
                binding.id,
                "rematerialized" if refreshed.status == "materialized" else "current",
            )
        return TruthSyncResult(binding.id, "self_write")
    if state is None or not isinstance(state.get("base_projection"), dict):
        raise TruthProjectionConflict("truth projection has no known materialized base")
    base = cast(dict[str, Any], state["base_projection"])
    edited = _parse_working_projection(content)
    if not _application_owned_matches(edited, base):
        raise TruthProjectionConflict("truth projection application-owned fields were modified")
    _validate_working_shape(edited)
    base_blocks = _flatten(base)
    edited_blocks = _flatten(edited)
    canonical = service.store.load()
    truth_by_id = {item.id: item for item in canonical.truths}
    assignment_by_key = {(item.truth_id, item.scope_id): item for item in canonical.assignments}
    scope_by_id = {item.id: item for item in canonical.scopes}
    steps: list[TruthProposalPlanStep] = []
    withdrawals: list[tuple[str, str]] = []

    for truth_id in sorted(base_blocks.keys() - edited_blocks.keys()):
        base_block = base_blocks[truth_id][2]
        scope_id = str(base_block["origin_scope_id"])
        assignment = assignment_by_key.get((truth_id, scope_id))
        if assignment is None:
            raise TruthProjectionConflict("truth projection withdrawal target is unavailable")
        withdrawals.append((truth_id, scope_id))
        steps.append(
            TruthProposalPlanStep(
                operation=TruthProposalOperation.REAFFIRM,
                truth_id=truth_id,
                scope_id=scope_id,
                payload={},
                before=assignment.to_dict(),
                after=None,
            )
        )

    for truth_id in sorted(edited_blocks):
        scope_kind, domain, edited_block = edited_blocks[truth_id]
        target_scope_id = str(edited_block["origin_scope_id"])
        target_scope = scope_by_id.get(target_scope_id)
        if target_scope is None or target_scope.kind.value != scope_kind or target_scope.archived:
            raise TruthProjectionConflict("truth projection scope identity is invalid")
        base_entry = base_blocks.get(truth_id)
        definition = truth_by_id.get(truth_id)
        if base_entry is None:
            desired_definition = {
                "id": truth_id,
                "statement": edited_block["statement"],
                "context": copy.deepcopy(edited_block.get("context", [])),
                "domain_path": domain.split("."),
                "order": int(edited_block.get("order", 0)),
                "default_change_control": edited_block["change_control"],
                "archived": False,
            }
            if definition is None:
                steps.append(
                    TruthProposalPlanStep(
                        operation=TruthProposalOperation.CREATE_TRUTH,
                        truth_id=truth_id,
                        scope_id=None,
                        payload=copy.deepcopy(desired_definition),
                        before=None,
                        after=desired_definition,
                    )
                )
            elif definition.to_dict() != desired_definition:
                steps.append(
                    TruthProposalPlanStep(
                        operation=TruthProposalOperation.UPDATE_TRUTH,
                        truth_id=truth_id,
                        scope_id=None,
                        payload=copy.deepcopy(desired_definition),
                        before=definition.to_dict(),
                        after=copy.deepcopy(desired_definition),
                    )
                )
            existing_assignment = assignment_by_key.get((truth_id, target_scope_id))
            steps.append(
                TruthProposalPlanStep(
                    operation=TruthProposalOperation.ASSIGN_TRUE,
                    truth_id=truth_id,
                    scope_id=target_scope_id,
                    payload={},
                    before=(
                        existing_assignment.to_dict() if existing_assignment is not None else None
                    ),
                    after=None,
                )
            )
            continue

        base_scope, base_domain, base_block = base_entry
        if edited_block == base_block and scope_kind == base_scope and domain == base_domain:
            continue
        if definition is None:
            raise TruthProjectionConflict("truth projection references an unknown truth")
        definition_after = definition.to_dict()
        definition_changed = False
        for key, value in {
            "statement": edited_block["statement"],
            "context": copy.deepcopy(edited_block.get("context", [])),
            "domain_path": domain.split("."),
            "order": int(edited_block.get("order", definition.order)),
        }.items():
            if definition_after[key] != value:
                definition_after[key] = value
                definition_changed = True
        if definition_changed:
            steps.append(
                TruthProposalPlanStep(
                    operation=TruthProposalOperation.UPDATE_TRUTH,
                    truth_id=truth_id,
                    scope_id=None,
                    payload=copy.deepcopy(definition_after),
                    before=definition.to_dict(),
                    after=copy.deepcopy(definition_after),
                )
            )

        base_scope_id = str(base_block["origin_scope_id"])
        base_assignment = assignment_by_key.get((truth_id, base_scope_id))
        if base_assignment is None:
            raise TruthProjectionConflict("truth projection assignment target is unavailable")
        if target_scope_id != base_scope_id:
            steps.extend(
                (
                    TruthProposalPlanStep(
                        operation=TruthProposalOperation.UNSET_ASSIGNMENT,
                        truth_id=truth_id,
                        scope_id=base_scope_id,
                        payload={},
                        before=base_assignment.to_dict(),
                        after=None,
                    ),
                    TruthProposalPlanStep(
                        operation=TruthProposalOperation.ASSIGN_TRUE,
                        truth_id=truth_id,
                        scope_id=target_scope_id,
                        payload={},
                        before=None,
                        after=None,
                    ),
                )
            )
        elif edited_block.get("value") is False:
            steps.append(
                TruthProposalPlanStep(
                    operation=TruthProposalOperation.ASSIGN_FALSE,
                    truth_id=truth_id,
                    scope_id=target_scope_id,
                    payload={},
                    before=base_assignment.to_dict(),
                    after=None,
                )
            )
        if edited_block.get("change_control") != base_block.get("change_control"):
            steps.append(
                TruthProposalPlanStep(
                    operation=TruthProposalOperation.CHANGE_CONTROL,
                    truth_id=truth_id,
                    scope_id=target_scope_id,
                    payload={"change_control": edited_block["change_control"]},
                    before=(
                        base_assignment.to_dict() if target_scope_id == base_scope_id else None
                    ),
                    after=None,
                )
            )

    withdrawal_choices = ("false", "unset", "archive", "reject") if withdrawals else ()
    plan = TruthProposalPlan(tuple(steps), withdrawal_choices)
    diff_fingerprint = truth_proposal_plan_fingerprint(plan)
    if not steps:
        binding_store.record_reconciliation(
            ledger_id=canonical.id,
            binding_id=binding.id,
            file_sha256=file_hash,
            diff_fingerprint=diff_fingerprint,
            pending_proposal_id=None,
            status="resolved",
        )
        return TruthSyncResult(binding.id, "no_changes")

    target_scope_id, branch_ref, detached_commit = binding_target_scope(canonical, binding)
    repository_context = inspect_repository_context(binding.repository_path)
    if (
        repository_context.branch_ref != branch_ref
        or repository_context.detached_commit != detached_commit
    ):
        raise TruthProjectionConflict("truth projection repository ref changed during sync")
    external_context = TruthExternalProposalContext(
        binding_id=binding.id,
        project_scope_id=binding.project_scope_id,
        target_scope_id=target_scope_id,
        repository=binding.repository,
        branch_ref=branch_ref,
        detached_commit=detached_commit,
        observed_file_sha256=file_hash,
        base_file_sha256=str(state["file_sha256"]),
        base_projection_hash=str(base["projection_hash"]),
        diff_fingerprint=diff_fingerprint,
        repository_stable_id=repository_context.stable_id,
    )
    pending_for_binding = [
        item
        for item in service.store.load().proposals
        if item.status is TruthProposalStatus.PENDING
        and item.external_context is not None
        and item.external_context.binding_id == binding.id
    ]
    exact_pending = next(
        (
            item
            for item in reversed(pending_for_binding)
            if item.external_context == external_context
            and truth_proposal_plan_fingerprint(item.plan) == diff_fingerprint
        ),
        None,
    )
    if exact_pending is not None:
        try:
            binding_store.record_reconciliation(
                ledger_id=canonical.id,
                binding_id=binding.id,
                file_sha256=file_hash,
                diff_fingerprint=diff_fingerprint,
                pending_proposal_id=exact_pending.id,
                status="pending",
            )
        except (OSError, ValueError, SchemaError):
            return TruthSyncResult(binding.id, "stale_after_commit", (exact_pending.id,))
        return TruthSyncResult(binding.id, "already_pending", (exact_pending.id,))

    supersede_id = pending_for_binding[-1].id if pending_for_binding else None
    first = steps[0]
    proposal = service.create_proposal(
        operation=first.operation,
        truth_id=(withdrawals[0][0] if withdrawals else first.truth_id),
        scope_id=(withdrawals[0][1] if withdrawals else first.scope_id),
        projection_hash=str(base["projection_hash"]),
        before={"projection_hash": base["projection_hash"]},
        after={"diff_fingerprint": diff_fingerprint},
        origin=TruthProposalOrigin.FILE,
        base_revision=int(base["ledger_revision"]),
        plan=plan,
        external_context=external_context,
        supersede_proposal_id=supersede_id,
        reason="external_projection_diff",
    )
    try:
        binding_store.record_reconciliation(
            ledger_id=canonical.id,
            binding_id=binding.id,
            file_sha256=file_hash,
            diff_fingerprint=diff_fingerprint,
            pending_proposal_id=proposal.id,
            status="pending",
        )
    except (OSError, ValueError, SchemaError):
        return TruthSyncResult(binding.id, "stale_after_commit", (proposal.id,))
    return TruthSyncResult(binding.id, "proposals_created", (proposal.id,))


def reconcile_truth_bindings(
    service: TruthService, binding_store: TruthBindingStore
) -> tuple[TruthSyncResult, ...]:
    ledger = service.store.load()
    return tuple(
        sync_truth_binding(service, binding_store, binding)
        for binding in binding_store.bindings(ledger_id=ledger.id)
    )


class TruthPollingWatcher:
    def __init__(
        self,
        service: TruthService,
        binding_store: TruthBindingStore,
        *,
        interval_seconds: float = 1.0,
    ) -> None:
        if interval_seconds < 0.1:
            raise ValueError("truth watcher interval is too short")
        self.service = service
        self.binding_store = binding_store
        self.interval_seconds = interval_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_error_code: str | None = None
        self._observed_hashes: dict[str, str] = {}
        self._reconciled_hashes: dict[str, str] = {}

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="truth-watcher", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                ledger = self.service.store.load()
                for binding in self.binding_store.bindings(ledger_id=ledger.id):
                    target = binding.repository_path / TRUTH_PROJECTION_FILENAME
                    observed = (
                        "missing"
                        if not target.exists()
                        else "sha256:" + hashlib.sha256(target.read_bytes()).hexdigest().upper()
                    )
                    if (
                        self._observed_hashes.get(binding.id) == observed
                        and self._reconciled_hashes.get(binding.id) != observed
                    ):
                        sync_truth_binding(self.service, self.binding_store, binding)
                        self._reconciled_hashes[binding.id] = observed
                    elif self._observed_hashes.get(binding.id) != observed:
                        self._reconciled_hashes.pop(binding.id, None)
                    self._observed_hashes[binding.id] = observed
                self.last_error_code = None
            except (OSError, ValueError, SchemaError):
                self.last_error_code = "truth_sync_failed"
            self._stop.wait(self.interval_seconds)

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            if self._thread.is_alive():
                raise RuntimeError("truth watcher did not stop cleanly")
