from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class TruthScopeKind(StrEnum):
    GLOBAL = "global"
    PROJECT = "project"
    BRANCH = "branch"


class TruthChangeControl(StrEnum):
    OWNER_ONLY = "owner_only"
    SCOPE_OVERRIDE = "scope_override"
    EDITABLE = "editable"


class TruthAssignmentState(StrEnum):
    TRUE = "true"
    FALSE = "false"
    UNSET = "unset"


class TruthProposalOrigin(StrEnum):
    FILE = "file"
    BROWSER = "browser"
    CLI = "cli"
    API = "api"
    MCP = "mcp"


class TruthProposalStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    SUPERSEDED = "superseded"


class TruthProposalOperation(StrEnum):
    CREATE_SCOPE = "create_scope"
    UPDATE_SCOPE = "update_scope"
    ARCHIVE_SCOPE = "archive_scope"
    CREATE_TRUTH = "create_truth"
    UPDATE_TRUTH = "update_truth"
    ARCHIVE_TRUTH = "archive_truth"
    ASSIGN_TRUE = "assign_true"
    ASSIGN_FALSE = "assign_false"
    UNSET_ASSIGNMENT = "unset_assignment"
    CHANGE_CONTROL = "change_control"
    RESCOPE = "rescope"
    REORDER = "reorder"
    REAFFIRM = "reaffirm"
    REVERT = "revert"


class TruthEventKind(StrEnum):
    LEDGER_INITIALIZED = "ledger_initialized"
    SCOPE_CREATED = "scope_created"
    SCOPE_UPDATED = "scope_updated"
    SCOPE_ARCHIVED = "scope_archived"
    TRUTH_CREATED = "truth_created"
    TRUTH_UPDATED = "truth_updated"
    TRUTH_ARCHIVED = "truth_archived"
    ASSIGNED_TRUE = "assigned_true"
    ASSIGNED_FALSE = "assigned_false"
    ASSIGNMENT_UNSET = "assignment_unset"
    CHANGE_CONTROL_CHANGED = "change_control_changed"
    PROPOSAL_CREATED = "proposal_created"
    PROPOSAL_ACCEPTED = "proposal_accepted"
    PROPOSAL_REJECTED = "proposal_rejected"
    PROPOSAL_SUPERSEDED = "proposal_superseded"
    TRUTH_REAFFIRMED = "truth_reaffirmed"
    TRUTH_REVERTED = "truth_reverted"
    EXTERNAL_CHANGE_DETECTED = "external_change_detected"
    PROJECTION_MATERIALIZED = "projection_materialized"


TruthMetadataValue = str | int | float | bool | None
TruthEventState = dict[str, Any] | None


@dataclass(frozen=True)
class RepositoryIdentity:
    provider: str
    full_name: str
    repository_id: str | int | None = None
    hostname: str | None = None

    def to_dict(self) -> dict[str, Any]:
        document: dict[str, Any] = {
            "provider": self.provider,
            "full_name": self.full_name,
        }
        if self.repository_id is not None:
            document["repository_id"] = self.repository_id
        if self.hostname is not None:
            document["hostname"] = self.hostname
        return document


@dataclass(frozen=True)
class TruthScope:
    id: str
    kind: TruthScopeKind
    parent_id: str | None
    title: str
    order: int = 0
    archived: bool = False
    repository: RepositoryIdentity | None = None
    ref: str | None = None

    def to_dict(self) -> dict[str, Any]:
        document: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind.value,
            "parent_id": self.parent_id,
            "title": self.title,
            "order": self.order,
            "archived": self.archived,
        }
        if self.repository is not None:
            document["repository"] = self.repository.to_dict()
        if self.ref is not None:
            document["ref"] = self.ref
        return document


@dataclass(frozen=True)
class TruthDefinition:
    id: str
    statement: str
    context: tuple[str, ...]
    domain_path: tuple[str, ...]
    order: int
    default_change_control: TruthChangeControl
    archived: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "statement": self.statement,
            "context": list(self.context),
            "domain_path": list(self.domain_path),
            "order": self.order,
            "default_change_control": self.default_change_control.value,
            "archived": self.archived,
        }


@dataclass(frozen=True)
class TruthAssignment:
    truth_id: str
    scope_id: str
    value: bool
    change_control: TruthChangeControl
    established_revision: int
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "truth_id": self.truth_id,
            "scope_id": self.scope_id,
            "value": self.value,
            "change_control": self.change_control.value,
            "established_revision": self.established_revision,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class TruthProposalPlanStep:
    operation: TruthProposalOperation
    truth_id: str | None
    scope_id: str | None
    payload: dict[str, Any]
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "operation": self.operation.value,
            "truth_id": self.truth_id,
            "scope_id": self.scope_id,
            "payload": copy.deepcopy(self.payload),
            "before": copy.deepcopy(self.before),
            "after": copy.deepcopy(self.after),
        }


