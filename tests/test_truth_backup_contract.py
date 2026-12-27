from __future__ import annotations

from pathlib import Path

import pytest

from true_false_processor.truth_backup import (
    create_truth_backup,
    inspect_truth_backup,
    restore_truth_backup,
)
from true_false_processor.truth_service import TruthService


def test_portable_backup_contains_only_manifest_and_canonical_ledger(
    populated_truth_service: TruthService,
    tmp_path: Path,
) -> None:
    path = tmp_path / "ledger.truth-backup.zip"
    first = create_truth_backup(populated_truth_service.store, path)
    inspected = inspect_truth_backup(path)
    assert inspected == first
    assert inspected.members == ("manifest.json", "truth-ledger.json")
    restored = restore_truth_backup(path, tmp_path / "restored")
    assert restored.load() == populated_truth_service.store.load()
    with pytest.raises(FileExistsError):
        restore_truth_backup(path, tmp_path / "restored")
