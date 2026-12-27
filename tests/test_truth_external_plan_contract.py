from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

from true_false_processor.truth_bindings import (
    TruthBinding,
    TruthBindingStore,
    materialize_truth_binding,
)
from true_false_processor.truth_models import RepositoryIdentity
from true_false_processor.truth_service import TruthService
from true_false_processor.truth_sync import sync_truth_binding


def _bound(
    service: TruthService, tmp_path: Path
) -> tuple[TruthService, TruthBindingStore, TruthBinding, Path]:
    repository = tmp_path / "repository"
    subprocess.run(["git", "init", "-b", "feat/snake", str(repository)], check=True)
    bindings = TruthBindingStore(tmp_path / "truth-bindings.local.json")
    binding = TruthBinding(
        "arcade",
        "project.arcade",
        repository,
        RepositoryIdentity("local", "synthetic/repository"),
    )
    bindings.add(service.store.load(), binding)
    bound_service = TruthService(service.store, bindings)
    materialize_truth_binding(service.store.load(), bindings, binding)
    return bound_service, bindings, binding, repository / ".truth"


def test_external_new_truth_is_one_create_and_assign_plan(
    populated_truth_service: TruthService, tmp_path: Path
) -> None:
    service, bindings, binding, path = _bound(populated_truth_service, tmp_path)
    projection = yaml.safe_load(path.read_text(encoding="utf-8"))
    projection["scopes"]["project"].setdefault("feature", []).append(
        {
            "id": "feature.external",
            "value": True,
            "statement": "External plan support is active.",
            "change_control": "editable",
            "order": 23,
            "origin_scope_id": "project.arcade",
            "established_revision": projection["ledger_revision"],
        }
    )
    path.write_text(yaml.safe_dump(projection, sort_keys=False), encoding="utf-8")
    result = sync_truth_binding(service, bindings, binding)
    assert result.status == "proposals_created"
    proposal = next(
        item for item in service.store.load().proposals if item.id == result.proposal_ids[0]
    )
    assert [step.operation.value for step in proposal.plan.steps] == [
        "create_truth",
        "assign_true",
    ]
    decision = service.proposal_preview(proposal.id)
    accepted = service.accept_proposal(
        proposal.id,
        expected_revision=int(decision["expected_revision"]),
        fingerprint=str(decision["fingerprint"]),
    )
    definition = next(item for item in accepted.ledger.truths if item.id == "feature.external")
    assert definition.order == 23
    assert any(
        item.truth_id == definition.id and item.value for item in accepted.ledger.assignments
    )


def test_external_combined_domain_order_and_scope_move_is_exact_plan(
    populated_truth_service: TruthService, tmp_path: Path
) -> None:
    service, bindings, binding, path = _bound(populated_truth_service, tmp_path)
    projection = yaml.safe_load(path.read_text(encoding="utf-8"))
    block = projection["scopes"]["project"]["product.identity"].pop()
    del projection["scopes"]["project"]["product.identity"]
    block["statement"] = "This repository is a broad multi-game arcade."
    block["order"] = 77
    block["origin_scope_id"] = "branch.snake"
    projection["scopes"].setdefault("branch", {}).setdefault("product.boundary", []).append(block)
    path.write_text(yaml.safe_dump(projection, sort_keys=False), encoding="utf-8")
    result = sync_truth_binding(service, bindings, binding)
    proposal = next(
        item for item in service.store.load().proposals if item.id == result.proposal_ids[0]
    )
    assert [step.operation.value for step in proposal.plan.steps] == [
        "update_truth",
        "unset_assignment",
        "assign_true",
    ]
    assert proposal.plan.steps[0].payload["domain_path"] == ["product", "boundary"]
    assert proposal.plan.steps[0].payload["order"] == 77


def test_external_withdrawal_exposes_all_explicit_choices(
    populated_truth_service: TruthService, tmp_path: Path
) -> None:
    service, bindings, binding, path = _bound(populated_truth_service, tmp_path)
    projection = yaml.safe_load(path.read_text(encoding="utf-8"))
    projection["scopes"]["project"]["product.identity"].clear()
    del projection["scopes"]["project"]["product.identity"]
    path.write_text(yaml.safe_dump(projection, sort_keys=False), encoding="utf-8")
    result = sync_truth_binding(service, bindings, binding)
    proposal = next(
        item for item in service.store.load().proposals if item.id == result.proposal_ids[0]
    )
    assert proposal.plan.withdrawal_choices == ("false", "unset", "archive", "reject")


@pytest.mark.parametrize("choice", ("false", "unset", "archive", "reject"))
def test_each_withdrawal_choice_is_an_explicit_atomic_decision(
    populated_truth_service: TruthService, tmp_path: Path, choice: str
) -> None:
    service, bindings, binding, path = _bound(populated_truth_service, tmp_path)
    projection = yaml.safe_load(path.read_text(encoding="utf-8"))
    del projection["scopes"]["project"]["product.identity"]
    path.write_text(yaml.safe_dump(projection, sort_keys=False), encoding="utf-8")
    proposal_id = sync_truth_binding(service, bindings, binding).proposal_ids[0]
    decision = service.proposal_preview(proposal_id, withdrawal_choice=choice)
    token = None
    if decision["requires_owner_authorization"] and choice != "reject":
        context = service.proposal_authorization_context(
            proposal_id,
            expected_revision=int(decision["expected_revision"]),
            fingerprint=str(decision["fingerprint"]),
            withdrawal_choice=choice,
        )
        challenge = service.owner_authorization.issue(context)
        token = service.owner_authorization.confirm(
            challenge.challenge_id, challenge.confirmation_text
        )
    service.accept_proposal(
        proposal_id,
        expected_revision=int(decision["expected_revision"]),
        fingerprint=str(decision["fingerprint"]),
        owner_token=token,
        withdrawal_choice=choice,
    )
    ledger = service.store.load()
    proposal = next(item for item in ledger.proposals if item.id == proposal_id)
    if choice == "reject":
        assert proposal.status.value == "rejected"
    elif choice == "archive":
        assert next(item for item in ledger.truths if item.id == proposal.truth_id).archived
    elif choice == "unset":
        assert not any(item.truth_id == proposal.truth_id for item in ledger.assignments)
    else:
        assert (
            next(item for item in ledger.assignments if item.truth_id == proposal.truth_id).value
            is False
        )
