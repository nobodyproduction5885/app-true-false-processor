from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

from true_false_processor.schema import SchemaError
from true_false_processor.truth_authorization import TruthOwnerAuthorizationError
from true_false_processor.truth_bindings import (
    TruthBinding,
    TruthBindingStore,
    materialize_truth_binding,
)
from true_false_processor.truth_http import TruthApi
from true_false_processor.truth_models import RepositoryIdentity
from true_false_processor.truth_service import TruthService
from true_false_processor.truth_sync import sync_truth_binding


def _withdrawal(
    service: TruthService, tmp_path: Path
) -> tuple[TruthService, TruthBindingStore, TruthBinding, Path, str]:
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
    path = repository / ".truth"
    materialize_truth_binding(service.store.load(), bindings, binding)
    projection = yaml.safe_load(path.read_text(encoding="utf-8"))
    del projection["scopes"]["project"]["product.identity"]
    path.write_text(yaml.safe_dump(projection, sort_keys=False), encoding="utf-8")
    proposal_id = sync_truth_binding(bound, bindings, binding).proposal_ids[0]
    return bound, bindings, binding, path, proposal_id


def _token(service: TruthService, proposal_id: str, choice: str, preview: dict[str, object]) -> str:
    context = service.proposal_authorization_context(
        proposal_id,
        expected_revision=int(preview["expected_revision"]),
        fingerprint=str(preview["fingerprint"]),
        withdrawal_choice=choice,
    )
    challenge = service.owner_authorization.issue(context)
    return service.owner_authorization.confirm(challenge.challenge_id, challenge.confirmation_text)


def test_selected_withdrawal_previews_are_exact_and_distinct(
    populated_truth_service: TruthService, tmp_path: Path
) -> None:
    service, _bindings, _binding, _path, proposal_id = _withdrawal(
        populated_truth_service, tmp_path
    )
    with pytest.raises(SchemaError, match="explicit canonical choice"):
        service.proposal_preview(proposal_id)

    previews = {
        choice: service.proposal_preview(proposal_id, withdrawal_choice=choice)
        for choice in ("false", "unset", "archive", "reject")
    }
    assert len({str(item["fingerprint"]) for item in previews.values()}) == 4
    assert [step["operation"] for step in previews["false"]["plan"]["steps"]] == ["assign_false"]
    assert [step["operation"] for step in previews["unset"]["plan"]["steps"]] == [
        "unset_assignment"
    ]
    assert [step["operation"] for step in previews["archive"]["plan"]["steps"]] == ["archive_truth"]
    assert previews["reject"]["plan"]["steps"] == []
    assert previews["false"]["affected_truth_ids"] == ["product.identity.arcade"]
    assert previews["false"]["affected_assignment_ids"] == [
        "sample@example.invalid"
    ]
    assert previews["archive"]["backup_recommended"] is True
    assert previews["reject"]["requires_owner_authorization"] is False
    assert (
        TruthApi(service).preview_proposal(
            {"proposal_id": proposal_id, "withdrawal_choice": "false"}
        )["fingerprint"]
        == previews["false"]["fingerprint"]
    )


def test_withdrawal_choice_mismatch_consumes_token_without_mutation(
    populated_truth_service: TruthService, tmp_path: Path
) -> None:
    service, bindings, _binding, path, proposal_id = _withdrawal(populated_truth_service, tmp_path)
    false_preview = service.proposal_preview(proposal_id, withdrawal_choice="false")
    token = _token(service, proposal_id, "false", false_preview)
    ledger_before = service.store.read_bytes()
    bindings_before = bindings.path.read_bytes()
    projection_before = path.read_bytes()

    with pytest.raises(TruthOwnerAuthorizationError):
        service.accept_proposal(
            proposal_id,
            expected_revision=int(false_preview["expected_revision"]),
            fingerprint=str(false_preview["fingerprint"]),
            owner_token=token,
            withdrawal_choice="unset",
        )
    assert service.store.read_bytes() == ledger_before
    assert bindings.path.read_bytes() == bindings_before
    assert path.read_bytes() == projection_before

    with pytest.raises(TruthOwnerAuthorizationError):
        service.accept_proposal(
            proposal_id,
            expected_revision=int(false_preview["expected_revision"]),
            fingerprint=str(false_preview["fingerprint"]),
            owner_token=token,
            withdrawal_choice="false",
        )
    assert service.store.read_bytes() == ledger_before


@pytest.mark.parametrize("choice", ("false", "unset", "archive", "reject"))
def test_selected_withdrawal_acceptance_requires_same_preview(
    populated_truth_service: TruthService, tmp_path: Path, choice: str
) -> None:
    service, _bindings, _binding, _path, proposal_id = _withdrawal(
        populated_truth_service, tmp_path
    )
    preview = service.proposal_preview(proposal_id, withdrawal_choice=choice)
    token = (
        _token(service, proposal_id, choice, preview)
        if preview["requires_owner_authorization"]
        else None
    )
    result = service.accept_proposal(
        proposal_id,
        expected_revision=int(preview["expected_revision"]),
        fingerprint=str(preview["fingerprint"]),
        owner_token=token,
        withdrawal_choice=choice,
    )
    assert result.materialization_status == "materialized"
    decided = next(item for item in result.ledger.proposals if item.id == proposal_id)
    assert decided.status.value == ("rejected" if choice == "reject" else "accepted")
