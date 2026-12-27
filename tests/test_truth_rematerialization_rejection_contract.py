from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import yaml

from true_false_processor.cli import main
from true_false_processor.truth_bindings import (
    TruthBinding,
    TruthBindingStore,
    materialize_truth_binding,
)
from true_false_processor.truth_http import TruthApi
from true_false_processor.truth_models import RepositoryIdentity
from true_false_processor.truth_operations import TruthPreviewConflict
from true_false_processor.truth_service import TruthService
from true_false_processor.truth_sync import sync_truth_binding


def _bound(
    service: TruthService, tmp_path: Path
) -> tuple[TruthService, TruthBindingStore, TruthBinding, Path, Path]:
    repository = tmp_path / "repository"
    subprocess.run(["git", "init", "-b", "feat/snake", str(repository)], check=True)
    workspace = repository / "workspace.txt"
    workspace.write_text("workspace\n", encoding="utf-8")
    bindings = TruthBindingStore(tmp_path / "truth-bindings.local.json")
    binding = TruthBinding(
        "arcade",
        "project.arcade",
        repository,
        RepositoryIdentity("local", "synthetic/repository"),
    )
    bindings.add(service.store.load(), binding)
    bound = TruthService(service.store, bindings)
    materialize_truth_binding(bound.store.load(), bindings, binding)
    return bound, bindings, binding, repository / ".truth", workspace


def _edit(path: Path, statement: str) -> None:
    projection = yaml.safe_load(path.read_text(encoding="utf-8"))
    projection["scopes"]["project"]["product.identity"][0]["statement"] = statement
    path.write_text(yaml.safe_dump(projection, sort_keys=False), encoding="utf-8")


def test_stale_rejection_preserves_newer_working_copy_and_all_owned_bytes(
    populated_truth_service: TruthService, tmp_path: Path
) -> None:
    service, bindings, binding, truth_path, workspace = _bound(populated_truth_service, tmp_path)
    _edit(truth_path, "External edit A.")
    proposal_id = sync_truth_binding(service, bindings, binding).proposal_ids[0]
    _edit(truth_path, "External edit B must survive.")
    before = (
        service.store.read_bytes(),
        bindings.path.read_bytes(),
        truth_path.read_bytes(),
        workspace.read_bytes(),
    )
    with pytest.raises(TruthPreviewConflict, match="working copy changed"):
        service.proposal_rejection_preview(proposal_id)
    assert (
        service.store.read_bytes(),
        bindings.path.read_bytes(),
        truth_path.read_bytes(),
        workspace.read_bytes(),
    ) == before


def test_exact_rejection_commits_once_and_restores_projection(
    populated_truth_service: TruthService, tmp_path: Path
) -> None:
    service, bindings, binding, truth_path, _workspace = _bound(populated_truth_service, tmp_path)
    _edit(truth_path, "External edit A is deliberately rejected.")
    proposal_id = sync_truth_binding(service, bindings, binding).proposal_ids[0]
    preview = service.proposal_rejection_preview(proposal_id)
    before_revision = service.store.load().revision
    result = service.reject_proposal(
        proposal_id,
        expected_revision=int(preview["expected_revision"]),
        fingerprint=str(preview["fingerprint"]),
    )
    assert result.ledger.revision == before_revision + 1
    assert result.materialization_status == "materialized"
    proposal = next(item for item in result.ledger.proposals if item.id == proposal_id)
    assert proposal.status.value == "rejected"
    assert b"External edit A" not in truth_path.read_bytes()


def test_rematerialization_requires_exact_preview_and_owner_discard(
    populated_truth_service: TruthService, tmp_path: Path
) -> None:
    service, _bindings, _binding, truth_path, _workspace = _bound(populated_truth_service, tmp_path)
    _edit(truth_path, "An unsynchronized working change.")
    ordinary = service.materialization_preview("arcade")
    assert ordinary["classification"] == "pending_external_change"
    assert ordinary["can_apply"] is False
    with pytest.raises(TruthPreviewConflict, match="explicit discard"):
        service.apply_materialization(
            "arcade",
            expected_revision=int(ordinary["expected_revision"]),
            fingerprint=str(ordinary["fingerprint"]),
        )

    discard = service.materialization_preview("arcade", discard_working_change=True)
    assert discard["requires_owner_authorization"] is True
    context = service.materialization_authorization_context(
        "arcade",
        expected_revision=int(discard["expected_revision"]),
        fingerprint=str(discard["fingerprint"]),
    )
    challenge = service.owner_authorization.issue(context)
    token = service.owner_authorization.confirm(challenge.challenge_id, challenge.confirmation_text)
    result = service.apply_materialization(
        "arcade",
        expected_revision=int(discard["expected_revision"]),
        fingerprint=str(discard["fingerprint"]),
        discard_working_change=True,
        owner_token=token,
    )
    assert result["materialization"] == "materialized"
    assert b"unsynchronized working change" not in truth_path.read_bytes()


def test_http_and_cli_require_exact_rematerialization_and_rejection_previews(
    populated_truth_service: TruthService, tmp_path: Path, capsys: object
) -> None:
    service, bindings, binding, truth_path, _workspace = _bound(populated_truth_service, tmp_path)
    api = TruthApi(service)
    preview = api.preview_materialization({"binding_id": binding.id})
    result = api.materialize(
        {
            "binding_id": binding.id,
            "expected_revision": preview["expected_revision"],
            "fingerprint": preview["fingerprint"],
        }
    )
    assert result["materialization"] == "current"

    assert (
        main(
            [
                "truth",
                "materialize",
                str(service.store.directory),
                str(bindings.path),
                "preview",
                binding.id,
            ]
        )
        == 0
    )
    cli_preview = json.loads(capsys.readouterr().out)  # type: ignore[attr-defined]
    assert (
        main(
            [
                "truth",
                "materialize",
                str(service.store.directory),
                str(bindings.path),
                "apply",
                binding.id,
                "--expected-revision",
                str(cli_preview["expected_revision"]),
                "--fingerprint",
                cli_preview["fingerprint"],
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["materialization"] == "current"  # type: ignore[attr-defined]

    _edit(truth_path, "HTTP rejection requires a fingerprint.")
    proposal_id = sync_truth_binding(service, bindings, binding).proposal_ids[0]
    rejection = api.preview_proposal_rejection({"proposal_id": proposal_id})
    rejected = api.reject_proposal(
        {
            "proposal_id": proposal_id,
            "expected_revision": rejection["expected_revision"],
            "fingerprint": rejection["fingerprint"],
        }
    )
    assert rejected["materialization"] == "materialized"
