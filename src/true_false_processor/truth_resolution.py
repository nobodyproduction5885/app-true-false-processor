from __future__ import annotations

from .schema import SchemaError
from .truth_models import (
    ResolvedTruth,
    TruthAssignment,
    TruthChangeControl,
    TruthLedger,
    TruthResolution,
    TruthScope,
)


def truth_scope_chain(ledger: TruthLedger, target_scope_id: str) -> tuple[TruthScope, ...]:
    scope_by_id = {scope.id: scope for scope in ledger.scopes}
    target = scope_by_id.get(target_scope_id)
    if target is None:
        raise SchemaError("truth resolution target scope is unknown")
    if target.archived:
        raise SchemaError("truth resolution target scope is archived")

    reversed_chain: list[TruthScope] = []
    visited: set[str] = set()
    current = target
    while True:
        if current.id in visited:
            raise SchemaError("truth resolution scope chain contains a cycle")
        visited.add(current.id)
        reversed_chain.append(current)
        if current.parent_id is None:
            break
        parent = scope_by_id.get(current.parent_id)
        if parent is None:
            raise SchemaError("truth resolution scope chain references an unknown parent")
        if parent.archived:
            raise SchemaError("truth resolution scope chain contains an archived scope")
        current = parent
    return tuple(reversed(reversed_chain))


def _assignment_map(ledger: TruthLedger) -> dict[tuple[str, str], TruthAssignment]:
    result: dict[tuple[str, str], TruthAssignment] = {}
    for assignment in ledger.assignments:
        key = assignment.truth_id, assignment.scope_id
        if key in result:
            raise SchemaError("truth resolution found duplicate active assignment")
        result[key] = assignment
    return result


def _apply_assignment(
    current: TruthAssignment | None,
    candidate: TruthAssignment,
) -> tuple[TruthAssignment, bool]:
    if current is None:
        return candidate, False
    if current.change_control is TruthChangeControl.OWNER_ONLY:
        if candidate.value != current.value:
            return current, True
        return current, False
    return candidate, False


def resolve_truths(ledger: TruthLedger, target_scope_id: str) -> TruthResolution:
    chain = truth_scope_chain(ledger, target_scope_id)
    assignment_by_key = _assignment_map(ledger)
    resolved: list[ResolvedTruth] = []

    for definition in ledger.truths:
        if definition.archived:
            continue
        active: TruthAssignment | None = None
        blocked_scope_ids: list[str] = []
        for scope in chain:
            candidate = assignment_by_key.get((definition.id, scope.id))
            if candidate is None:
                continue
            active, blocked = _apply_assignment(active, candidate)
            if blocked:
                blocked_scope_ids.append(scope.id)

        resolved.append(
            ResolvedTruth(
                truth_id=definition.id,
                value=(active.value if active is not None else None),
                statement=definition.statement,
                context=definition.context,
                domain_path=definition.domain_path,
                order=definition.order,
                origin_scope_id=(active.scope_id if active is not None else None),
                target_scope_chain=tuple(scope.id for scope in chain),
                change_control=(
                    active.change_control
                    if active is not None
                    else definition.default_change_control
                ),
                established_revision=(active.established_revision if active is not None else None),
                blocked_override_scope_ids=tuple(blocked_scope_ids),
            )
        )

    resolved.sort(key=lambda item: (item.domain_path, item.order, item.truth_id))
    return TruthResolution(
        ledger_id=ledger.id,
        ledger_revision=ledger.revision,
        target_scope_id=target_scope_id,
        scope_chain=tuple(scope.id for scope in chain),
        truths=tuple(resolved),
    )
