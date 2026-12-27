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
    bound = TruthService(service.store, bindings)
    materialize_truth_binding(service.store.load(), bindings, binding)
    return bound, bindings, binding, repository / ".truth"


def _statement(path: Path, value: str) -> None:
    projection = yaml.safe_load(path.read_text(encoding="utf-8"))
    projection["scopes"]["project"]["product.identity"][0]["statement"] = value
    path.write_text(yaml.safe_dump(projection, sort_keys=False), encoding="utf-8")


def test_changed_diff_supersedes_and_replaces_in_one_revision(
    populated_truth_service: TruthService, tmp_path: Path
) -> None:
    service, bindings, binding, path = _bound(populated_truth_service, tmp_path)
    _statement(path, "This repository is the first proposed arcade.")
    first_id = sync_truth_binding(service, bindings, binding).proposal_ids[0]
    before = service.store.load().revision
    _statement(path, "This repository is the replacement proposed arcade.")
    second_id = sync_truth_binding(service, bindings, binding).proposal_ids[0]
    ledger = service.store.load()
    assert ledger.revision == before + 1
    assert next(item for item in ledger.proposals if item.id == first_id).status.value == (
        "superseded"
    )
    assert next(item for item in ledger.proposals if item.id == second_id).status.value == (
        "pending"
    )
    assert [item.kind.value for item in ledger.events[-2:]] == [
        "proposal_superseded",
        "proposal_created",
    ]
    assert {item.revision for item in ledger.events[-2:]} == {ledger.revision}


def test_interruption_before_canonical_commit_has_zero_mutation(
    populated_truth_service: TruthService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, bindings, binding, path = _bound(populated_truth_service, tmp_path)
    _statement(path, "This repository has an interrupted proposal.")
    ledger_before = service.store.read_bytes()
    bindings_before = bindings.path.read_bytes()

    def fail_commit(*_args: object, **_kwargs: object) -> object:
        raise OSError("synthetic canonical interruption")

    monkeypatch.setattr(service.store, "commit", fail_commit)
    with pytest.raises(OSError, match="canonical interruption"):
        sync_truth_binding(service, bindings, binding)
    assert service.store.read_bytes() == ledger_before
    assert bindings.path.read_bytes() == bindings_before


def test_post_commit_binding_state_failure_recovers_without_duplicate(
    populated_truth_service: TruthService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, bindings, binding, path = _bound(populated_truth_service, tmp_path)
    _statement(path, "This repository has recoverable local reconciliation state.")
    original = bindings.record_reconciliation

    def fail_state(*_args: object, **_kwargs: object) -> None:
        raise OSError("synthetic binding-state interruption")

    monkeypatch.setattr(bindings, "record_reconciliation", fail_state)
    first = sync_truth_binding(service, bindings, binding)
    assert first.status == "stale_after_commit"
    proposal_id = first.proposal_ids[0]
    assert (
        len([item for item in service.store.load().proposals if item.status.value == "pending"])
        == 1
    )

    for _ in range(3):
        repeated = sync_truth_binding(service, bindings, binding)
        assert repeated.status == "stale_after_commit"
        assert repeated.proposal_ids == (proposal_id,)
        assert (
            len([item for item in service.store.load().proposals if item.status.value == "pending"])
            == 1
        )

    monkeypatch.setattr(bindings, "record_reconciliation", original)
    recovered = sync_truth_binding(service, bindings, binding)
    assert recovered.status == "already_pending"
    assert recovered.proposal_ids == (proposal_id,)
    for _ in range(2):
        assert service.reconcile_startup()[binding.id] == "already_pending"
        assert (
            len([item for item in service.store.load().proposals if item.status.value == "pending"])
            == 1
        )
