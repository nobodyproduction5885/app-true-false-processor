from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Final, cast

from .schema import SchemaError
from .truth_store import TRUTH_LEDGER_FILENAME, TruthLedgerStore, atomic_replace_bytes
from .truth_validation import (
    MAX_TRUTH_DOCUMENT_BYTES,
    parse_truth_json_object,
    parse_truth_ledger_json,
)

TRUTH_BACKUP_SCHEMA: Final = "nobodyworld.truth/backup-v1"
TRUTH_BACKUP_MANIFEST: Final = "manifest.json"
MAX_TRUTH_BACKUP_BYTES: Final = 32 * 1024 * 1024
_FIXED_ZIP_TIME = (1980, 1, 1, 0, 0, 0)


@dataclass(frozen=True)
class TruthBackupInspection:
    ledger_id: str
    ledger_revision: int
    archive_sha256: str
    archive_size: int
    members: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": TRUTH_BACKUP_SCHEMA,
            "ledger_id": self.ledger_id,
            "ledger_revision": self.ledger_revision,
            "archive_sha256": self.archive_sha256,
            "archive_size": self.archive_size,
            "members": list(self.members),
        }


def _sha256(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest().upper()


def _zip_info(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=_FIXED_ZIP_TIME)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o100600 << 16
    return info


def _safe_member(name: str) -> bool:
    path = PurePosixPath(name)
    return bool(name) and not path.is_absolute() and ".." not in path.parts and "\\" not in name


def create_truth_backup(
    store: TruthLedgerStore,
    destination: str | Path,
    *,
    overwrite: bool = False,
) -> TruthBackupInspection:
    target = Path(destination)
    if target.exists() and not overwrite:
        raise FileExistsError("truth backup destination already exists")
    ledger_bytes = store.read_bytes()
    ledger = parse_truth_ledger_json(ledger_bytes)
    manifest = {
        "schema": TRUTH_BACKUP_SCHEMA,
        "ledger_id": ledger.id,
        "ledger_revision": ledger.revision,
        "members": [
            {
                "path": TRUTH_LEDGER_FILENAME,
                "size": len(ledger_bytes),
                "sha256": _sha256(ledger_bytes),
            }
        ],
    }
    manifest_bytes = (
        json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    ).encode("utf-8")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(_zip_info(TRUTH_BACKUP_MANIFEST), manifest_bytes)
        archive.writestr(_zip_info(TRUTH_LEDGER_FILENAME), ledger_bytes)
    content = buffer.getvalue()
    if len(content) > MAX_TRUTH_BACKUP_BYTES:
        raise SchemaError("truth backup is outside the supported size limit")
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_replace_bytes(target, content)
    return inspect_truth_backup(target)


def _load_backup(path: Path) -> tuple[dict[str, bytes], dict[str, Any], bytes]:
    content = path.read_bytes()
    if len(content) > MAX_TRUTH_BACKUP_BYTES:
        raise SchemaError("truth backup is outside the supported size limit")
    try:
        with zipfile.ZipFile(io.BytesIO(content), "r") as archive:
            infos = archive.infolist()
            names = [item.filename for item in infos]
            if len(names) != len(set(names)) or set(names) != {
                TRUTH_BACKUP_MANIFEST,
                TRUTH_LEDGER_FILENAME,
            }:
                raise SchemaError("truth backup member inventory is invalid")
            members: dict[str, bytes] = {}
            total = 0
            for info in infos:
                if not _safe_member(info.filename) or info.is_dir():
                    raise SchemaError("truth backup contains an unsafe member")
                mode = info.external_attr >> 16
                if mode and (mode & 0o170000) not in {0, 0o100000}:
                    raise SchemaError("truth backup contains a non-regular member")
                if info.file_size > MAX_TRUTH_DOCUMENT_BYTES:
                    raise SchemaError("truth backup member is outside the supported size limit")
                total += info.file_size
                if total > MAX_TRUTH_BACKUP_BYTES:
                    raise SchemaError("truth backup expands beyond the supported size limit")
                if info.compress_size and info.file_size / info.compress_size > 100:
                    raise SchemaError("truth backup has an unsafe compression ratio")
                members[info.filename] = archive.read(info)
    except (zipfile.BadZipFile, OSError, RuntimeError, EOFError) as exc:
        raise SchemaError("truth backup is not a supported ZIP archive") from exc
    manifest = parse_truth_json_object(
        members[TRUTH_BACKUP_MANIFEST], label="truth backup manifest"
    )
    if set(manifest) != {"schema", "ledger_id", "ledger_revision", "members"}:
        raise SchemaError("truth backup manifest is invalid")
    if manifest["schema"] != TRUTH_BACKUP_SCHEMA or not isinstance(manifest["members"], list):
        raise SchemaError("truth backup manifest is invalid")
    records = cast(list[dict[str, Any]], manifest["members"])
    if len(records) != 1 or records[0].get("path") != TRUTH_LEDGER_FILENAME:
        raise SchemaError("truth backup manifest member inventory is invalid")
    ledger_bytes = members[TRUTH_LEDGER_FILENAME]
    if records[0].get("size") != len(ledger_bytes) or records[0].get("sha256") != _sha256(
        ledger_bytes
    ):
        raise SchemaError("truth backup member verification failed")
    ledger = parse_truth_ledger_json(ledger_bytes)
    if manifest["ledger_id"] != ledger.id or manifest["ledger_revision"] != ledger.revision:
        raise SchemaError("truth backup ledger identity is invalid")
    return members, manifest, content


def inspect_truth_backup(path: str | Path) -> TruthBackupInspection:
    members, manifest, content = _load_backup(Path(path))
    return TruthBackupInspection(
        ledger_id=str(manifest["ledger_id"]),
        ledger_revision=int(manifest["ledger_revision"]),
        archive_sha256=_sha256(content),
        archive_size=len(content),
        members=tuple(sorted(members)),
    )


def restore_truth_backup(path: str | Path, destination: str | Path) -> TruthLedgerStore:
    members, _manifest, _content = _load_backup(Path(path))
    target = Path(destination)
    if target.exists() or target.is_symlink():
        raise FileExistsError("truth restore destination already exists")
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(
        tempfile.mkdtemp(prefix=f".{target.name}.", suffix=".restore", dir=target.parent)
    )
    try:
        ledger_path = temporary / TRUTH_LEDGER_FILENAME
        ledger_path.write_bytes(members[TRUTH_LEDGER_FILENAME])
        restored = TruthLedgerStore(temporary)
        restored.load()
        os.replace(temporary, target)
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return TruthLedgerStore(target)
