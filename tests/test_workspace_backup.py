from __future__ import annotations

import json
import stat
import zipfile
from pathlib import Path

import pytest

import true_false_processor.workspace_backup as workspace_backup
from true_false_processor.schema import SchemaError
from true_false_processor.workspace_backup import (
    BACKUP_MANIFEST_FILENAME,
    create_workspace_backup,
    inspect_workspace_backup,
    restore_workspace_backup,
)
from true_false_processor.workspace_service import WorkspaceService
from true_false_processor.workspace_snapshots import save_workspace_snapshot
from true_false_processor.workspace_store import WorkspaceStore


def _prepared_store(tmp_path: Path) -> WorkspaceStore:
    store = WorkspaceStore(tmp_path / "source")
    store.initialize(title="Portable Meaning Workspace")
    service = WorkspaceService(store)
    _workspace, responses = store.load()
    service.set_response(
        question_id="personal_explore",
        value="true",
        expected_revision=responses.revision,
        reviewed_at="2026-08-09T00:00:00Z",
    )
    save_workspace_snapshot(
        store,
        node_id="human",
        label="Portable baseline",
        created_at="2026-08-09T00:01:00Z",
    )
    (store.directory / "owner-notes.txt").write_text("not owned by backup", encoding="utf-8")
    return store


def test_backup_round_trip_preserves_canonical_workspace_history(tmp_path: Path) -> None:
    store = _prepared_store(tmp_path)
    backup = tmp_path / "workspace.tfp-backup.zip"
    inspection = create_workspace_backup(
        store,
        backup,
        created_at="2026-08-09T00:02:00Z",
        source_package_version="0.5.0",
    )

    assert inspection.manifest["workspace_id"] == "meaning-workspace"
    assert inspection.snapshot_count == 1
    assert len(inspection.archive_sha256) == 64
    assert "owner-notes.txt" not in {item["path"] for item in inspection.manifest["members"]}

    destination = tmp_path / "restored"
    restored = restore_workspace_backup(backup, destination)
    restored_workspace, restored_responses = restored.load()
    original_workspace, original_responses = store.load()

    assert restored_workspace.to_dict() == original_workspace.to_dict()
    assert restored_responses.to_dict() == original_responses.to_dict()
    assert restored.workspace_path.read_bytes() == store.workspace_path.read_bytes()
    assert restored.responses_path.read_bytes() == store.responses_path.read_bytes()
    assert len(list((destination / "snapshots").glob("*.json"))) == 1
    assert not (destination / "owner-notes.txt").exists()


def test_backup_is_read_only_and_refuses_overwrite(tmp_path: Path) -> None:
    store = _prepared_store(tmp_path)
    workspace_before = store.workspace_path.read_bytes()
    responses_before = store.responses_path.read_bytes()
    backup = tmp_path / "workspace.zip"

    create_workspace_backup(store, backup, created_at="2026-08-09T00:02:00Z")
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        create_workspace_backup(store, backup, created_at="2026-08-09T00:03:00Z")

    assert store.workspace_path.read_bytes() == workspace_before
    assert store.responses_path.read_bytes() == responses_before


def test_restore_refuses_existing_destination(tmp_path: Path) -> None:
    store = _prepared_store(tmp_path)
    backup = tmp_path / "workspace.zip"
    create_workspace_backup(store, backup, created_at="2026-08-09T00:02:00Z")
    destination = tmp_path / "existing"
    destination.mkdir()
    (destination / "notes.txt").write_text("preserve", encoding="utf-8")

    with pytest.raises(FileExistsError, match="already exists"):
        restore_workspace_backup(backup, destination)
    assert (destination / "notes.txt").read_text(encoding="utf-8") == "preserve"


