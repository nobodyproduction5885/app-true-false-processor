from __future__ import annotations

import subprocess
from pathlib import Path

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


def test_unchanged_external_diff_is_already_pending_without_revision(
    populated_truth_service: TruthService, tmp_path: Path
) -> None:
    service, bindings, binding, path = _bound(populated_truth_service, tmp_path)
    _statement(path, "This repository is a stable broad arcade.")
    created = sync_truth_binding(service, bindings, binding)
    canonical = service.store.read_bytes()
    revision = service.store.load().revision
    repeated = sync_truth_binding(service, bindings, binding)
    assert repeated.status == "already_pending"
    assert repeated.proposal_ids == created.proposal_ids
    assert service.store.load().revision == revision
    assert service.store.read_bytes() == canonical


def test_changed_external_diff_supersedes_prior_pending_plan(
    populated_truth_service: TruthService, tmp_path: Path
) -> None:
    service, bindings, binding, path = _bound(populated_truth_service, tmp_path)
    _statement(path, "This repository is the first broad arcade.")
    first = sync_truth_binding(service, bindings, binding)
    _statement(path, "This repository is the final broad arcade.")
    second = sync_truth_binding(service, bindings, binding)
    ledger = service.store.load()
    assert second.status == "proposals_created"
    assert next(
        item for item in ledger.proposals if item.id == first.proposal_ids[0]
    ).status.value == ("superseded")
    assert next(
        item for item in ledger.proposals if item.id == second.proposal_ids[0]
    ).status.value == ("pending")


def test_formatting_only_edit_resolves_without_canonical_revision(
    populated_truth_service: TruthService, tmp_path: Path
) -> None:
    service, bindings, binding, path = _bound(populated_truth_service, tmp_path)
    before = service.store.read_bytes()
    path.write_text(path.read_text(encoding="utf-8") + "# local formatting\n", encoding="utf-8")
    result = sync_truth_binding(service, bindings, binding)
    assert result.status == "no_changes"
    assert service.store.read_bytes() == before
