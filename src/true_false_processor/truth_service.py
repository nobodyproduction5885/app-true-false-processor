from __future__ import annotations

import copy
import hashlib
import json
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from .schema import SchemaError
from .truth_authorization import (
    TruthOwnerAuthorizationContext,
    TruthOwnerAuthorizationManager,
)
from .truth_bindings import (
    TRUTH_PROJECTION_FILENAME,
    MaterializationResult,
    TruthBindingStore,
    binding_target_scope,
    expected_truth_projection,
    inspect_repository_context,
    inspect_truth_working_copy,
    materialize_truth_binding,
    repository_identities_match,
)
from .truth_models import (
    TruthEvent,
    TruthEventKind,
    TruthExternalProposalContext,
    TruthLedger,
    TruthProposal,
    TruthProposalOperation,
    TruthProposalOrigin,
    TruthProposalPlan,
    TruthProposalPlanStep,
    TruthProposalStatus,
    truth_proposal_plan_fingerprint,
)
from .truth_operations import (
    TruthApplyResult,
    TruthMutationPreview,
    TruthOperation,
    TruthOperationKind,
    TruthOwnerOnlyConflict,
    TruthPreviewConflict,
    _mutate_document,
    apply_truth_operation,
    preview_truth_operation,
)
from .truth_plans import TruthOperationPlan, TruthPlanPreview, parse_truth_plan
from .truth_resolution import resolve_truths
from .truth_store import TruthLedgerStore
from .truth_validation import compute_truth_event_hash, parse_truth_ledger

MAX_PROPOSAL_STATE_BYTES = 64 * 1024


def _next_timestamp(ledger: TruthLedger) -> str:
    """Return a deterministic service-owned timestamp after the canonical head."""
    latest = datetime.fromisoformat(ledger.updated_at.replace("Z", "+00:00"))
    for event in ledger.events[-1:]:
        event_time = datetime.fromisoformat(event.occurred_at.replace("Z", "+00:00"))
        latest = max(latest, event_time)
    return (latest + timedelta(microseconds=1)).astimezone(UTC).isoformat().replace("+00:00", "Z")


def _normalize_new_revision(value: Any, *, base_revision: int, revision: int) -> None:
    if isinstance(value, dict):
        if (
            isinstance(value.get("established_revision"), int)
            and value["established_revision"] > base_revision
        ):
            value["established_revision"] = revision
        for item in value.values():
            _normalize_new_revision(item, base_revision=base_revision, revision=revision)
    elif isinstance(value, list):
        for item in value:
            _normalize_new_revision(item, base_revision=base_revision, revision=revision)


def _safe_state(value: dict[str, Any] | None) -> dict[str, Any] | None:
    if value is None:
        return None
    content = json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False)
    if len(content.encode("utf-8")) > MAX_PROPOSAL_STATE_BYTES:
        raise SchemaError("truth proposal state is outside the supported size limit")
    normalized = cast(dict[str, Any], json.loads(content))
    _reject_private_proposal_state(normalized)
    return normalized