@dataclass(frozen=True)
class TruthProposalPlan:
    steps: tuple[TruthProposalPlanStep, ...]
    withdrawal_choices: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "steps": [step.to_dict() for step in self.steps],
            "withdrawal_choices": list(self.withdrawal_choices),
        }


def truth_proposal_plan_fingerprint(plan: TruthProposalPlan) -> str:
    encoded = json.dumps(
        plan.to_dict(), separators=(",", ":"), sort_keys=True, ensure_ascii=False
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest().upper()


@dataclass(frozen=True)
class TruthExternalProposalContext:
    binding_id: str
    project_scope_id: str
    target_scope_id: str
    repository: RepositoryIdentity
    branch_ref: str | None
    detached_commit: str | None
    observed_file_sha256: str
    base_file_sha256: str
    base_projection_hash: str
    diff_fingerprint: str
    repository_stable_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        document = {
            "binding_id": self.binding_id,
            "project_scope_id": self.project_scope_id,
            "target_scope_id": self.target_scope_id,
            "repository": self.repository.to_dict(),
            "branch_ref": self.branch_ref,
            "detached_commit": self.detached_commit,
            "observed_file_sha256": self.observed_file_sha256,
            "base_file_sha256": self.base_file_sha256,
            "base_projection_hash": self.base_projection_hash,
            "diff_fingerprint": self.diff_fingerprint,
        }
        if self.repository_stable_id is not None:
            document["repository_stable_id"] = self.repository_stable_id
        return document


@dataclass(frozen=True)
class TruthProposal:
    id: str
    operation: TruthProposalOperation
    truth_id: str | None
    scope_id: str | None
    base_revision: int
    projection_hash: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    origin: TruthProposalOrigin
    created_at: str
    status: TruthProposalStatus
    plan: TruthProposalPlan
    external_context: TruthExternalProposalContext | None = None
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "operation": self.operation.value,
            "truth_id": self.truth_id,
            "scope_id": self.scope_id,
            "base_revision": self.base_revision,
            "projection_hash": self.projection_hash,
            "before": copy.deepcopy(self.before),
            "after": copy.deepcopy(self.after),
            "origin": self.origin.value,
            "created_at": self.created_at,
            "status": self.status.value,
            "plan": self.plan.to_dict(),
            "external_context": (
                self.external_context.to_dict() if self.external_context is not None else None
            ),
            "reason": self.reason,
        }


@dataclass(frozen=True)
class TruthEvent:
    id: str
    kind: TruthEventKind
    revision: int
    occurred_at: str
    truth_id: str | None = None
    scope_id: str | None = None
    proposal_id: str | None = None
    operation: TruthProposalOperation | None = None
    before: TruthEventState = None
    after: TruthEventState = None
    content_hash: str = ""
    reason: str = ""
    metadata: dict[str, TruthMetadataValue] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind.value,
            "revision": self.revision,
            "occurred_at": self.occurred_at,
            "truth_id": self.truth_id,
            "scope_id": self.scope_id,
            "proposal_id": self.proposal_id,
            "operation": self.operation.value if self.operation is not None else None,
            "before": copy.deepcopy(self.before),
            "after": copy.deepcopy(self.after),
            "content_hash": self.content_hash,
            "reason": self.reason,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class TruthLedger:
    schema_version: str
    id: str
    revision: int
    created_at: str
    updated_at: str
    scopes: tuple[TruthScope, ...]
    truths: tuple[TruthDefinition, ...]
    assignments: tuple[TruthAssignment, ...]
    proposals: tuple[TruthProposal, ...]
    events: tuple[TruthEvent, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "ledger_id": self.id,
            "revision": self.revision,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "scopes": [item.to_dict() for item in self.scopes],
            "truths": [item.to_dict() for item in self.truths],
            "assignments": [item.to_dict() for item in self.assignments],
            "proposals": [item.to_dict() for item in self.proposals],
            "events": [item.to_dict() for item in self.events],
        }


@dataclass(frozen=True)
class ResolvedTruth:
    truth_id: str
    value: bool | None
    statement: str
    context: tuple[str, ...]
    domain_path: tuple[str, ...]
    order: int
    origin_scope_id: str | None
    target_scope_chain: tuple[str, ...]
    change_control: TruthChangeControl
    established_revision: int | None
    blocked_override_scope_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class TruthResolution:
    ledger_id: str
    ledger_revision: int
    target_scope_id: str
    scope_chain: tuple[str, ...]
    truths: tuple[ResolvedTruth, ...]

    @property
    def effective_true_truths(self) -> tuple[ResolvedTruth, ...]:
        return tuple(item for item in self.truths if item.value is True)


@dataclass(frozen=True)
class TruthProjectionTarget:
    project_scope_id: str
    repository: RepositoryIdentity
    branch_ref: str | None = None
    detached_commit: str | None = None
