from __future__ import annotations

import json
import stat
import zipfile
from pathlib import Path

import pytest

from true_false_processor.schema import SchemaError
from true_false_processor.workspace_backup import (
    BACKUP_MANIFEST_FILENAME,
    create_workspace_backup,
    inspect_workspace_backup,
)
from true_false_processor.workspace_store import WorkspaceStore


def _store(tmp_path: Path) -> WorkspaceStore:
    store = WorkspaceStore(tmp_path / "workspace")
    store.initialize()
    return store


def test_same_canonical_data_and_timestamp_produce_identical_backup_bytes(tmp_path: Path) -> None:
    store = _store(tmp_path)
    left = tmp_path / "left.zip"
    right = tmp_path / "right.zip"

    create_workspace_backup(
        store,
        left,
        created_at="2026-08-09T00:00:00Z",
        source_package_version="0.5.0",
    )
    create_workspace_backup(
        store,
        right,
        created_at="2026-08-09T00:00:00Z",
        source_package_version="0.5.0",
    )

    assert left.read_bytes() == right.read_bytes()
    assert (
        inspect_workspace_backup(left).archive_sha256
        == inspect_workspace_backup(right).archive_sha256
    )


def test_non_regular_device_member_is_rejected(tmp_path: Path) -> None:
    archive_path = tmp_path / "device.zip"
    workspace = b"{}"
    responses = b"{}"
    manifest = {
        "schema_version": "1.0",
        "backup_id": "backup_device",
        "source_package_version": "0.5.0",
        "workspace_id": "meaning-workspace",
        "created_at": "2026-08-09T00:00:00Z",
        "snapshot_count": 0,
        "members": [
            {"path": "workspace.json", "size": len(workspace), "sha256": "0" * 64},
            {"path": "responses.json", "size": len(responses), "sha256": "0" * 64},
        ],
    }
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr(BACKUP_MANIFEST_FILENAME, json.dumps(manifest))
        info = zipfile.ZipInfo("workspace.json")
        info.create_system = 3
        info.external_attr = (stat.S_IFCHR | 0o600) << 16
        archive.writestr(info, workspace)
        archive.writestr("responses.json", responses)

    with pytest.raises(SchemaError, match="regular file"):
        inspect_workspace_backup(archive_path)


def test_encrypted_member_flag_is_rejected_before_read(tmp_path: Path) -> None:
    archive_path = tmp_path / "encrypted.zip"
    manifest = {
        "schema_version": "1.0",
        "backup_id": "backup_encrypted",
        "source_package_version": "0.5.0",
        "workspace_id": "meaning-workspace",
        "created_at": "2026-08-09T00:00:00Z",
        "snapshot_count": 0,
        "members": [
            {"path": "workspace.json", "size": 2, "sha256": "0" * 64},
            {"path": "responses.json", "size": 2, "sha256": "0" * 64},
        ],
    }
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr(BACKUP_MANIFEST_FILENAME, json.dumps(manifest))
        archive.writestr("workspace.json", b"{}")
        archive.writestr("responses.json", b"{}")

    raw = bytearray(archive_path.read_bytes())
    # Set the encryption bit on every local and central file header without changing member data.
    index = 0
    while index + 8 < len(raw):
        signature = bytes(raw[index : index + 4])
        if signature == b"PK\x03\x04":
            flags = int.from_bytes(raw[index + 6 : index + 8], "little") | 0x1
            raw[index + 6 : index + 8] = flags.to_bytes(2, "little")
        elif signature == b"PK\x01\x02":
            flags = int.from_bytes(raw[index + 8 : index + 10], "little") | 0x1
            raw[index + 8 : index + 10] = flags.to_bytes(2, "little")
        index += 1
    archive_path.write_bytes(raw)

    with pytest.raises(SchemaError, match="encrypted"):
        inspect_workspace_backup(archive_path)
