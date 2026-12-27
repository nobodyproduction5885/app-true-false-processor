from __future__ import annotations

import copy
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from true_false_processor.truth_authorization import (
    TruthOwnerAuthorizationError,
    TruthOwnerAuthorizationManager,
)
from true_false_processor.truth_bindings import (
    TruthBinding,
    TruthBindingStore,
    materialize_truth_binding,
)
from true_false_processor.truth_models import RepositoryIdentity
from true_false_processor.truth_operations import (
    TruthOperation,
    TruthOperationError,
    TruthPreviewConflict,
)
from true_false_processor.truth_plans import TruthOperationPlan, parse_truth_plan
from true_false_processor.truth_service import TruthService
from true_false_processor.truth_validation import compute_truth_event_hash


def _token(service: TruthService, plan: TruthOperationPlan) -> str:
    preview = service.preview_plan(plan)
    context = service.plan_authorization_context(plan, fingerprint=preview.fingerprint)
    challenge = service.owner_authorization.issue(context)
    return service.owner_authorization.confirm(challenge.challenge_id, challenge.confirmation_text)


def test_seven_sealed_assignments_commit_once_with_attributable_events_and_restart(
    sealed_plan_service: TruthService,
    sealed_plan: TruthOperationPlan,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = sealed_plan_service
    before = service.store.read_bytes()
    preview = service.preview_plan(sealed_plan)
    assert service.store.read_bytes() == before
    assert preview.expected_revision == 9 and preview.candidate.revision == 10
    assert preview.requires_owner_authorization
    review = preview.to_dict()
    assert len(review["operation_changes"]) == 7
    assert len(review["review_changes"]) == 8  # global assertion is inherited at project scope
    assert review["affected_scope_ids"] == ["global", "project.operating"]
    with pytest.raises(TruthOwnerAuthorizationError):
        service.apply_plan(sealed_plan, fingerprint=preview.fingerprint)
    assert service.store.read_bytes() == before
    token = _token(service, sealed_plan)
    phases = []
    commit = service.store.commit

    def commit_once(candidate: Any, **kwargs: Any) -> Any:
        assert service.store.read_bytes() == before
        assert len(candidate.assignments) == 7
        phases.append("commit")
        return commit(candidate, **kwargs)

    def refresh_after_commit(ledger: Any, **kwargs: Any) -> tuple[str, tuple[str, ...]]:
        assert len(service.store.load().assignments) == 7
        assert service.store.load() == ledger
        phases.append("materialize")
        return "not_configured", ()

    monkeypatch.setattr(service.store, "commit", commit_once)
    monkeypatch.setattr(service, "_refresh_materializations", refresh_after_commit)
    result = service.apply_plan(sealed_plan, fingerprint=preview.fingerprint, owner_token=token)
    assert phases == ["commit", "materialize"]
    assert result.ledger.revision == 10
    events = result.ledger.events[-7:]
    for index, event in enumerate(events):
        assert event.revision == 10 and event.kind.value == "assigned_true"
        assert event.metadata == {
            "operation_id": f"assign{index}",
            "plan_id": sealed_plan.plan_id,
            "plan_step": index + 1,
        }
        assert event.content_hash == compute_truth_event_hash(event)
        assert event.before is None
        assert event.after is not None and event.after["record"]["established_revision"] == 10
    assert {a.established_revision for a in result.ledger.assignments} == {10}
    restarted = TruthService(service.store)
    assert len(restarted.resolved("project.operating")["truths"]) == 7
    assert len([item for item in restarted.resolved("global")["truths"] if item["value"]]) == 1
    committed = service.store.read_bytes()
    with pytest.raises(TruthPreviewConflict):
        service.apply_plan(sealed_plan, fingerprint=preview.fingerprint, owner_token=token)
    assert service.store.read_bytes() == committed


def test_fingerprint_covers_order_plan_identity_payload_revision_and_working_copy(
    sealed_plan_service: TruthService,
    sealed_plan: TruthOperationPlan,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = sealed_plan_service
    preview = service.preview_plan(sealed_plan)
    assert (
        service.preview_plan(parse_truth_plan(sealed_plan.to_dict())).fingerprint
        == preview.fingerprint
    )
    variants = [
        replace(sealed_plan, operations=tuple(reversed(sealed_plan.operations))),
        replace(sealed_plan, plan_id="plan.other"),
        replace(
            sealed_plan,
            operations=(
                replace(sealed_plan.operations[0], scope_id="project.operating"),
                *sealed_plan.operations[1:],
            ),
        ),
    ]
    for plan in variants:
        assert service.preview_plan(plan).fingerprint != preview.fingerprint
    monkeypatch.setattr(service, "_relevant_state", lambda _: {"synthetic": {"hash": "changed"}})
    assert service.preview_plan(sealed_plan).fingerprint != preview.fingerprint
    before = service.store.read_bytes()
    with pytest.raises(TruthPreviewConflict):
        service.apply_plan(sealed_plan, fingerprint=preview.fingerprint)
    with pytest.raises(TruthPreviewConflict):
        service.preview_plan(replace(sealed_plan, expected_revision=8))
    assert service.store.read_bytes() == before


@pytest.mark.parametrize(
    "change",
    [
        "empty",
        "too_many",
        "duplicate_id",
        "duplicate_change",
        "owner",
        "timestamp",
        "bad_payload",
        "unknown_payload",
        "bool_revision",
        "target_type",
        "extra_target",
        "nonfinite",
        "oversize",
    ],
)
def test_plan_strict_bounded_parse(sealed_plan: TruthOperationPlan, change: str) -> None:
    raw = sealed_plan.to_dict()
    first = raw["operations"][0]
    if change == "empty":
        raw["operations"] = []
    elif change == "too_many":
        raw["operations"] *= 15
    elif change == "duplicate_id":
        raw["operations"][1]["operation_id"] = first["operation_id"]
    elif change == "duplicate_change":
        other = copy.deepcopy(first)
        other["operation_id"] = "other"
        other["payload"] = {}
        raw["operations"].append(other)
    elif change == "owner":
        raw["owner_authorized"] = True
    elif change == "timestamp":
        first["occurred_at"] = "2999-01-01T00:00:00Z"
    elif change == "bad_payload":
        first["payload"] = []
    elif change == "unknown_payload":
        first["payload"] = {"force_owner": True}
    elif change == "bool_revision":
        raw["expected_revision"] = True
    elif change == "target_type":
        first["scope_id"] = 7
    elif change == "extra_target":
        first["target_event_id"] = "event.other"
    elif change == "nonfinite":
        first["payload"] = {"order": float("nan")}
    elif change == "oversize":
        first["payload"] = {"statement": "x" * 262145}
    with pytest.raises(TruthOperationError):
        parse_truth_plan(raw)


@pytest.mark.parametrize("failure", ["fingerprint", "plan_id", "step_order", "late_invalid"])
def test_failed_attempt_is_atomic_and_consumes_token(
    sealed_plan_service: TruthService,
    sealed_plan: TruthOperationPlan,
    failure: str,
) -> None:
    service = sealed_plan_service
    before = service.store.read_bytes()
    preview = service.preview_plan(sealed_plan)
    token = _token(service, sealed_plan)
    plan, fingerprint = sealed_plan, preview.fingerprint
    if failure == "fingerprint":
        fingerprint = "sha256:" + "0" * 64
    elif failure == "plan_id":
        plan = replace(plan, plan_id="plan.other")
    elif failure == "step_order":
        plan = replace(plan, operations=tuple(reversed(plan.operations)))
    else:
        plan = replace(
            plan,
            operations=(
                *plan.operations,
                TruthOperation.create("assign_true", truth_id="missing.truth", scope_id="global"),
            ),
        )
    with pytest.raises((TruthPreviewConflict, TruthOperationError)):
        service.apply_plan(plan, fingerprint=fingerprint, owner_token=token)
    assert service.store.read_bytes() == before
    with pytest.raises(TruthOwnerAuthorizationError):
        service.apply_plan(sealed_plan, fingerprint=preview.fingerprint, owner_token=token)
    assert service.store.read_bytes() == before


def test_ordered_dependent_mixed_plan_and_no_speculative_event_commit(
    truth_service: TruthService,
) -> None:
    plan = TruthOperationPlan(
        "plan.mixed",
        1,
        (
            TruthOperation.create(
                "create_truth",
                truth_id="mixed.truth",
                payload={"statement": "Mixed truth.", "default_change_control": "owner_only"},
            ),
            TruthOperation.create("assign_true", truth_id="mixed.truth", scope_id="global"),
            TruthOperation.create(
                "update_truth", truth_id="mixed.truth", payload={"statement": "Final truth."}
            ),
        ),
    )
    preview = truth_service.preview_plan(plan)
    assert preview.requires_owner_authorization
    assert len(preview.to_dict()["operation_changes"]) == 3
    assert not truth_service.store.load().truths
    result = truth_service.apply_plan(
        plan, fingerprint=preview.fingerprint, owner_token=_token(truth_service, plan)
    )
    assert result.ledger.revision == 2 and len(result.ledger.events) == 4
    assert result.ledger.truths[0].statement == "Final truth."


def test_plan_owner_authority_expires_and_does_not_survive_restart(
    sealed_plan_service: TruthService,
    sealed_plan: TruthOperationPlan,
) -> None:
    service = sealed_plan_service
    now = [0.0]
    service.owner_authorization = TruthOwnerAuthorizationManager(clock=lambda: now[0])
    preview = service.preview_plan(sealed_plan)
    token = _token(service, sealed_plan)
    now[0] = 121.0
    with pytest.raises(TruthOwnerAuthorizationError):
        service.apply_plan(sealed_plan, fingerprint=preview.fingerprint, owner_token=token)
    token = _token(service, sealed_plan)
    with pytest.raises(TruthOwnerAuthorizationError):
        TruthService(service.store).apply_plan(
            sealed_plan, fingerprint=preview.fingerprint, owner_token=token
        )
    assert not service.store.load().assignments


def test_ordinary_plan_and_failed_canonical_commit_never_materialize(
    truth_service: TruthService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plan = TruthOperationPlan(
        "plan.ordinary",
        1,
        (
            TruthOperation.create(
                "create_truth", truth_id="ordinary.truth", payload={"statement": "Ordinary."}
            ),
            TruthOperation.create("assign_true", truth_id="ordinary.truth", scope_id="global"),
        ),
    )
    preview = truth_service.preview_plan(plan)
    assert not preview.requires_owner_authorization
    before = truth_service.store.read_bytes()
    commit = truth_service.store.commit

    def fail_commit(*args: Any, **kwargs: Any) -> Any:
        raise OSError("synthetic atomic replacement failure")

    def unexpected_materialize(*args: Any, **kwargs: Any) -> Any:
        pytest.fail("materialization ran before a successful canonical commit")

    with monkeypatch.context() as failed:
        failed.setattr(truth_service.store, "commit", fail_commit)
        failed.setattr(truth_service, "_refresh_materializations", unexpected_materialize)
        with pytest.raises(OSError):
            truth_service.apply_plan(plan, fingerprint=preview.fingerprint)
    assert truth_service.store.read_bytes() == before
    assert truth_service.store.commit == commit
    result = truth_service.apply_plan(plan, fingerprint=preview.fingerprint)
    assert result.ledger.revision == 2 and len(result.ledger.assignments) == 1


def test_working_copy_race_after_authorization_is_no_op_and_consumes_token(
    sealed_plan_service: TruthService,
    sealed_plan: TruthOperationPlan,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = sealed_plan_service
    preview = service.preview_plan(sealed_plan)
    token = _token(service, sealed_plan)
    before = service.store.read_bytes()
    reads = iter([{}, {"binding": {"changed": True}}])
    with monkeypatch.context() as race:
        race.setattr(service, "_relevant_state", lambda _: next(reads))
        with pytest.raises(TruthPreviewConflict):
            service.apply_plan(sealed_plan, fingerprint=preview.fingerprint, owner_token=token)
    assert service.store.read_bytes() == before
    with pytest.raises(TruthOwnerAuthorizationError):
        service.apply_plan(sealed_plan, fingerprint=preview.fingerprint, owner_token=token)


def test_projection_and_binding_are_unchanged_on_failure_and_refreshed_once_after_commit(
    sealed_plan_service: TruthService,
    sealed_plan: TruthOperationPlan,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = tmp_path / "synthetic-repository"
    repository.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(repository)], check=True, capture_output=True)
    bindings = TruthBindingStore(tmp_path / "bindings.json")
    service = TruthService(sealed_plan_service.store, bindings)
    binding = TruthBinding(
        "synthetic.binding",
        "project.operating",
        repository,
        RepositoryIdentity("local", "synthetic/operating"),
    )
    bindings.add(service.store.load(), binding)
    binding = bindings.bindings(ledger_id=service.store.load().id)[0]
    materialize_truth_binding(service.store.load(), bindings, binding)
    paths = [service.store.path, bindings.path, repository / ".truth"]
    before = [path.read_bytes() for path in paths]
    preview = service.preview_plan(sealed_plan)
    token = _token(service, sealed_plan)
    (repository / ".truth").write_bytes(before[2] + b"\n# owner edit\n")
    protected = [path.read_bytes() for path in paths]
    with pytest.raises(TruthPreviewConflict):
        service.apply_plan(sealed_plan, fingerprint=preview.fingerprint, owner_token=token)
    assert [path.read_bytes() for path in paths] == protected
    (repository / ".truth").write_bytes(before[2])
    preview = service.preview_plan(sealed_plan)
    materializations = []

    def failed_projection(*args: Any, **kwargs: Any) -> Any:
        assert len(service.store.load().assignments) == 7
        materializations.append(True)
        raise OSError("synthetic derived-write failure")

    monkeypatch.setattr(
        "true_false_processor.truth_service.materialize_truth_binding", failed_projection
    )
    result = service.apply_plan(
        sealed_plan, fingerprint=preview.fingerprint, owner_token=_token(service, sealed_plan)
    )
    assert materializations == [True]
    assert result.materialization_status == "stale_after_commit"
    assert len(service.store.load().assignments) == 7
    assert (repository / ".truth").read_bytes() == before[2]
