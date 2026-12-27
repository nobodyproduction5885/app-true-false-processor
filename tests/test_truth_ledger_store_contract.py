from __future__ import annotations

from pathlib import Path

import pytest

from true_false_processor.truth_operations import TruthOperation, TruthOperationKind
from true_false_processor.truth_store import TruthLedgerStore, TruthRevisionConflict


def test_explicit_init_is_empty_deterministic_and_no_read_rewrite(tmp_path: Path) -> None:
    store = TruthLedgerStore(tmp_path / "ledger")
    ledger = store.initialize("synthetic.empty", occurred_at="2026-08-24T12:00:00Z")
    before = store.read_bytes()
    loaded = store.load()
    assert store.read_bytes() == before
    assert loaded == ledger
    assert loaded.truths == ()
    assert loaded.assignments == ()
    assert len(loaded.scopes) == 1


def test_init_never_overwrites_and_stale_commit_preserves_exact_bytes(
    truth_service: object,
) -> None:
    service = truth_service
    before = service.store.read_bytes()  # type: ignore[attr-defined]
    with pytest.raises(FileExistsError):
        service.store.initialize("other")  # type: ignore[attr-defined]
    assert service.store.read_bytes() == before  # type: ignore[attr-defined]

    operation = TruthOperation.create(
        TruthOperationKind.CREATE_TRUTH,
        truth_id="safe.truth",
        payload={"statement": "Safe synthetic truth.", "domain_path": ["safe"]},
    )
    preview = service.preview(operation)  # type: ignore[attr-defined]
    with pytest.raises(TruthRevisionConflict):
        service.store.commit(preview.candidate, expected_revision=99)  # type: ignore[attr-defined]
    assert service.store.read_bytes() == before  # type: ignore[attr-defined]


def test_store_rejects_symlink_owned_file_when_supported(tmp_path: Path) -> None:
    source = tmp_path / "source.json"
    source.write_text("{}", encoding="utf-8")
    directory = tmp_path / "ledger"
    directory.mkdir()
    target = directory / "truth-ledger.json"
    try:
        target.symlink_to(source)
    except OSError:
        pytest.skip("symlink creation is unavailable")
    store = TruthLedgerStore(directory)
    with pytest.raises(Exception, match="symbolic link"):
        store.load()
