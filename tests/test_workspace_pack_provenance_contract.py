from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from typing import Any

import pytest

import true_false_processor.workspace_pack_service as pack_service_module
from true_false_processor.workspace_defaults import default_responses, default_workspace
from true_false_processor.workspace_pack_service import WorkspacePackService
from true_false_processor.workspace_packs import builtin_pack, minimal_workspace
from true_false_processor.workspace_store import (
    RESPONSES_FILENAME,
    WORKSPACE_FILENAME,
    RevisionConflict,
    WorkspaceStore,
)
from true_false_processor.workspace_validation import parse_workspace


def _write_minimal_store(directory: Path) -> WorkspaceStore:
    directory.mkdir(parents=True)
    workspace = minimal_workspace(created_at="2026-08-10T00:00:00Z")
    responses = default_responses(workspace)
    (directory / WORKSPACE_FILENAME).write_text(
        json.dumps(workspace.to_dict(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (directory / RESPONSES_FILENAME).write_text(
        json.dumps(responses.to_dict(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return WorkspaceStore(directory)


def test_workspace_contract_has_optional_installed_pack_records() -> None:
    legacy = default_workspace().to_dict()
    legacy.pop("installed_packs", None)
    parsed = parse_workspace(legacy)

    assert parsed.to_dict()["installed_packs"] == []


def test_pack_install_persists_provenance_and_aligns_responses(tmp_path: Path) -> None:
    store = _write_minimal_store(tmp_path / "workspace")
    service = WorkspacePackService(store)
    pack = builtin_pack("core_meaning_workspace")
    preview = service.preview_install(pack, source_kind="builtin")
    workspace, responses = store.load()

    result = service.install(
        pack,
        expected_workspace_revision=workspace.revision,
        expected_responses_revision=responses.revision,
        preview_fingerprint=preview.fingerprint,
        source_kind="builtin",
        installed_at="2026-08-10T00:05:00Z",
    )
    saved_workspace, saved_responses = store.load()
    records = saved_workspace.to_dict()["installed_packs"]

    assert len(records) == 1
    assert records[0]["pack_id"] == "core_meaning_workspace"
    assert records[0]["content_sha256"] == pack["content_sha256"]
    assert records[0]["root_node_ids"] == [
        "personal_profile",
        "portfolio_review",
        "first_project",
    ]
    assert saved_responses.workspace_revision == saved_workspace.revision
    assert result.provenance.to_dict() == records[0]


def test_pack_install_holds_response_reservation_through_workspace_commit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _write_minimal_store(tmp_path / "workspace")
    service = WorkspacePackService(store)
    pack = builtin_pack("core_meaning_workspace")
    preview = service.preview_install(pack, source_kind="builtin")
    workspace, responses = store.load()
    entered_validation = Event()
    release_validation = Event()
    workspace_committed = Event()
    mutation_started = Event()
    original_apply = pack_service_module.apply_pack_install
    original_save = store._save_workspace_reserved

    def gated_apply(*args: Any, **kwargs: Any) -> Any:
        entered_validation.set()
        assert release_validation.wait(timeout=5)
        return original_apply(*args, **kwargs)

    def tracked_save(*args: Any, **kwargs: Any) -> Any:
        saved = original_save(*args, **kwargs)
        workspace_committed.set()
        return saved

    monkeypatch.setattr(pack_service_module, "apply_pack_install", gated_apply)
    monkeypatch.setattr(store, "_save_workspace_reserved", tracked_save)

    def mutate_responses() -> tuple[str, bool]:
        mutation_started.set()
        try:
            store.save_responses(responses, expected_revision=responses.revision)
        except RevisionConflict:
            return "conflict", workspace_committed.is_set()
        return "saved", workspace_committed.is_set()

    with ThreadPoolExecutor(max_workers=2) as executor:
        install_future = executor.submit(
            service.install,
            pack,
            expected_workspace_revision=workspace.revision,
            expected_responses_revision=responses.revision,
            preview_fingerprint=preview.fingerprint,
            source_kind="builtin",
            installed_at="2026-08-10T00:05:00Z",
        )
        assert entered_validation.wait(timeout=5)
        mutation_future = executor.submit(mutate_responses)
        assert mutation_started.wait(timeout=5)
        time.sleep(0.1)
        assert not mutation_future.done()
        release_validation.set()
        installed = install_future.result(timeout=5)
        outcome, saw_commit = mutation_future.result(timeout=5)

    saved_workspace, saved_responses = store.load()
    assert installed.workspace.revision == workspace.revision + 1
    assert saved_workspace.revision == workspace.revision + 1
    assert saved_responses.workspace_revision == saved_workspace.revision
    assert outcome in {"saved", "conflict"}
    assert saw_commit


def test_read_only_legacy_load_does_not_rewrite_pack_provenance(tmp_path: Path) -> None:
    store = WorkspaceStore(tmp_path / "legacy")
    store.initialize()
    original = store.workspace_path.read_bytes()
    document = json.loads(original)
    document.pop("installed_packs", None)
    store.workspace_path.write_text(
        json.dumps(document, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    legacy_bytes = store.workspace_path.read_bytes()

    loaded, _responses = store.load()

    assert loaded.to_dict()["installed_packs"] == []
    assert store.workspace_path.read_bytes() == legacy_bytes


def test_pack_reinstall_reports_installed_status_instead_of_overwriting(tmp_path: Path) -> None:
    store = _write_minimal_store(tmp_path / "workspace")
    service = WorkspacePackService(store)
    pack = builtin_pack("core_meaning_workspace")
    preview = service.preview_install(pack, source_kind="builtin")
    workspace, responses = store.load()
    service.install(
        pack,
        expected_workspace_revision=workspace.revision,
        expected_responses_revision=responses.revision,
        preview_fingerprint=preview.fingerprint,
        source_kind="builtin",
        installed_at="2026-08-10T00:05:00Z",
    )

    status = service.status()
    difference = service.diff(pack)

    assert status["installed_packs"][0]["pack_id"] == "core_meaning_workspace"
    assert difference["status"] == "installed-current"
    assert difference["changed_definition_ids"] == []