def test_restore_does_not_replace_destination_created_during_publication(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _prepared_store(tmp_path)
    backup = tmp_path / "workspace.zip"
    create_workspace_backup(store, backup, created_at="2026-08-09T00:02:00Z")
    destination = tmp_path / "raced-destination"
    original_publish = workspace_backup._atomic_publish_directory

    def create_competing_destination(source: Path, target: Path) -> None:
        assert target == destination
        destination.mkdir()
        (destination / "notes.txt").write_text("preserve competitor", encoding="utf-8")
        original_publish(source, target)

    monkeypatch.setattr(
        workspace_backup,
        "_atomic_publish_directory",
        create_competing_destination,
    )

    with pytest.raises(FileExistsError):
        restore_workspace_backup(backup, destination)

    assert (destination / "notes.txt").read_text(encoding="utf-8") == "preserve competitor"
    assert not (destination / "workspace.json").exists()
    assert not list(tmp_path.glob(".raced-destination.*.restore"))


def test_restore_publishes_completed_directory_with_one_atomic_move(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _prepared_store(tmp_path)
    backup = tmp_path / "workspace.zip"
    create_workspace_backup(store, backup, created_at="2026-08-09T00:02:00Z")
    destination = tmp_path / "atomic-destination"
    original_publish = workspace_backup._atomic_publish_directory
    calls: list[tuple[Path, Path]] = []

    def observe_completed_source(source: Path, target: Path) -> None:
        calls.append((source, target))
        assert not target.exists()
        assert (source / "workspace.json").is_file()
        assert (source / "responses.json").is_file()
        original_publish(source, target)

    monkeypatch.setattr(
        workspace_backup,
        "_atomic_publish_directory",
        observe_completed_source,
    )

    restore_workspace_backup(backup, destination)

    assert len(calls) == 1
    assert calls[0][1] == destination
    assert (destination / "workspace.json").is_file()
    assert (destination / "responses.json").is_file()


def _rewrite_archive(
    source: Path,
    destination: Path,
    mutate: object,
) -> None:
    with zipfile.ZipFile(source, "r") as archive:
        members = [(info, archive.read(info)) for info in archive.infolist()]
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for info, content in members:
            new_name, new_content, external_attr = mutate(
                info.filename, content, info.external_attr
            )
            rewritten = zipfile.ZipInfo(new_name, date_time=(1980, 1, 1, 0, 0, 0))
            rewritten.compress_type = zipfile.ZIP_DEFLATED
            rewritten.create_system = 3
            rewritten.external_attr = external_attr
            archive.writestr(rewritten, new_content)


def test_hash_tampering_is_rejected_without_partial_restore(tmp_path: Path) -> None:
    store = _prepared_store(tmp_path)
    backup = tmp_path / "workspace.zip"
    create_workspace_backup(store, backup, created_at="2026-08-09T00:02:00Z")
    tampered = tmp_path / "tampered.zip"

    def mutate(name: str, content: bytes, external_attr: int) -> tuple[str, bytes, int]:
        if name == "responses.json":
            document = json.loads(content)
            document["revision"] += 1
            content = (json.dumps(document, indent=2, sort_keys=True) + "\n").encode()
        return name, content, external_attr

    _rewrite_archive(backup, tampered, mutate)
    destination = tmp_path / "restored"
    with pytest.raises(SchemaError, match="hash mismatch"):
        restore_workspace_backup(tampered, destination)
    assert not destination.exists()


@pytest.mark.parametrize(
    "unsafe_name",
    ("../workspace.json", "/absolute.json", "C:\\workspace.json", "snapshots/%2e%2e.json"),
)
def test_unsafe_archive_member_paths_are_rejected(tmp_path: Path, unsafe_name: str) -> None:
    archive_path = tmp_path / "unsafe.zip"
    manifest = {
        "schema_version": "1.0",
        "backup_id": "backup_unsafe",
        "source_package_version": "0.5.0",
        "workspace_id": "meaning-workspace",
        "created_at": "2026-08-09T00:00:00Z",
        "snapshot_count": 0,
        "members": [
            {"path": "workspace.json", "size": 0, "sha256": "0" * 64},
            {"path": "responses.json", "size": 0, "sha256": "0" * 64},
        ],
    }
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr(BACKUP_MANIFEST_FILENAME, json.dumps(manifest))
        archive.writestr(unsafe_name, b"{}")
    with pytest.raises(SchemaError, match="unsafe member"):
        inspect_workspace_backup(archive_path)


def test_symbolic_link_member_is_rejected(tmp_path: Path) -> None:
    archive_path = tmp_path / "symlink.zip"
    manifest = {
        "schema_version": "1.0",
        "backup_id": "backup_symlink",
        "source_package_version": "0.5.0",
        "workspace_id": "meaning-workspace",
        "created_at": "2026-08-09T00:00:00Z",
        "snapshot_count": 0,
        "members": [
            {"path": "workspace.json", "size": 6, "sha256": "0" * 64},
            {"path": "responses.json", "size": 2, "sha256": "0" * 64},
        ],
    }
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr(BACKUP_MANIFEST_FILENAME, json.dumps(manifest))
        info = zipfile.ZipInfo("workspace.json")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, b"target")
        archive.writestr("responses.json", b"{}")
    with pytest.raises(SchemaError, match="symbolic link"):
        inspect_workspace_backup(archive_path)


def test_manifest_member_mismatch_is_rejected(tmp_path: Path) -> None:
    store = _prepared_store(tmp_path)
    backup = tmp_path / "workspace.zip"
    create_workspace_backup(store, backup, created_at="2026-08-09T00:02:00Z")
    missing = tmp_path / "missing.zip"

    def mutate(name: str, content: bytes, external_attr: int) -> tuple[str, bytes, int]:
        if name == BACKUP_MANIFEST_FILENAME:
            document = json.loads(content)
            document["members"] = [
                item for item in document["members"] if item["path"] != "responses.json"
            ]
            content = (json.dumps(document, indent=2, sort_keys=True) + "\n").encode()
        return name, content, external_attr

    _rewrite_archive(backup, missing, mutate)
    with pytest.raises(SchemaError, match="member list"):
        inspect_workspace_backup(missing)
