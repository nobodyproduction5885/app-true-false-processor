from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
import yaml

from true_false_processor.truth_bindings import (
    TruthBinding,
    TruthBindingStore,
    materialize_truth_binding,
)
from true_false_processor.truth_models import RepositoryIdentity
from true_false_processor.truth_operations import TruthOperation, TruthOperationKind
from true_false_processor.truth_service import TruthService
from true_false_processor.truth_sync import sync_truth_binding


def _unresolved(
    service: TruthService,
    apply_truth: Callable[[TruthService, TruthOperation], None],
    tmp_path: Path,
    *,
    control: str = "editable",
) -> tuple[TruthService, TruthBindingStore, TruthBinding, Path]:
    apply_truth(
        service,
        TruthOperation.create(
            TruthOperationKind.CREATE_TRUTH,
            truth_id="feature.unresolved",
            payload={
                "statement": "Unresolved truth is defined canonically.",
                "context": ["Canonical context remains exact."],
                "domain_path": ["feature", "unresolved"],
                "order": 12,
                "default_change_control": control,
            },
        ),
    )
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
    bound = TruthService(service.store, bindings)
    materialize_truth_binding(service.store.load(), bindings, binding)
    return bound, bindings, binding, repository / ".truth"


def _add_block(path: Path, **changes: object) -> None:
    projection = yaml.safe_load(path.read_text(encoding="utf-8"))
    block = {
        "id": "feature.unresolved",
        "value": True,
        "statement": "Unresolved truth is defined canonically.",
        "context": ["Canonical context remains exact."],
        "change_control": "editable",
        "order": 12,
        "origin_scope_id": "project.arcade",
        "established_revision": projection["ledger_revision"],
    }
    domain = str(changes.pop("domain", "feature.unresolved"))
    block.update(changes)
    projection["scopes"].setdefault("project", {}).setdefault(domain, []).append(block)
    path.write_text(yaml.safe_dump(projection, sort_keys=False), encoding="utf-8")


@pytest.mark.parametrize(
    ("changes", "expects_update"),
    (
        ({}, False),
        ({"statement": "Externally edited unresolved statement."}, True),
        ({"context": ["Externally edited context."]}, True),
        ({"domain": "feature.changed"}, True),
        ({"order": 44}, True),
        ({"change_control": "scope_override"}, True),
        (
            {
                "statement": "Combined unresolved edit is exact.",
                "context": ["Combined context."],
                "domain": "feature.combined",
                "order": 88,
                "change_control": "scope_override",
            },
            True,
        ),
    ),
)
def test_existing_unresolved_definition_is_preserved_or_updated_exactly(
    populated_truth_service: TruthService,
    apply_truth: Callable[[TruthService, TruthOperation], None],
    tmp_path: Path,
    changes: dict[str, object],
    expects_update: bool,
) -> None:
    service, bindings, binding, path = _unresolved(populated_truth_service, apply_truth, tmp_path)
    _add_block(path, **changes)
    proposal_id = sync_truth_binding(service, bindings, binding).proposal_ids[0]
    proposal = next(item for item in service.store.load().proposals if item.id == proposal_id)
    operations = [step.operation.value for step in proposal.plan.steps]
    assert operations == (["update_truth", "assign_true"] if expects_update else ["assign_true"])
    preview = service.proposal_preview(proposal_id)
    result = service.accept_proposal(
        proposal_id,
        expected_revision=int(preview["expected_revision"]),
        fingerprint=str(preview["fingerprint"]),
    )
    definition = next(item for item in result.ledger.truths if item.id == "feature.unresolved")
    assert any(
        item.truth_id == definition.id and item.scope_id == "project.arcade" and item.value
        for item in result.ledger.assignments
    )
    if "statement" in changes:
        assert definition.statement == changes["statement"]
    if "context" in changes:
        assert definition.context == tuple(changes["context"])
    if "domain" in changes:
        assert definition.domain_path == tuple(str(changes["domain"]).split("."))
    if "order" in changes:
        assert definition.order == changes["order"]
    if "change_control" in changes:
        assert definition.default_change_control.value == changes["change_control"]


def test_owner_only_existing_unresolved_definition_requires_selected_authority(
    populated_truth_service: TruthService,
    apply_truth: Callable[[TruthService, TruthOperation], None],
    tmp_path: Path,
) -> None:
    service, bindings, binding, path = _unresolved(
        populated_truth_service, apply_truth, tmp_path, control="owner_only"
    )
    _add_block(
        path,
        statement="Owner-controlled unresolved truth changed deliberately.",
        change_control="owner_only",
    )
    proposal_id = sync_truth_binding(service, bindings, binding).proposal_ids[0]
    preview = service.proposal_preview(proposal_id)
    assert preview["requires_owner_authorization"] is True
    context = service.proposal_authorization_context(
        proposal_id,
        expected_revision=int(preview["expected_revision"]),
        fingerprint=str(preview["fingerprint"]),
    )
    challenge = service.owner_authorization.issue(context)
    token = service.owner_authorization.confirm(challenge.challenge_id, challenge.confirmation_text)
    result = service.accept_proposal(
        proposal_id,
        expected_revision=int(preview["expected_revision"]),
        fingerprint=str(preview["fingerprint"]),
        owner_token=token,
    )
    assert next(
        item for item in result.ledger.truths if item.id == "feature.unresolved"
    ).statement.endswith("deliberately.")
