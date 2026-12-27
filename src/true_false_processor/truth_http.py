from __future__ import annotations

from typing import Any

from .truth_bindings import (
    TruthBindingStore,
    apply_git_exclusion,
    apply_repository_rebinding,
    inspect_truth_working_copy,
    materialize_truth_binding,
    preview_git_exclusion,
    preview_repository_rebinding,
)
from .truth_operations import parse_truth_operation
from .truth_plans import parse_truth_plan
from .truth_service import TruthService
from .truth_sync import reconcile_truth_bindings


class TruthHttpRequestError(ValueError):
    """A safe fixed local API request error."""


def _integer(payload: dict[str, Any], key: str) -> int:
    value = payload.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise TruthHttpRequestError("truth request revision is invalid")
    return value


def _string(payload: dict[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value:
        raise TruthHttpRequestError("truth request identifier is invalid")
    return value


class TruthApi:
    def __init__(self, service: TruthService) -> None:
        self.service = service

    def state(self) -> dict[str, Any]:
        return self.service.state()

    def resolved(self, scope_id: str) -> dict[str, Any]:
        return self.service.resolved(scope_id)

    def history(self, truth_id: str | None = None) -> dict[str, Any]:
        return self.service.history(truth_id=truth_id)

    def proposals(self) -> dict[str, Any]:
        return self.service.proposals()

    def materialization(self) -> dict[str, Any]:
        ledger = self.service.store.load()
        binding_store = self.service.binding_store
        if binding_store is None:
            return {"configured": False, "materialization": "not_configured", "bindings": []}

        def public_state(binding_id: str) -> dict[str, Any] | None:
            binding = next(
                item
                for item in binding_store.bindings(ledger_id=ledger.id)
                if item.id == binding_id
            )
            inspection = inspect_truth_working_copy(ledger, binding_store, binding)
            state = binding_store.materialization_state(ledger_id=ledger.id, binding_id=binding_id)
            if state is None:
                return {
                    "ledger_revision": None,
                    "projection_hash": None,
                    "file_sha256": None,
                    "relative_path": ".truth",
                    "reconciliation_status": inspection.reconciliation_status,
                    "status": inspection.status,
                    "error_code": inspection.error_code,
                }
            return {
                "ledger_revision": state.get("ledger_revision"),
                "projection_hash": state.get("projection_hash"),
                "file_sha256": state.get("file_sha256"),
                "relative_path": ".truth",
                "actual_file_sha256": inspection.actual_file_sha256,
                "repository_stable_id": inspection.repository_stable_id,
                "reconciliation_status": inspection.reconciliation_status,
                "status": inspection.status,
                "error_code": inspection.error_code,
            }

        bindings = [
            {
                **binding.portable_dict(),
                "state": public_state(binding.id),
            }
            for binding in binding_store.bindings(ledger_id=ledger.id)
        ]
        outcomes = [
            str(item["state"]["status"]) for item in bindings if isinstance(item.get("state"), dict)
        ]
        priority = (
            "failed",
            "repository_rebind_required",
            "stale_after_commit",
            "conflict",
            "pending_external_change",
            "missing",
            "materialized",
            "current",
        )
        aggregate = next((item for item in priority if item in outcomes), "current")
        return {
            "configured": True,
            "materialization": aggregate,
            "bindings": bindings,
        }

    def preview(self, payload: dict[str, Any]) -> dict[str, Any]:
        if set(payload) != {"operation"} or not isinstance(payload["operation"], dict):
            raise TruthHttpRequestError("truth preview request is invalid")
        return self.service.preview(parse_truth_operation(payload["operation"])).to_dict()

    def preview_plan(self, payload: dict[str, Any]) -> dict[str, Any]:
        if set(payload) != {"plan"} or not isinstance(payload["plan"], dict):
            raise TruthHttpRequestError("truth plan preview request is invalid")
        return self.service.preview_plan(parse_truth_plan(payload["plan"])).to_dict()

    def apply_plan(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            if (
                set(payload) - {"plan", "fingerprint", "owner_token"}
                or not {"plan", "fingerprint"}.issubset(payload)
                or not isinstance(payload["plan"], dict)
            ):
                raise TruthHttpRequestError("truth plan apply request is invalid")
            return self.service.apply_plan(
                parse_truth_plan(payload["plan"]),
                fingerprint=_string(payload, "fingerprint"),
                owner_token=_string(payload, "owner_token") if "owner_token" in payload else None,
            ).to_dict()
        finally:
            token = payload.get("owner_token")
            if isinstance(token, str):
                self.service.owner_authorization.discard(token)

    def apply(self, payload: dict[str, Any]) -> dict[str, Any]:
        if set(payload) - {"operation", "expected_revision", "fingerprint", "owner_token"}:
            raise TruthHttpRequestError("truth apply request is invalid")
        if not {"operation", "expected_revision", "fingerprint"}.issubset(payload):
            raise TruthHttpRequestError("truth apply request is invalid")
        operation = payload.get("operation")
        if not isinstance(operation, dict):
            raise TruthHttpRequestError("truth apply request is invalid")
        result = self.service.apply(
            parse_truth_operation(operation),
            expected_revision=_integer(payload, "expected_revision"),
            fingerprint=_string(payload, "fingerprint"),
            owner_token=(_string(payload, "owner_token") if "owner_token" in payload else None),
        )
        return result.to_dict()

    def sync(self) -> dict[str, Any]:
        binding_store = self.service.binding_store
        if binding_store is None:
            raise TruthHttpRequestError("truth bindings are not configured")
        results = reconcile_truth_bindings(self.service, binding_store)
        self.service.startup_status.update({item.binding_id: item.status for item in results})
        statuses = {item.status for item in results}
        outcome = (
            "stale_after_commit"
            if "stale_after_commit" in statuses
            else "pending_external_change"
            if statuses & {"proposals_created", "already_pending"}
            else "materialized"
            if "rematerialized" in statuses
            else "current"
        )
        return {"materialization": outcome, "sync": [item.to_dict() for item in results]}

    def preview_materialization(self, payload: dict[str, Any]) -> dict[str, Any]:
        allowed = {"binding_id", "discard_working_change"}
        if set(payload) - allowed or "binding_id" not in payload:
            raise TruthHttpRequestError("truth materialization preview request is invalid")
        discard = payload.get("discard_working_change", False)
        if not isinstance(discard, bool):
            raise TruthHttpRequestError("truth materialization preview request is invalid")
        return self.service.materialization_preview(
            _string(payload, "binding_id"), discard_working_change=discard
        )

    def materialize(self, payload: dict[str, Any]) -> dict[str, Any]:
        allowed = {
            "binding_id",
            "expected_revision",
            "fingerprint",
            "discard_working_change",
            "owner_token",
        }
        if set(payload) - allowed or not {
            "binding_id",
            "expected_revision",
            "fingerprint",
        }.issubset(payload):
            raise TruthHttpRequestError("truth materialization decision is invalid")
        discard = payload.get("discard_working_change", False)
        if not isinstance(discard, bool):
            raise TruthHttpRequestError("truth materialization decision is invalid")
        return self.service.apply_materialization(
            _string(payload, "binding_id"),
            expected_revision=_integer(payload, "expected_revision"),
            fingerprint=_string(payload, "fingerprint"),
            discard_working_change=discard,
            owner_token=(_string(payload, "owner_token") if "owner_token" in payload else None),
        )

    def preview_rebinding(self, payload: dict[str, Any]) -> dict[str, Any]:
        if set(payload) != {"binding_id"} or self.service.binding_store is None:
            raise TruthHttpRequestError("truth repository rebinding request is invalid")
        ledger = self.service.store.load()
        preview = preview_repository_rebinding(
            self.service.binding_store,
            ledger_id=ledger.id,
            binding_id=_string(payload, "binding_id"),
        )
        return {
            "binding_id": preview.binding_id,
            "expected_binding_revision": preview.expected_binding_revision,
            "repository": (
                preview.repository.to_dict() if preview.repository is not None else None
            ),
            "repository_stable_id": preview.repository_stable_id,
            "fingerprint": preview.fingerprint,
        }

    def apply_rebinding(self, payload: dict[str, Any]) -> dict[str, Any]:
        if (
            set(payload)
            != {
                "binding_id",
                "expected_binding_revision",
                "fingerprint",
            }
            or self.service.binding_store is None
        ):
            raise TruthHttpRequestError("truth repository rebinding request is invalid")
        ledger = self.service.store.load()
        preview = preview_repository_rebinding(
            self.service.binding_store,
            ledger_id=ledger.id,
            binding_id=_string(payload, "binding_id"),
        )
        if preview.expected_binding_revision != _integer(payload, "expected_binding_revision"):
            raise TruthHttpRequestError("truth repository rebinding preview is stale")
        apply_repository_rebinding(
            self.service.binding_store,
            ledger_id=ledger.id,
            preview=preview,
            fingerprint=_string(payload, "fingerprint"),
        )
        rebound = next(
            item
            for item in self.service.binding_store.bindings(ledger_id=ledger.id)
            if item.id == preview.binding_id
        )
        materialized = materialize_truth_binding(
            self.service.store.load(), self.service.binding_store, rebound
        )
        return {
            "binding_id": preview.binding_id,
            "status": "rebound",
            "materialization": materialized.status,
        }

    def preview_exclusion(self, payload: dict[str, Any]) -> dict[str, Any]:
        binding = self._binding(payload)
        preview = preview_git_exclusion(binding.repository_path)
        return {
            "binding_id": binding.id,
            "fingerprint": preview.fingerprint,
            "change_required": preview.change_required,
        }

    def apply_exclusion(self, payload: dict[str, Any]) -> dict[str, Any]:
        allowed = {"binding_id", "fingerprint"}
        if set(payload) != allowed:
            raise TruthHttpRequestError("truth Git exclusion request is invalid")
        binding = self._binding(payload)
        preview = preview_git_exclusion(binding.repository_path)
        changed = apply_git_exclusion(preview, fingerprint=_string(payload, "fingerprint"))
        return {
            "binding_id": binding.id,
            "status": "materialized" if changed else "current",
        }

    def _binding(self, payload: dict[str, Any]) -> Any:
        if set(payload) - {"binding_id", "fingerprint"} or self.service.binding_store is None:
            raise TruthHttpRequestError("truth binding request is invalid")
        ledger = self.service.store.load()
        binding_id = _string(payload, "binding_id")
        binding = next(
            (
                item
                for item in self.service.binding_store.bindings(ledger_id=ledger.id)
                if item.id == binding_id
            ),
            None,
        )
        if binding is None:
            raise TruthHttpRequestError("truth binding is unavailable")
        return binding

    def accept_proposal(self, payload: dict[str, Any]) -> dict[str, Any]:
        allowed = {
            "proposal_id",
            "expected_revision",
            "fingerprint",
            "owner_token",
            "withdrawal_choice",
        }
        if set(payload) - allowed or not {
            "proposal_id",
            "expected_revision",
            "fingerprint",
        }.issubset(payload):
            raise TruthHttpRequestError("truth proposal decision is invalid")
        result = self.service.accept_proposal(
            _string(payload, "proposal_id"),
            expected_revision=_integer(payload, "expected_revision"),
            fingerprint=_string(payload, "fingerprint"),
            owner_token=(_string(payload, "owner_token") if "owner_token" in payload else None),
            withdrawal_choice=(
                _string(payload, "withdrawal_choice") if "withdrawal_choice" in payload else None
            ),
        )
        return result.to_dict()

    def preview_proposal(self, payload: dict[str, Any]) -> dict[str, Any]:
        allowed = {"proposal_id", "withdrawal_choice"}
        if set(payload) - allowed or "proposal_id" not in payload:
            raise TruthHttpRequestError("truth proposal preview request is invalid")
        return self.service.proposal_preview(
            _string(payload, "proposal_id"),
            withdrawal_choice=(
                _string(payload, "withdrawal_choice") if "withdrawal_choice" in payload else None
            ),
        )

    def owner_challenge(self, payload: dict[str, Any]) -> dict[str, Any]:
        kind = payload.get("kind")
        if kind == "operation" and set(payload) == {
            "kind",
            "operation",
            "expected_revision",
            "fingerprint",
        }:
            operation = payload.get("operation")
            if not isinstance(operation, dict):
                raise TruthHttpRequestError("truth owner challenge request is invalid")
            context = self.service.owner_authorization_context(
                parse_truth_operation(operation),
                expected_revision=_integer(payload, "expected_revision"),
                fingerprint=_string(payload, "fingerprint"),
            )
        elif kind == "plan" and set(payload) == {"kind", "plan", "fingerprint"}:
            if not isinstance(payload["plan"], dict):
                raise TruthHttpRequestError("truth owner challenge request is invalid")
            context = self.service.plan_authorization_context(
                parse_truth_plan(payload["plan"]), fingerprint=_string(payload, "fingerprint")
            )
        elif (
            kind == "proposal"
            and not (
                set(payload)
                - {
                    "kind",
                    "proposal_id",
                    "expected_revision",
                    "fingerprint",
                    "withdrawal_choice",
                }
            )
            and {"kind", "proposal_id", "expected_revision", "fingerprint"}.issubset(payload)
        ):
            context = self.service.proposal_authorization_context(
                _string(payload, "proposal_id"),
                expected_revision=_integer(payload, "expected_revision"),
                fingerprint=_string(payload, "fingerprint"),
                withdrawal_choice=(
                    _string(payload, "withdrawal_choice")
                    if "withdrawal_choice" in payload
                    else None
                ),
            )
        elif kind == "materialization" and set(payload) == {
            "kind",
            "binding_id",
            "expected_revision",
            "fingerprint",
        }:
            context = self.service.materialization_authorization_context(
                _string(payload, "binding_id"),
                expected_revision=_integer(payload, "expected_revision"),
                fingerprint=_string(payload, "fingerprint"),
            )
        else:
            raise TruthHttpRequestError("truth owner challenge request is invalid")
        return self.service.owner_authorization.issue(context).to_dict()

    def owner_confirm(self, payload: dict[str, Any]) -> dict[str, Any]:
        if set(payload) != {"challenge_id", "confirmation_text"}:
            raise TruthHttpRequestError("truth owner confirmation request is invalid")
        token = self.service.owner_authorization.confirm(
            _string(payload, "challenge_id"),
            _string(payload, "confirmation_text"),
        )
        return {"owner_token": token}

    def reject_proposal(self, payload: dict[str, Any]) -> dict[str, Any]:
        if set(payload) != {"proposal_id", "expected_revision", "fingerprint"}:
            raise TruthHttpRequestError("truth proposal decision is invalid")
        result = self.service.reject_proposal(
            _string(payload, "proposal_id"),
            expected_revision=_integer(payload, "expected_revision"),
            fingerprint=_string(payload, "fingerprint"),
        )
        return {"proposal_id": payload["proposal_id"], **result.to_dict()}

    def preview_proposal_rejection(self, payload: dict[str, Any]) -> dict[str, Any]:
        if set(payload) != {"proposal_id"}:
            raise TruthHttpRequestError("truth proposal rejection preview request is invalid")
        return self.service.proposal_rejection_preview(_string(payload, "proposal_id"))


def truth_api_from_paths(
    ledger_directory: str,
    bindings_path: str | None = None,
) -> TruthApi:
    from .truth_store import TruthLedgerStore

    binding_store = TruthBindingStore(bindings_path) if bindings_path else None
    return TruthApi(TruthService(TruthLedgerStore(ledger_directory), binding_store))
