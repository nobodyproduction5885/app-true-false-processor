from __future__ import annotations

import subprocess
import time
from pathlib import Path

import yaml

from true_false_processor.truth_bindings import (
    TruthBinding,
    TruthBindingStore,
    materialize_truth_binding,
)
from true_false_processor.truth_models import RepositoryIdentity
from true_false_processor.truth_service import TruthService
from true_false_processor.truth_sync import TruthPollingWatcher, sync_truth_binding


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
    materialize_truth_binding(bound.store.load(), bindings, binding)
    return bound, bindings, binding, repository / ".truth"


def _edit(path: Path, statement: str) -> None:
    projection = yaml.safe_load(path.read_text(encoding="utf-8"))
    projection["scopes"]["project"]["product.identity"][0]["statement"] = statement
    path.write_text(yaml.safe_dump(projection, sort_keys=False), encoding="utf-8")


def test_repeated_pending_no_change_and_startup_are_byte_idempotent(
    populated_truth_service: TruthService, tmp_path: Path
) -> None:
    service, bindings, binding, truth_path = _bound(populated_truth_service, tmp_path)
    _edit(truth_path, "One stable pending edit.")
    created = sync_truth_binding(service, bindings, binding)
    first_bytes = bindings.path.read_bytes()
    first_revision = bindings.load_document(ledger_id=service.store.load().id)["revision"]
    for _ in range(4):
        repeated = sync_truth_binding(service, bindings, binding)
        assert repeated.status == "already_pending"
        assert repeated.proposal_ids == created.proposal_ids
        assert bindings.path.read_bytes() == first_bytes
        assert bindings.load_document(ledger_id=service.store.load().id)["revision"] == (
            first_revision
        )
    for _ in range(3):
        assert service.reconcile_startup()[binding.id] == "already_pending"
        assert bindings.path.read_bytes() == first_bytes

    fresh_service, fresh_bindings, fresh_binding, fresh_path = _bound(
        populated_truth_service, tmp_path / "formatting"
    )
    fresh_path.write_text(
        fresh_path.read_text(encoding="utf-8") + "# formatting only\n", encoding="utf-8"
    )
    assert sync_truth_binding(fresh_service, fresh_bindings, fresh_binding).status == "no_changes"
    no_change_bytes = fresh_bindings.path.read_bytes()
    no_change_revision = fresh_bindings.load_document(ledger_id=fresh_service.store.load().id)[
        "revision"
    ]
    for _ in range(4):
        assert sync_truth_binding(fresh_service, fresh_bindings, fresh_binding).status == (
            "no_changes"
        )
        assert fresh_bindings.path.read_bytes() == no_change_bytes
        assert (
            fresh_bindings.load_document(ledger_id=fresh_service.store.load().id)["revision"]
            == no_change_revision
        )


def test_watcher_reconciles_one_stable_hash_once_then_accepts_one_new_edit(
    populated_truth_service: TruthService, tmp_path: Path
) -> None:
    service, bindings, binding, truth_path = _bound(populated_truth_service, tmp_path)
    _edit(truth_path, "Watcher edit one.")
    watcher = TruthPollingWatcher(service, bindings, interval_seconds=0.1)
    watcher.start()
    time.sleep(0.65)
    watcher.stop()
    ledger = service.store.load()
    first_pending = [item for item in ledger.proposals if item.status.value == "pending"]
    assert len(first_pending) == 1
    canonical_bytes = service.store.read_bytes()
    binding_bytes = bindings.path.read_bytes()

    watcher.start()
    time.sleep(0.45)
    watcher.stop()
    assert service.store.read_bytes() == canonical_bytes
    assert bindings.path.read_bytes() == binding_bytes
    assert watcher.last_error_code is None

    _edit(truth_path, "Watcher edit two.")
    watcher.start()
    time.sleep(0.45)
    watcher.stop()
    ledger = service.store.load()
    assert len(ledger.proposals) == 2
    assert sum(item.status.value == "pending" for item in ledger.proposals) == 1