def _scope_exact_impact(
    before: TruthLedger, after: TruthLedger
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    def resolved(ledger: TruthLedger) -> dict[tuple[str, str], dict[str, Any]]:
        result: dict[tuple[str, str], dict[str, Any]] = {}
        for scope in ledger.scopes:
            if scope.archived:
                continue
            for item in resolve_truths(ledger, scope.id).truths:
                result[(scope.id, item.truth_id)] = {
                    "value": item.value,
                    "origin_scope_id": item.origin_scope_id,
                    "change_control": item.change_control.value,
                    "statement": item.statement,
                    "context": list(item.context),
                    "domain_path": list(item.domain_path),
                    "order": item.order,
                }
        return result

    prior = resolved(before)
    candidate = resolved(after)
    changes: list[dict[str, Any]] = []
    additions: list[str] = []
    removals: list[str] = []
    for scope_id, truth_id in sorted(set(prior) | set(candidate)):
        old = prior.get((scope_id, truth_id))
        new = candidate.get((scope_id, truth_id))
        if old == new:
            continue
        changes.append(
            {
                "scope_id": scope_id,
                "truth_id": truth_id,
                "prior_resolved_value": old.get("value") if old is not None else None,
                "candidate_resolved_value": new.get("value") if new is not None else None,
                "prior_origin_scope": (old.get("origin_scope_id") if old is not None else None),
                "candidate_origin_scope": (new.get("origin_scope_id") if new is not None else None),
                "prior_change_control": (old.get("change_control") if old is not None else None),
                "candidate_change_control": (
                    new.get("change_control") if new is not None else None
                ),
                "prior_definition": old,
                "candidate_definition": new,
            }
        )
        qualified = f"{scope_id}:{truth_id}"
        if (
            old is not None
            and old.get("value") is True
            and (new is None or new.get("value") is not True)
        ):
            removals.append(qualified)
        if (
            new is not None
            and new.get("value") is True
            and (old is None or old.get("value") is not True)
        ):
            additions.append(qualified)
        if (
            old is not None
            and new is not None
            and old.get("value") is True
            and new.get("value") is True
            and old.get("origin_scope_id") != new.get("origin_scope_id")
        ):
            removals.append(qualified)
            additions.append(qualified)
    return changes, sorted(set(additions)), sorted(set(removals))


def _proposal_review_changes(impact: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Describe exact resolved fields without interpreting authored content."""
    review = []
    for item in impact:
        prior = item["prior_definition"] or {}
        candidate = item["candidate_definition"] or {}
        changes = {}
        for field, source in (
            ("statement", "statement"),
            ("context", "context"),
            ("change_control", "change_control"),
            ("origin_scope", "origin_scope_id"),
            ("value", "value"),
            ("domain_path", "domain_path"),
            ("order", "order"),
        ):
            before, after = prior.get(source), candidate.get(source)
            if before != after:
                changes[field] = {"before": before, "after": after}
        review.append(
            {"scope_id": item["scope_id"], "truth_id": item["truth_id"], "changes": changes}
        )
    return review


def _proposal_impact_summary(review: list[dict[str, Any]]) -> str:
    if not review:
        return "No resolved context changes."
    summaries = []
    for item in review[:8]:
        fields = []
        for field, change in item["changes"].items():
            if field == "value":
                before = "Unset" if change["before"] is None else str(change["before"])
                after = "Unset" if change["after"] is None else str(change["after"])
                fields.append(f"value {before} to {after}")
            else:
                fields.append(f"{field.replace('_', ' ')} changed")
        description = ", ".join(fields) or "definition details changed (see technical evidence)"
        summaries.append(f"{item['scope_id']}:{item['truth_id']} {description}")
    return f"{len(review)} scope-qualified resolved context change(s): " + "; ".join(summaries)


def _reject_private_proposal_state(value: Any) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).casefold() in {
                "path",
                "local_path",
                "repository_path",
                "directory",
                "credentials",
                "password",
                "token",
                "secret",
                "remote_url",
            }:
                raise SchemaError("truth proposal state contains an unsupported private field")
            _reject_private_proposal_state(item)
    elif isinstance(value, list):
        for item in value:
            _reject_private_proposal_state(item)


def _proposal_event(
    proposal: TruthProposal,
    *,
    kind: TruthEventKind,
    revision: int,
    occurred_at: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> TruthEvent:
    event = TruthEvent(
        id=f"event.{uuid.uuid4().hex}",
        kind=kind,
        revision=revision,
        occurred_at=occurred_at,
        truth_id=proposal.truth_id,
        scope_id=proposal.scope_id,
        proposal_id=proposal.id,
        operation=proposal.operation,
        before={"entity": "proposal", "record": copy.deepcopy(before)} if before else None,
        after={"entity": "proposal", "record": copy.deepcopy(after)} if after else None,
        reason="",
    )
    return replace(event, content_hash=compute_truth_event_hash(event))


class TruthService:
    def __init__(
        self,
        store: TruthLedgerStore,
        binding_store: TruthBindingStore | None = None,
        owner_authorization: TruthOwnerAuthorizationManager | None = None,
    ) -> None:
        self.store = store
        self.binding_store = binding_store
        self.owner_authorization = owner_authorization or TruthOwnerAuthorizationManager()
        self.startup_status: dict[str, str] = {}

    def state(self) -> dict[str, Any]:
        ledger = self.store.load()
        bindings: list[dict[str, Any]] = []
        if self.binding_store is not None:
            bindings = [
                binding.portable_dict()
                for binding in self.binding_store.bindings(ledger_id=ledger.id)
            ]
        return {
            "schema_version": ledger.schema_version,
            "ledger_id": ledger.id,
            "revision": ledger.revision,
            "scopes": [item.to_dict() for item in ledger.scopes],
            "truths": [item.to_dict() for item in ledger.truths],
            "assignments": [item.to_dict() for item in ledger.assignments],
            "bindings": bindings,
        }

    def resolved(self, scope_id: str) -> dict[str, Any]:
        resolution = resolve_truths(self.store.load(), scope_id)
        return {
            "ledger_id": resolution.ledger_id,
            "ledger_revision": resolution.ledger_revision,
            "target_scope_id": resolution.target_scope_id,
            "scope_chain": list(resolution.scope_chain),
            "truths": [
                {
                    "id": item.truth_id,
                    "value": item.value,
                    "statement": item.statement,
                    "context": list(item.context),
                    "domain_path": list(item.domain_path),
                    "origin_scope_id": item.origin_scope_id,
                    "change_control": item.change_control.value,
                    "established_revision": item.established_revision,
                    "blocked_override_scope_ids": list(item.blocked_override_scope_ids),
                }
                for item in resolution.truths
            ],
        }

    def history(self, *, truth_id: str | None = None) -> dict[str, Any]:
        ledger = self.store.load()
        events = [
            event for event in ledger.events if truth_id is None or event.truth_id == truth_id
        ]
        return {
            "ledger_id": ledger.id,
            "revision": ledger.revision,
            "events": [event.to_dict() for event in events],
        }

    def proposals(self) -> dict[str, Any]:
        ledger = self.store.load()
        rendered: list[dict[str, Any]] = []
        for item in ledger.proposals:
            document = item.to_dict()
            if item.status is TruthProposalStatus.PENDING:
                if item.plan.withdrawal_choices:
                    document["decision"] = {
                        "expected_revision": ledger.revision,
                        "requires_owner_authorization": None,
                        "status": "selection_required",
                    }
                else:
                    try:
                        preview = self.proposal_preview(item.id)
                        document["decision"] = {
                            **preview,
                            "status": "ready",
                        }
                    except TruthPreviewConflict:
                        document["decision"] = {
                            "expected_revision": ledger.revision,
                            "requires_owner_authorization": False,
                            "status": "conflict",
                        }
            rendered.append(document)
        return {
            "ledger_id": ledger.id,
            "revision": ledger.revision,
            "proposals": rendered,
        }

    def _working_copy_state(self, ledger: TruthLedger) -> dict[str, Any]:
        if self.binding_store is None:
            return {}
        return {
            binding.id: inspect_truth_working_copy(ledger, self.binding_store, binding).to_dict()
            for binding in self.binding_store.bindings(ledger_id=ledger.id)
        }

    def _relevant_state(self, ledger: TruthLedger) -> dict[str, Any]:
        state = self._working_copy_state(ledger)
        blocked = {
            "pending_external_change",
            "conflict",
            "repository_rebind_required",
        }
        if any(str(item.get("status")) in blocked for item in state.values()):
            raise TruthPreviewConflict(
                "truth working copy must be synchronized or rebound before canonical changes"
            )
        return state

    def preview(self, operation: TruthOperation) -> TruthMutationPreview:
        ledger = self.store.load()
        canonical = replace(operation, occurred_at=_next_timestamp(ledger))
        try:
            return preview_truth_operation(
                ledger, canonical, relevant_state=self._relevant_state(ledger)
            )
        except TruthOwnerOnlyConflict:
            return preview_truth_operation(
                ledger,
                canonical,
                relevant_state=self._relevant_state(ledger),
                owner_authorized=True,
            )

    def owner_authorization_context(
        self,
        operation: TruthOperation,
        *,
        expected_revision: int,
        fingerprint: str,
    ) -> TruthOwnerAuthorizationContext:
        preview = self.preview(operation)
        if (
            preview.expected_revision != expected_revision
            or preview.fingerprint != fingerprint
            or not preview.requires_owner_authorization
        ):
            raise TruthPreviewConflict("truth owner authorization preview is stale")
        return TruthOwnerAuthorizationContext(
            ledger_id=preview.ledger_id,
            revision=preview.expected_revision,
            action_id=preview.operation.operation_id,
            fingerprint=preview.fingerprint,
        )

    def apply(
        self,
        operation: TruthOperation,
        *,
        expected_revision: int,
        fingerprint: str,
        owner_token: str | None = None,
    ) -> TruthApplyResult:
        ledger = self.store.load()
        if ledger.revision != expected_revision:
            raise TruthPreviewConflict("truth operation preview is stale")
        canonical = replace(operation, occurred_at=_next_timestamp(ledger))
        relevant_state = self._relevant_state(ledger)
        try:
            preview = preview_truth_operation(ledger, canonical, relevant_state=relevant_state)
        except TruthOwnerOnlyConflict:
            preview = preview_truth_operation(
                ledger,
                canonical,
                relevant_state=relevant_state,
                owner_authorized=True,
            )
        if preview.expected_revision != expected_revision or preview.fingerprint != fingerprint:
            raise TruthPreviewConflict("truth operation preview is stale")
        if preview.requires_owner_authorization:
            self.owner_authorization.consume(
                owner_token,
                TruthOwnerAuthorizationContext(
                    ledger_id=preview.ledger_id,
                    revision=preview.expected_revision,
                    action_id=preview.operation.operation_id,
                    fingerprint=preview.fingerprint,
                ),
            )
        precommit_state = self._relevant_state(ledger)
        if precommit_state != relevant_state:
            raise TruthPreviewConflict("truth working copy changed after preview")
        result = apply_truth_operation(
            self.store,
            canonical,
            expected_revision=expected_revision,
            fingerprint=fingerprint,
            relevant_state=precommit_state,
            owner_authorized=preview.requires_owner_authorization,
        )
        status, errors = self._refresh_materializations(
            result.ledger, expected_working_copies=precommit_state
        )
        return replace(
            result,
            materialization_errors=errors,
            materialization_status=status,
        )

    def _plan_preview(
        self, ledger: TruthLedger, plan: TruthOperationPlan, relevant_state: dict[str, Any]
    ) -> TruthPlanPreview:
        plan = parse_truth_plan(plan.to_dict())
        if plan.expected_revision != ledger.revision:
            raise TruthPreviewConflict("truth plan starting revision is stale")
        requires_owner = False
        try:
            candidate = self._atomic_operations_candidate(
                ledger, plan.operations, owner_authorized=False, plan_id=plan.plan_id
            )
        except TruthOwnerOnlyConflict:
            requires_owner = True
            candidate = self._atomic_operations_candidate(
                ledger, plan.operations, owner_authorized=True, plan_id=plan.plan_id
            )
        impact, additions, removals = _scope_exact_impact(ledger, candidate)
        review = _proposal_review_changes(impact)
        events = candidate.events[len(ledger.events) :]
        changes = []
        for index, event in enumerate(events):
            changes.append(
                {
                    "step": index + 1,
                    "operation_id": plan.operations[index].operation_id,
                    "kind": plan.operations[index].kind.value,
                    "truth_id": event.truth_id,
                    "scope_id": event.scope_id,
                    "statement": next(
                        (
                            truth.statement
                            for truth in candidate.truths
                            if truth.id == event.truth_id
                        ),
                        None,
                    ),
                    "context": next(
                        (
                            list(truth.context)
                            for truth in candidate.truths
                            if truth.id == event.truth_id
                        ),
                        [],
                    ),
                    "before": copy.deepcopy(event.before),
                    "after": copy.deepcopy(event.after),
                }
            )

        # Include entities changed indirectly by archive, rescope or revert, even
        # when the final effective true set has not changed.
        def changed_ids(before: list[dict[str, Any]], after: list[dict[str, Any]]) -> list[str]:
            def keyed(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
                return {
                    str(item.get("id") or f"{item['scope_id']}:{item['truth_id']}"): item
                    for item in items
                }

            old, new = keyed(before), keyed(after)
            return sorted(key for key in old.keys() | new.keys() if old.get(key) != new.get(key))

        before, after = ledger.to_dict(), candidate.to_dict()
        affected_scopes = set(changed_ids(before["scopes"], after["scopes"]))
        affected_truths = set(changed_ids(before["truths"], after["truths"]))
        affected_scopes.update(item["scope_id"] for item in impact)
        affected_truths.update(item["truth_id"] for item in impact)
        affected_scopes.update(event.scope_id for event in events if event.scope_id)
        affected_truths.update(event.truth_id for event in events if event.truth_id)
        encoded = json.dumps(
            {
                "ledger_id": ledger.id,
                "plan": plan.to_dict(),
                "candidate": candidate.to_dict(),
                "relevant_state": relevant_state,
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
        return TruthPlanPreview(
            plan=plan,
            candidate=candidate,
            fingerprint="sha256:" + hashlib.sha256(encoded).hexdigest().upper(),
            requires_owner_authorization=requires_owner,
            impact={
                "operation_changes": changes,
                "affected_scope_ids": sorted(affected_scopes),
                "affected_truth_ids": sorted(affected_truths),
                "active_assignment_changes": changed_ids(
                    before["assignments"], after["assignments"]
                ),
                "effective_context_additions": additions,
                "effective_context_removals": removals,
                "effective_context_changes": impact,
                "review_changes": review,
                "plain_language_impact": (
                    f"{len(plan.operations)} ordered changes in one canonical commit. "
                    + _proposal_impact_summary(review)
                ),
                "projection_scope_ids": sorted(
                    scope.id
                    for scope in candidate.scopes
                    if not scope.archived and scope.kind.value != "global"
                ),
                "projection_binding_ids": sorted(relevant_state),
                "backup_recommended": any(
                    operation.kind
                    in {
                        TruthOperationKind.ARCHIVE_SCOPE,
                        TruthOperationKind.ARCHIVE_TRUTH,
                        TruthOperationKind.REVERT,
                    }
                    for operation in plan.operations
                ),
                "warnings": ["canonical commit precedes one derived projection refresh"],
            },
        )

    def preview_plan(self, plan: TruthOperationPlan) -> TruthPlanPreview:
        ledger = self.store.load()
        return self._plan_preview(ledger, plan, self._relevant_state(ledger))

    def plan_authorization_context(
        self, plan: TruthOperationPlan, *, fingerprint: str
    ) -> TruthOwnerAuthorizationContext:
        preview = self.preview_plan(plan)
        if preview.fingerprint != fingerprint or not preview.requires_owner_authorization:
            raise TruthPreviewConflict("truth owner plan authorization preview is stale")
        return TruthOwnerAuthorizationContext(
            ledger_id=preview.candidate.id,
            revision=plan.expected_revision,
            action_id=plan.plan_id,
            fingerprint=preview.fingerprint,
        )

    def apply_plan(
        self, plan: TruthOperationPlan, *, fingerprint: str, owner_token: str | None = None
    ) -> TruthApplyResult:
        try:
            ledger = self.store.load()
            relevant_state = self._relevant_state(ledger)
            preview = self._plan_preview(ledger, plan, relevant_state)
            if preview.fingerprint != fingerprint:
                raise TruthPreviewConflict("truth plan fingerprint does not match")
            if preview.requires_owner_authorization:
                self.owner_authorization.consume(
                    owner_token,
                    TruthOwnerAuthorizationContext(
                        ledger_id=ledger.id,
                        revision=ledger.revision,
                        action_id=preview.plan.plan_id,
                        fingerprint=preview.fingerprint,
                    ),
                )
            if self._relevant_state(ledger) != relevant_state:
                raise TruthPreviewConflict("truth working copy changed after plan preview")
            committed = self.store.commit(preview.candidate, expected_revision=ledger.revision)
            status, errors = self._refresh_materializations(
                committed, expected_working_copies=relevant_state
            )
            return TruthApplyResult(committed, preview, errors, status)
        finally:
            # An unsuccessful attempt must not leave transferable authority behind.
            self.owner_authorization.discard(owner_token)

    def create_proposal(
        self,
        *,
        operation: TruthProposalOperation,
        truth_id: str | None,
        scope_id: str | None,
        projection_hash: str,
        before: dict[str, Any] | None,
        after: dict[str, Any] | None,
        origin: TruthProposalOrigin,
        base_revision: int | None = None,
        plan: TruthProposalPlan | None = None,
        external_context: TruthExternalProposalContext | None = None,
        supersede_proposal_id: str | None = None,
        reason: str = "",
    ) -> TruthProposal:
        ledger = self.store.load()
        moment = _next_timestamp(ledger)
        normalized_after = _safe_state(after)
        if plan is None:
            payload = copy.deepcopy(normalized_after or {})
            if "record" in payload and isinstance(payload["record"], dict):
                payload = copy.deepcopy(payload["record"])
            plan = TruthProposalPlan(
                steps=(
                    TruthProposalPlanStep(
                        operation=operation,
                        truth_id=truth_id,
                        scope_id=scope_id,
                        payload=payload,
                        before=None,
                        after=None,
                    ),
                )
            )
        proposal = TruthProposal(
            id=f"proposal.{uuid.uuid4().hex}",
            operation=operation,
            truth_id=truth_id,
            scope_id=scope_id,
            base_revision=base_revision or ledger.revision,
            projection_hash=projection_hash,
            before=_safe_state(before),
            after=normalized_after,
            origin=origin,
            created_at=moment,
            status=TruthProposalStatus.PENDING,
            plan=plan,
            external_context=external_context,
            reason=reason,
        )
        if (origin is TruthProposalOrigin.FILE) != (external_context is not None):
            raise SchemaError("file proposals require exact external working-copy context")
        document = ledger.to_dict()
        revision = ledger.revision + 1
        document["revision"] = revision
        document["updated_at"] = moment
        if supersede_proposal_id is not None:
            prior_index = next(
                (
                    index
                    for index, item in enumerate(ledger.proposals)
                    if item.id == supersede_proposal_id
                ),
                None,
            )
            if (
                prior_index is None
                or ledger.proposals[prior_index].status is not TruthProposalStatus.PENDING
            ):
                raise TruthPreviewConflict("truth proposal supersession target is unavailable")
            prior = ledger.proposals[prior_index]
            superseded = replace(prior, status=TruthProposalStatus.SUPERSEDED)
            document["proposals"][prior_index] = superseded.to_dict()
            document["events"].append(
                _proposal_event(
                    superseded,
                    kind=TruthEventKind.PROPOSAL_SUPERSEDED,
                    revision=revision,
                    occurred_at=moment,
                    before=prior.to_dict(),
                    after=superseded.to_dict(),
                ).to_dict()
            )
        document["proposals"].append(proposal.to_dict())
        event = _proposal_event(
            proposal,
            kind=TruthEventKind.PROPOSAL_CREATED,
            revision=revision,
            occurred_at=moment,
            before=None,
            after=proposal.to_dict(),
        )
        document["events"].append(event.to_dict())
        candidate = parse_truth_ledger(document)
        self.store.commit(candidate, expected_revision=ledger.revision)
        return proposal

    def _proposal(self, ledger: TruthLedger, proposal_id: str) -> tuple[int, TruthProposal]:
        found = next(
            (
                (index, item)
                for index, item in enumerate(ledger.proposals)
                if item.id == proposal_id
            ),
            None,
        )
        if found is None or found[1].status is not TruthProposalStatus.PENDING:
            raise SchemaError("truth proposal is unavailable")
        return found

    def _proposal_fingerprint(
        self,
        ledger: TruthLedger,
        proposal: TruthProposal,
        *,
        withdrawal_choice: str | None,
        plan: TruthProposalPlan,
    ) -> str:
        encoded = json.dumps(
            {
                "ledger_id": ledger.id,
                "revision": ledger.revision,
                "proposal_id": proposal.id,
                "proposal_status": proposal.status.value,
                "withdrawal_choice": withdrawal_choice,
                "plan": plan.to_dict(),
                "external_context": (
                    proposal.external_context.to_dict()
                    if proposal.external_context is not None
                    else None
                ),
                "working_copies": self._working_copy_state(ledger),
            },
            separators=(",", ":"),
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
        return "sha256:" + hashlib.sha256(encoded).hexdigest().upper()

    def proposal_authorization_context(
        self,
        proposal_id: str,
        *,
        expected_revision: int,
        fingerprint: str,
        withdrawal_choice: str | None = None,
    ) -> TruthOwnerAuthorizationContext:
        preview = self.proposal_preview(proposal_id, withdrawal_choice=withdrawal_choice)
        if (
            preview["expected_revision"] != expected_revision
            or preview["fingerprint"] != fingerprint
            or not preview["requires_owner_authorization"]
        ):
            raise TruthPreviewConflict("truth owner authorization preview is stale")
        return TruthOwnerAuthorizationContext(
            ledger_id=str(preview["ledger_id"]),
            revision=int(preview["expected_revision"]),
            action_id=proposal_id,
            fingerprint=str(preview["fingerprint"]),
        )

    def proposal_preview(
        self, proposal_id: str, *, withdrawal_choice: str | None = None
    ) -> dict[str, Any]:
        ledger = self.store.load()
        _, proposal = self._proposal(ledger, proposal_id)
        plan = self._withdrawal_plan(ledger, proposal, withdrawal_choice)
        self._assert_proposal_base(ledger, proposal, plan=plan)
        working_copies = self._working_copy_state(ledger)
        selected_binding_id = (
            proposal.external_context.binding_id if proposal.external_context is not None else None
        )
        if any(
            str(item.get("status"))
            in {"pending_external_change", "conflict", "repository_rebind_required"}
            and binding_id != selected_binding_id
            for binding_id, item in working_copies.items()
        ):
            raise TruthPreviewConflict(
                "another truth working copy must be reconciled before this proposal"
            )
        if withdrawal_choice == "reject":
            candidate = self._proposal_status_candidate(
                ledger, proposal, status=TruthProposalStatus.REJECTED
            )
            requires_owner = False
        else:
            candidate = self._atomic_proposal_candidate(
                ledger, proposal, owner_authorized=True, plan=plan
            )
            try:
                self._atomic_proposal_candidate(ledger, proposal, owner_authorized=False, plan=plan)
                requires_owner = False
            except TruthOwnerOnlyConflict:
                requires_owner = True
        fingerprint = self._proposal_fingerprint(
            ledger,
            proposal,
            withdrawal_choice=withdrawal_choice,
            plan=plan,
        )
        affected_scope_ids = tuple(sorted({step.scope_id for step in plan.steps if step.scope_id}))
        affected_truth_ids = tuple(sorted({step.truth_id for step in plan.steps if step.truth_id}))
        affected_assignment_ids = tuple(
            sorted(
                f"{step.truth_id}@{step.scope_id}"
                for step in plan.steps
                if step.truth_id and step.scope_id
            )
        )
        impact, additions, removals = _scope_exact_impact(ledger, candidate)
        impacted_scope_ids = {str(item["scope_id"]) for item in impact}
        affected_scope_ids = tuple(sorted(set(affected_scope_ids) | impacted_scope_ids))
        review_changes = _proposal_review_changes(impact)
        return {
            "ledger_id": ledger.id,
            "proposal_id": proposal.id,
            "selected_withdrawal_choice": withdrawal_choice,
            "expected_revision": ledger.revision,
            "candidate_revision": candidate.revision,
            "fingerprint": fingerprint,
            "requires_owner_authorization": requires_owner,
            "plan": plan.to_dict(),
            "affected_scope_ids": list(affected_scope_ids),
            "affected_truth_ids": list(affected_truth_ids),
            "affected_assignment_ids": list(affected_assignment_ids),
            "effective_context_additions": additions,
            "effective_context_removals": removals,
            "effective_context_changes": impact,
            "review_changes": review_changes,
            "plain_language_impact": _proposal_impact_summary(review_changes),
            "backup_recommended": any(
                step.operation
                in {TruthProposalOperation.ARCHIVE_SCOPE, TruthProposalOperation.ARCHIVE_TRUTH}
                for step in plan.steps
            ),
            "external_context": (
                proposal.external_context.to_dict()
                if proposal.external_context is not None
                else None
            ),
        }

    def _operation_for_step(
        self, proposal: TruthProposal, step: TruthProposalPlanStep, index: int, moment: str
    ) -> TruthOperation:
        return TruthOperation.create(
            TruthOperationKind(step.operation.value),
            truth_id=step.truth_id,
            scope_id=step.scope_id,
            payload=copy.deepcopy(step.payload),
            operation_id=f"{proposal.id.replace('.', '_')}_{index}",
            occurred_at=moment,
        )

    def _assert_proposal_base(
        self,
        ledger: TruthLedger,
        proposal: TruthProposal,
        *,
        plan: TruthProposalPlan | None = None,
    ) -> None:
        if proposal.base_revision > ledger.revision:
            raise TruthPreviewConflict("truth proposal base is invalid")
        meaningful = {
            TruthEventKind.SCOPE_CREATED,
            TruthEventKind.SCOPE_UPDATED,
            TruthEventKind.SCOPE_ARCHIVED,
            TruthEventKind.TRUTH_CREATED,
            TruthEventKind.TRUTH_UPDATED,
            TruthEventKind.TRUTH_ARCHIVED,
            TruthEventKind.ASSIGNED_TRUE,
            TruthEventKind.ASSIGNED_FALSE,
            TruthEventKind.ASSIGNMENT_UNSET,
            TruthEventKind.CHANGE_CONTROL_CHANGED,
            TruthEventKind.TRUTH_REAFFIRMED,
            TruthEventKind.TRUTH_REVERTED,
        }
        if any(
            event.revision > proposal.base_revision and event.kind in meaningful
            for event in ledger.events
        ):
            raise TruthPreviewConflict("truth proposal conflicts with newer canonical state")
        if proposal.origin is TruthProposalOrigin.FILE:
            context = proposal.external_context
            if self.binding_store is None or context is None:
                raise TruthPreviewConflict("truth proposal working-copy context is unavailable")
            binding = next(
                (
                    item
                    for item in self.binding_store.bindings(ledger_id=ledger.id)
                    if item.id == context.binding_id
                ),
                None,
            )
            if (
                binding is None
                or binding.project_scope_id != context.project_scope_id
                or not repository_identities_match(
                    context.repository,
                    binding.repository,
                    allow_unobserved_repository_id=False,
                )
            ):
                raise TruthPreviewConflict("truth proposal binding identity changed")
            repository = inspect_repository_context(binding.repository_path)
            if (
                not repository_identities_match(context.repository, repository.repository)
                or context.repository_stable_id is None
                or binding.repository_stable_id != context.repository_stable_id
                or repository.stable_id != context.repository_stable_id
            ):
                raise TruthPreviewConflict("truth proposal repository identity changed")
            target_scope_id, branch_ref, detached = binding_target_scope(ledger, binding)
            if (
                target_scope_id != context.target_scope_id
                or branch_ref != context.branch_ref
                or detached != context.detached_commit
            ):
                raise TruthPreviewConflict("truth proposal repository ref changed")
            target = binding.repository_path / TRUTH_PROJECTION_FILENAME
            if not target.exists() or target.is_symlink() or not target.is_file():
                raise TruthPreviewConflict("truth proposal working copy changed")
            observed = "sha256:" + hashlib.sha256(target.read_bytes()).hexdigest().upper()
            if observed != context.observed_file_sha256:
                raise TruthPreviewConflict("truth proposal working copy changed")
            state = self.binding_store.materialization_state(
                ledger_id=ledger.id, binding_id=binding.id
            )
            if (
                state is None
                or state.get("file_sha256") != context.base_file_sha256
                or state.get("projection_hash") != context.base_projection_hash
                or proposal.projection_hash != context.base_projection_hash
                or context.diff_fingerprint != truth_proposal_plan_fingerprint(proposal.plan)
            ):
                raise TruthPreviewConflict("truth proposal projection base is unavailable")
            base_projection = state.get("base_projection")
            resolved_for = (
                base_projection.get("resolved_for") if isinstance(base_projection, dict) else None
            )
            if (
                not isinstance(base_projection, dict)
                or base_projection.get("projection_hash") != context.base_projection_hash
                or not isinstance(resolved_for, dict)
                or resolved_for.get("project_scope_id") != context.project_scope_id
                or resolved_for.get("repository") != context.repository.to_dict()
            ):
                raise TruthPreviewConflict("truth proposal projection base is unavailable")

    def _proposal_status_candidate(
        self,
        ledger: TruthLedger,
        proposal: TruthProposal,
        *,
        status: TruthProposalStatus,
    ) -> TruthLedger:
        moment = _next_timestamp(ledger)
        index, current = self._proposal(ledger, proposal.id)
        decided = replace(current, status=status)
        document = ledger.to_dict()
        document["revision"] = ledger.revision + 1
        document["updated_at"] = moment
        document["proposals"][index] = decided.to_dict()
        document["events"].append(
            _proposal_event(
                decided,
                kind=(
                    TruthEventKind.PROPOSAL_SUPERSEDED
                    if status is TruthProposalStatus.SUPERSEDED
                    else TruthEventKind.PROPOSAL_REJECTED
                ),
                revision=ledger.revision + 1,
                occurred_at=moment,
                before=current.to_dict(),
                after=decided.to_dict(),
            ).to_dict()
        )
        return parse_truth_ledger(document)

    def _atomic_operations_candidate(
        self,
        ledger: TruthLedger,
        operations: tuple[TruthOperation, ...],
        *,
        owner_authorized: bool,
        expected_steps: tuple[TruthProposalPlanStep, ...] = (),
        plan_id: str | None = None,
    ) -> TruthLedger:
        """Build a single revision in memory for direct plans and proposal decisions."""
        moment = _next_timestamp(ledger)
        working = ledger
        original_event_count = len(ledger.events)
        for index, operation in enumerate(operations):
            operation = replace(operation, occurred_at=moment)
            document, _entity, before, after, _kind = _mutate_document(
                working, operation, owner_authorized=owner_authorized
            )
            if expected_steps:
                step = expected_steps[index]
                if step.before is not None and before != step.before:
                    raise TruthPreviewConflict("truth proposal before state no longer matches")
                if step.after is not None and after != step.after:
                    raise TruthPreviewConflict("truth proposal after state does not match its plan")
            working = parse_truth_ledger(document)

        revision = ledger.revision + 1
        document = working.to_dict()
        document["revision"] = revision
        document["updated_at"] = moment
        _normalize_new_revision(document, base_revision=ledger.revision, revision=revision)
        for index, event_document in enumerate(document["events"][original_event_count:]):
            event_document["revision"] = revision
            event_document["occurred_at"] = moment
            event_document["content_hash"] = ""
            if plan_id is not None:
                event_document["metadata"].update({"plan_id": plan_id, "plan_step": index + 1})
            parsed_event = TruthEvent(
                id=str(event_document["id"]),
                kind=TruthEventKind(str(event_document["kind"])),
                revision=revision,
                occurred_at=moment,
                truth_id=event_document["truth_id"],
                scope_id=event_document["scope_id"],
                proposal_id=event_document["proposal_id"],
                operation=TruthProposalOperation(str(event_document["operation"])),
                before=copy.deepcopy(event_document["before"]),
                after=copy.deepcopy(event_document["after"]),
                reason=str(event_document["reason"]),
                metadata=copy.deepcopy(event_document["metadata"]),
            )
            event_document["content_hash"] = compute_truth_event_hash(parsed_event)

        return parse_truth_ledger(document)

    def _atomic_proposal_candidate(
        self,
        ledger: TruthLedger,
        proposal: TruthProposal,
        *,
        owner_authorized: bool,
        plan: TruthProposalPlan | None = None,
    ) -> TruthLedger:
        selected_plan = plan or proposal.plan
        self._assert_proposal_base(ledger, proposal, plan=selected_plan)
        moment = _next_timestamp(ledger)
        candidate = self._atomic_operations_candidate(
            ledger,
            tuple(
                self._operation_for_step(proposal, step, index, moment)
                for index, step in enumerate(selected_plan.steps)
            ),
            owner_authorized=owner_authorized,
            expected_steps=selected_plan.steps,
        )
        document = candidate.to_dict()

        proposal_index, current = self._proposal(ledger, proposal.id)
        decided = replace(current, status=TruthProposalStatus.ACCEPTED, plan=selected_plan)
        document["proposals"][proposal_index] = decided.to_dict()
        event = _proposal_event(
            decided,
            kind=TruthEventKind.PROPOSAL_ACCEPTED,
            revision=candidate.revision,
            occurred_at=moment,
            before=current.to_dict(),
            after=decided.to_dict(),
        )
        document["events"].append(event.to_dict())
        return parse_truth_ledger(document)

    def _proposal_requires_owner(self, ledger: TruthLedger, proposal: TruthProposal) -> bool:
        try:
            self._atomic_proposal_candidate(ledger, proposal, owner_authorized=False)
        except TruthOwnerOnlyConflict:
            return True
        return False

    def _withdrawal_plan(
        self, ledger: TruthLedger, proposal: TruthProposal, choice: str | None
    ) -> TruthProposalPlan:
        choices = proposal.plan.withdrawal_choices
        if not choices:
            if choice is not None:
                raise SchemaError("truth proposal does not accept a withdrawal choice")
            return proposal.plan
        if choice not in choices:
            raise SchemaError("truth withdrawal proposal requires an explicit canonical choice")
        if choice == "reject":
            return TruthProposalPlan(())
        transformed: list[TruthProposalPlanStep] = []
        for step in proposal.plan.steps:
            if step.operation is not TruthProposalOperation.REAFFIRM:
                transformed.append(step)
                continue
            truth_id = step.truth_id
            scope_id = step.scope_id
            assignment = next(
                (
                    item.to_dict()
                    for item in ledger.assignments
                    if item.truth_id == truth_id and item.scope_id == scope_id
                ),
                None,
            )
            if choice == "false":
                transformed.append(
                    TruthProposalPlanStep(
                        operation=TruthProposalOperation.ASSIGN_FALSE,
                        truth_id=truth_id,
                        scope_id=scope_id,
                        payload={},
                        before=assignment,
                        after=None,
                    )
                )
            elif choice == "unset":
                transformed.append(
                    TruthProposalPlanStep(
                        operation=TruthProposalOperation.UNSET_ASSIGNMENT,
                        truth_id=truth_id,
                        scope_id=scope_id,
                        payload={},
                        before=assignment,
                        after=None,
                    )
                )
            else:
                definition = next(
                    (item.to_dict() for item in ledger.truths if item.id == truth_id), None
                )
                if definition is None:
                    raise TruthPreviewConflict("truth withdrawal target is unavailable")
                before = {
                    "truth": definition,
                    "assignments": [
                        item.to_dict() for item in ledger.assignments if item.truth_id == truth_id
                    ],
                }
                archived = copy.deepcopy(definition)
                archived["archived"] = True
                transformed.append(
                    TruthProposalPlanStep(
                        operation=TruthProposalOperation.ARCHIVE_TRUTH,
                        truth_id=truth_id,
                        scope_id=None,
                        payload={},
                        before=before,
                        after={"truth": archived, "assignments": []},
                    )
                )
        return TruthProposalPlan(tuple(transformed))

    def accept_proposal(
        self,
        proposal_id: str,
        *,
        expected_revision: int,
        fingerprint: str,
        owner_token: str | None = None,
        withdrawal_choice: str | None = None,
    ) -> TruthApplyResult:
        ledger = self.store.load()
        try:
            _, proposal = self._proposal(ledger, proposal_id)
            decision = self.proposal_preview(proposal_id, withdrawal_choice=withdrawal_choice)
        except (SchemaError, TruthPreviewConflict):
            self.owner_authorization.discard(owner_token)
            raise
        requires_owner = bool(decision["requires_owner_authorization"])
        context = TruthOwnerAuthorizationContext(
            ledger_id=ledger.id,
            revision=ledger.revision,
            action_id=proposal.id,
            fingerprint=str(decision["fingerprint"]),
        )
        if requires_owner:
            self.owner_authorization.consume(owner_token, context)
        elif owner_token is not None:
            self.owner_authorization.discard(owner_token)
        if ledger.revision != expected_revision:
            raise TruthPreviewConflict("truth proposal decision is stale")
        if decision["fingerprint"] != fingerprint:
            raise TruthPreviewConflict("truth proposal fingerprint does not match")
        precommit_working_copies = self._working_copy_state(ledger)
        current_decision = self.proposal_preview(proposal_id, withdrawal_choice=withdrawal_choice)
        if current_decision["fingerprint"] != fingerprint:
            raise TruthPreviewConflict("truth proposal working copy changed after preview")
        plan = self._withdrawal_plan(ledger, proposal, withdrawal_choice)
        if withdrawal_choice == "reject":
            candidate = self._proposal_status_candidate(
                ledger, proposal, status=TruthProposalStatus.REJECTED
            )
        else:
            candidate = self._atomic_proposal_candidate(
                ledger, proposal, owner_authorized=requires_owner, plan=plan
            )
        committed = self.store.commit(candidate, expected_revision=ledger.revision)
        replace_binding_ids = (
            {proposal.external_context.binding_id}
            if proposal.external_context is not None
            else set()
        )
        status, errors = self._refresh_materializations(
            committed,
            expected_working_copies=precommit_working_copies,
            replace_binding_ids=replace_binding_ids,
        )
        preview = self._proposal_result_preview(
            ledger,
            replace(proposal, plan=plan),
            committed,
            fingerprint=fingerprint,
            requires_owner=requires_owner,
        )
        return TruthApplyResult(
            ledger=committed,
            preview=preview,
            materialization_errors=errors,
            materialization_status=status,
        )

    def _proposal_result_preview(
        self,
        ledger: TruthLedger,
        proposal: TruthProposal,
        candidate: TruthLedger,
        *,
        fingerprint: str,
        requires_owner: bool,
    ) -> TruthMutationPreview:
        first = (
            proposal.plan.steps[0]
            if proposal.plan.steps
            else TruthProposalPlanStep(
                operation=TruthProposalOperation.REAFFIRM,
                truth_id=proposal.truth_id,
                scope_id=proposal.scope_id,
                payload={},
            )
        )
        operation = self._operation_for_step(proposal, first, 0, _next_timestamp(ledger))
        return TruthMutationPreview(
            ledger_id=ledger.id,
            expected_revision=ledger.revision,
            candidate_revision=candidate.revision,
            fingerprint=fingerprint,
            operation=operation,
            candidate=candidate,
            affected_scope_ids=tuple(
                sorted({step.scope_id for step in proposal.plan.steps if step.scope_id})
            ),
            affected_truth_ids=tuple(
                sorted({step.truth_id for step in proposal.plan.steps if step.truth_id})
            ),
            active_assignment_changes=("proposal_plan",),
            effective_context_additions=(),
            effective_context_removals=(),
            blocked_owner_only_changes=(),
            requires_owner_authorization=requires_owner,
            projection_scope_ids=(),
            backup_recommended=any(
                step.operation
                in {TruthProposalOperation.ARCHIVE_SCOPE, TruthProposalOperation.ARCHIVE_TRUTH}
                for step in proposal.plan.steps
            ),
            reversible=True,
            warnings=("canonical proposal plan committed atomically",),
        )

    def materialization_preview(
        self, binding_id: str, *, discard_working_change: bool = False
    ) -> dict[str, Any]:
        if self.binding_store is None:
            raise TruthPreviewConflict("truth bindings are not configured")
        ledger = self.store.load()
        binding = next(
            (
                item
                for item in self.binding_store.bindings(ledger_id=ledger.id)
                if item.id == binding_id
            ),
            None,
        )
        if binding is None:
            raise TruthPreviewConflict("truth binding is unavailable")
        inspection = inspect_truth_working_copy(ledger, self.binding_store, binding)
        _target_scope_id, _projection, expected_content = expected_truth_projection(ledger, binding)
        expected_hash = "sha256:" + hashlib.sha256(expected_content).hexdigest().upper()
        externally_edited = inspection.status in {"pending_external_change", "conflict"}
        can_apply = inspection.status in {"current", "missing", "stale_after_commit"} or (
            discard_working_change and externally_edited
        )
        payload = {
            "ledger_id": ledger.id,
            "expected_revision": ledger.revision,
            "binding_id": binding.id,
            "working_copy": inspection.to_dict(),
            "expected_generated_file_sha256": expected_hash,
            "discard_working_change": discard_working_change,
            "pending_proposal_id": inspection.pending_proposal_id,
            "files_replaced": [TRUTH_PROJECTION_FILENAME] if inspection.status != "current" else [],
        }
        fingerprint = (
            "sha256:"
            + hashlib.sha256(
                json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
            )
            .hexdigest()
            .upper()
        )
        return {
            **payload,
            "classification": inspection.status,
            "requires_owner_authorization": discard_working_change and externally_edited,
            "can_apply": can_apply,
            "fingerprint": fingerprint,
        }

    def materialization_authorization_context(
        self,
        binding_id: str,
        *,
        expected_revision: int,
        fingerprint: str,
    ) -> TruthOwnerAuthorizationContext:
        preview = self.materialization_preview(binding_id, discard_working_change=True)
        if (
            preview["expected_revision"] != expected_revision
            or preview["fingerprint"] != fingerprint
            or not preview["requires_owner_authorization"]
        ):
            raise TruthPreviewConflict("truth materialization preview is stale")
        return TruthOwnerAuthorizationContext(
            ledger_id=str(preview["ledger_id"]),
            revision=int(preview["expected_revision"]),
            action_id=f"materialize:{binding_id}",
            fingerprint=str(preview["fingerprint"]),
        )

    def apply_materialization(
        self,
        binding_id: str,
        *,
        expected_revision: int,
        fingerprint: str,
        discard_working_change: bool = False,
        owner_token: str | None = None,
    ) -> dict[str, Any]:
        preview = self.materialization_preview(
            binding_id, discard_working_change=discard_working_change
        )
        if (
            preview["expected_revision"] != expected_revision
            or preview["fingerprint"] != fingerprint
        ):
            self.owner_authorization.discard(owner_token)
            raise TruthPreviewConflict("truth materialization preview is stale")
        if not preview["can_apply"]:
            self.owner_authorization.discard(owner_token)
            raise TruthPreviewConflict("truth working change requires an explicit discard decision")
        if preview["requires_owner_authorization"]:
            self.owner_authorization.consume(
                owner_token,
                TruthOwnerAuthorizationContext(
                    ledger_id=str(preview["ledger_id"]),
                    revision=int(preview["expected_revision"]),
                    action_id=f"materialize:{binding_id}",
                    fingerprint=str(preview["fingerprint"]),
                ),
            )
        elif owner_token is not None:
            self.owner_authorization.discard(owner_token)

        if self.binding_store is None:
            raise TruthPreviewConflict("truth bindings are not configured")
        ledger = self.store.load()
        binding = next(
            item
            for item in self.binding_store.bindings(ledger_id=ledger.id)
            if item.id == binding_id
        )
        rejected_proposal_id: str | None = None
        pending_id = cast(str | None, preview["pending_proposal_id"])
        if discard_working_change and pending_id is not None:
            _, proposal = self._proposal(ledger, pending_id)
            self._assert_proposal_base(ledger, proposal)
            candidate = self._proposal_status_candidate(
                ledger, proposal, status=TruthProposalStatus.REJECTED
            )
            ledger = self.store.commit(candidate, expected_revision=ledger.revision)
            rejected_proposal_id = proposal.id
        try:
            result = materialize_truth_binding(
                ledger,
                self.binding_store,
                binding,
                expected_current_sha256=cast(dict[str, Any], preview["working_copy"]).get(
                    "actual_file_sha256"
                ),
                enforce_expected_current=True,
            )
        except (OSError, ValueError, SchemaError):
            self.binding_store.record_materialization_failure(
                ledger_id=ledger.id,
                binding_id=binding.id,
                ledger_revision=ledger.revision,
                error_code="projection_materialization_failed",
            )
            return {
                "binding_id": binding.id,
                "materialization": "stale_after_commit",
                "errors": ["projection_materialization_failed"],
                "rejected_proposal_id": rejected_proposal_id,
            }
        return {
            "binding_id": binding.id,
            "materialization": result.status,
            "materialization_result": result.to_dict(),
            "errors": [],
            "rejected_proposal_id": rejected_proposal_id,
        }

    def proposal_rejection_preview(self, proposal_id: str) -> dict[str, Any]:
        ledger = self.store.load()
        _, proposal = self._proposal(ledger, proposal_id)
        self._assert_proposal_base(ledger, proposal)
        plan = TruthProposalPlan(())
        fingerprint = self._proposal_fingerprint(
            ledger, proposal, withdrawal_choice="reject", plan=plan
        )
        candidate = self._proposal_status_candidate(
            ledger, proposal, status=TruthProposalStatus.REJECTED
        )
        working = self._working_copy_state(ledger)
        context = proposal.external_context
        selected = working.get(context.binding_id) if context is not None else None
        return {
            "ledger_id": ledger.id,
            "proposal_id": proposal.id,
            "expected_revision": ledger.revision,
            "candidate_revision": candidate.revision,
            "fingerprint": fingerprint,
            "external_context": context.to_dict() if context is not None else None,
            "working_copy": selected,
            "current_file_sha256": (
                selected.get("actual_file_sha256") if isinstance(selected, dict) else None
            ),
            "proposal_state_change": {"from": "pending", "to": "rejected"},
            "rematerialization": "materialized" if context is not None else "current",
        }

    def _refresh_materializations(
        self,
        ledger: TruthLedger,
        *,
        expected_working_copies: dict[str, Any] | None = None,
        replace_binding_ids: set[str] | None = None,
    ) -> tuple[str, tuple[str, ...]]:
        if self.binding_store is None:
            return "not_configured", ()
        results: list[MaterializationResult] = []
        errors: list[str] = []
        for binding in self.binding_store.bindings(ledger_id=ledger.id):
            expected = (expected_working_copies or {}).get(binding.id)
            if (
                isinstance(expected, dict)
                and expected.get("status") == "pending_external_change"
                and (replace_binding_ids is None or binding.id not in replace_binding_ids)
            ):
                errors.append("projection_working_change_preserved")
                try:
                    self.binding_store.record_materialization_failure(
                        ledger_id=ledger.id,
                        binding_id=binding.id,
                        ledger_revision=ledger.revision,
                        error_code="projection_working_change_preserved",
                    )
                except (OSError, ValueError, SchemaError):
                    pass
                continue
            try:
                results.append(
                    materialize_truth_binding(
                        ledger,
                        self.binding_store,
                        binding,
                        expected_current_sha256=(
                            str(expected["actual_file_sha256"])
                            if isinstance(expected, dict)
                            and expected.get("actual_file_sha256") is not None
                            else None
                        ),
                        enforce_expected_current=isinstance(expected, dict),
                    )
                )
            except (OSError, ValueError, SchemaError):
                errors.append("projection_materialization_failed")
                try:
                    self.binding_store.record_materialization_failure(
                        ledger_id=ledger.id,
                        binding_id=binding.id,
                        ledger_revision=ledger.revision,
                        error_code="projection_materialization_failed",
                    )
                except (OSError, ValueError, SchemaError):
                    pass
        if errors:
            return "stale_after_commit", tuple(sorted(set(errors)))
        if any(item.status == "materialized" for item in results):
            return "materialized", ()
        return "current", ()

    def reconcile_startup(self, *, repair_stale: bool = True) -> dict[str, str]:
        """Reconcile each configured binding independently before serving reads."""
        if self.binding_store is None:
            self.startup_status = {}
            return {}
        from .truth_sync import sync_truth_binding

        ledger = self.store.load()
        status: dict[str, str] = {}
        for binding in self.binding_store.bindings(ledger_id=ledger.id):
            try:
                inspection = inspect_truth_working_copy(ledger, self.binding_store, binding)
                if not repair_stale and inspection.status == "stale_after_commit":
                    status[binding.id] = "stale_after_commit"
                    continue
                status[binding.id] = sync_truth_binding(self, self.binding_store, binding).status
            except (OSError, ValueError, SchemaError):
                status[binding.id] = "conflict"
        self.startup_status = status
        return dict(status)

    def reject_proposal(
        self, proposal_id: str, *, expected_revision: int, fingerprint: str
    ) -> TruthApplyResult:
        ledger = self.store.load()
        decision = self.proposal_rejection_preview(proposal_id)
        if (
            ledger.revision != expected_revision
            or decision["expected_revision"] != expected_revision
            or decision["fingerprint"] != fingerprint
        ):
            raise TruthPreviewConflict("truth proposal decision is stale")
        _, proposal = self._proposal(ledger, proposal_id)
        plan = TruthProposalPlan(())
        precommit_working_copies = self._working_copy_state(ledger)
        if self.proposal_rejection_preview(proposal_id)["fingerprint"] != fingerprint:
            raise TruthPreviewConflict("truth proposal working copy changed after preview")
        candidate = self._proposal_status_candidate(
            ledger, proposal, status=TruthProposalStatus.REJECTED
        )
        committed = self.store.commit(candidate, expected_revision=ledger.revision)
        replace_binding_ids = (
            {proposal.external_context.binding_id}
            if proposal.external_context is not None
            else set()
        )
        status, errors = self._refresh_materializations(
            committed,
            expected_working_copies=precommit_working_copies,
            replace_binding_ids=replace_binding_ids,
        )
        preview = self._proposal_result_preview(
            ledger,
            replace(proposal, plan=plan),
            committed,
            fingerprint=fingerprint,
            requires_owner=False,
        )
        return TruthApplyResult(
            ledger=committed,
            preview=preview,
            materialization_errors=errors,
            materialization_status=status,
        )

    def _decide_proposal(
        self,
        proposal_id: str,
        *,
        status: TruthProposalStatus,
        expected_revision: int,
    ) -> TruthLedger:
        ledger = self.store.load()
        moment = _next_timestamp(ledger)
        if ledger.revision != expected_revision:
            raise TruthPreviewConflict("truth proposal decision is stale")
        index = next(
            (index for index, item in enumerate(ledger.proposals) if item.id == proposal_id),
            None,
        )
        if index is None or ledger.proposals[index].status is not TruthProposalStatus.PENDING:
            raise SchemaError("truth proposal is unavailable")
        proposal = ledger.proposals[index]
        decided = replace(proposal, status=status)
        document = ledger.to_dict()
        document["revision"] = ledger.revision + 1
        document["updated_at"] = moment
        document["proposals"][index] = decided.to_dict()
        event = _proposal_event(
            decided,
            kind=(
                TruthEventKind.PROPOSAL_SUPERSEDED
                if status is TruthProposalStatus.SUPERSEDED
                else TruthEventKind.PROPOSAL_ACCEPTED
                if status is TruthProposalStatus.ACCEPTED
                else TruthEventKind.PROPOSAL_REJECTED
            ),
            revision=ledger.revision + 1,
            occurred_at=moment,
            before=proposal.to_dict(),
            after=decided.to_dict(),
        )
        document["events"].append(event.to_dict())
        candidate = parse_truth_ledger(document)
        return self.store.commit(candidate, expected_revision=ledger.revision)
