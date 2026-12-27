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
from true_false_processor.truth_models import RepositoryIdentity, TruthProposalStatus
from true_false_processor.truth_service import TruthService
from true_false_processor.truth_sync import TruthPollingWatcher


def test_watcher_debounces_rapid_writes_to_the_final_stable_diff(
    populated_truth_service: TruthService, tmp_path: Path
) -> None:
    repository = tmp_path / "repository"
    subprocess.run(["git", "init", "-b", "feat/snake", str(repository)], check=True)
    bindings = TruthBindingStore(tmp_path / "truth-bindings.local.json")
    binding = TruthBinding(
        "arcade",
        "project.arcade",
        repository,
        RepositoryIdentity("local", "synthetic/repository"),
    )
    bindings.add(populated_truth_service.store.load(), binding)
    service = TruthService(populated_truth_service.store, bindings)
    materialize_truth_binding(service.store.load(), bindings, binding)
    path = repository / ".truth"
    watcher = TruthPollingWatcher(service, bindings, interval_seconds=0.1)
    watcher.start()
    try:
        for statement in (
            "This repository is an intermediate arcade.",
            "This repository is the final stable arcade.",
        ):
            projection = yaml.safe_load(path.read_text(encoding="utf-8"))
            projection["scopes"]["project"]["product.identity"][0]["statement"] = statement
            path.write_text(yaml.safe_dump(projection, sort_keys=False), encoding="utf-8")
            time.sleep(0.02)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            pending = [
                item
                for item in service.store.load().proposals
                if item.status is TruthProposalStatus.PENDING
            ]
            if pending:
                break
            time.sleep(0.05)
    finally:
        watcher.stop()
    pending = [
        item
        for item in service.store.load().proposals
        if item.status is TruthProposalStatus.PENDING
    ]
    assert len(pending) == 1
    assert pending[0].plan.steps[0].payload["statement"] == (
        "This repository is the final stable arcade."
    )
    assert watcher.last_error_code is None
