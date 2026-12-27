from __future__ import annotations

import ctypes
import errno
import hashlib
import io
import json
import os
import shutil
import stat
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path, PurePosixPath
from typing import Any, Final, cast

from .models import utc_now
from .schema import SchemaError, validate_workspace_backup_manifest_document
from .workspace_follow_through import parse_workspace_follow_through
from .workspace_follow_through_store import FOLLOW_THROUGH_FILENAME, FollowThroughStore
from .workspace_snapshots import (
    WorkspaceSnapshot,
    parse_workspace_snapshot,
    validate_workspace_snapshot_context,
)
from .workspace_store import RESPONSES_FILENAME, WORKSPACE_FILENAME, WorkspaceStore
from .workspace_validation import parse_workspace, parse_workspace_responses

WORKSPACE_BACKUP_MANIFEST_SCHEMA_VERSION: Final = "1.0"
BACKUP_MANIFEST_FILENAME: Final = "manifest.json"
MAX_BACKUP_MEMBERS: Final = 1024
MAX_MEMBER_BYTES: Final = 16 * 1024 * 1024
MAX_TOTAL_BYTES: Final = 128 * 1024 * 1024
MAX_ARCHIVE_BYTES: Final = MAX_TOTAL_BYTES + 16 * 1024 * 1024
MAX_COMPRESSION_RATIO: Final = 200
_FIXED_ZIP_TIME: Final = (1980, 1, 1, 0, 0, 0)


def _package_version() -> str:
    try:
        return version("true-false-processor")
    except PackageNotFoundError:
        return "0.7.0"


def _sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest().upper()


def _canonical_json(document: dict[str, Any]) -> bytes:
    return (json.dumps(document, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _safe_backup_id(workspace_id: str, created_at: str) -> str:
    rendered_time = "".join(character for character in created_at.casefold() if character.isalnum())
    rendered_workspace = "".join(
        character if character.isalnum() else "_" for character in workspace_id.casefold()
    ).strip("_")
    return f"backup_{rendered_time}_{rendered_workspace}"[:128].rstrip("_")


def _safe_member_name(name: str) -> bool:
    if not name or "\\" in name or ":" in name:
        return False
    lowered = name.casefold()
    if any(token in lowered for token in ("%2f", "%5c", "%2e")):
        return False
    path = PurePosixPath(name)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        return False
    if name in {
        WORKSPACE_FILENAME,
        RESPONSES_FILENAME,
        FOLLOW_THROUGH_FILENAME,
        BACKUP_MANIFEST_FILENAME,
    }:
        return True
    return len(path.parts) == 2 and path.parts[0] == "snapshots" and name.endswith(".json")


def _member_mode(info: zipfile.ZipInfo) -> int:
    return (info.external_attr >> 16) & 0xFFFF


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    return stat.S_ISLNK(_member_mode(info))


def _is_regular_file(info: zipfile.ZipInfo) -> bool:
    mode = _member_mode(info)
    # ZIP creators commonly omit the POSIX file-type bits. Treat that form as
    # a regular file, while rejecting every explicit non-regular type.
    return stat.S_IFMT(mode) in {0, stat.S_IFREG}


def _zip_info(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=_FIXED_ZIP_TIME)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | 0o600) << 16
    return info


def _write_zip_member(archive: zipfile.ZipFile, name: str, content: bytes) -> None:
    archive.writestr(_zip_info(name), content)


def _atomic_write_file(destination: Path, writer: Any, *, overwrite: bool) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        mode="w+b",
        prefix=f".{destination.name}.",
        suffix=".tmp",
        dir=destination.parent,
        delete=False,
    )
    temporary = Path(handle.name)
    try:
        with handle:
            writer(handle)
            handle.flush()
            os.fsync(handle.fileno())
        if overwrite:
            os.replace(temporary, destination)
        else:
            # Hard-linking a fully synchronized sibling is an atomic exclusive
            # create. It prevents a file created after the caller's collision
            # check from being silently replaced.
            os.link(temporary, destination)
            temporary.unlink()
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _raise_rename_error(destination: Path) -> None:
    error_number = ctypes.get_errno()
    if error_number in {errno.EEXIST, errno.ENOTEMPTY}:
        raise FileExistsError(
            error_number,
            os.strerror(error_number),
            str(destination),
        )
    raise OSError(error_number, os.strerror(error_number), str(destination))


def _atomic_publish_directory(source: Path, destination: Path) -> None:
    """Atomically rename a completed directory without replacing any destination."""

    if os.name == "nt":
        # Windows rename is atomic on one volume and refuses an existing target.
        os.rename(source, destination)
        return

    library = cast(Any, ctypes.CDLL(None, use_errno=True))
    source_bytes = os.fsencode(source)
    destination_bytes = os.fsencode(destination)
    if sys.platform.startswith("linux"):
        try:
            rename = library.renameat2
        except AttributeError as exc:
            raise OSError(
                errno.ENOTSUP,
                "atomic no-replace directory rename is unavailable",
                str(destination),
            ) from exc
        rename.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_uint,
        ]
        rename.restype = ctypes.c_int
        at_fdcwd = -100
        rename_noreplace = 1
        if (
            rename(
                at_fdcwd,
                source_bytes,
                at_fdcwd,
                destination_bytes,
                rename_noreplace,
            )
            != 0
        ):
            _raise_rename_error(destination)
        return
    if sys.platform == "darwin":
        try:
            rename = library.renamex_np
        except AttributeError as exc:
            raise OSError(
                errno.ENOTSUP,
                "atomic no-replace directory rename is unavailable",
                str(destination),
            ) from exc
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
        rename_exclusive = 0x00000004
        if rename(source_bytes, destination_bytes, rename_exclusive) != 0:
            _raise_rename_error(destination)
        return
    raise OSError(
        errno.ENOTSUP,
        "atomic no-replace directory rename is unavailable",
        str(destination),
    )


@dataclass(frozen=True)
class BackupMember:
    path: str
    size: int
    sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {"path": self.path, "size": self.size, "sha256": self.sha256}


@dataclass(frozen=True)
class BackupInspection:
    path: Path
    archive_sha256: str
    archive_size: int
    manifest: dict[str, Any]
    workspace_revision: int
    responses_revision: int
    snapshot_count: int
    follow_through_revision: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "archive_sha256": self.archive_sha256,
            "archive_size": self.archive_size,
            "manifest": self.manifest,
            "workspace_revision": self.workspace_revision,
            "responses_revision": self.responses_revision,
            "follow_through_revision": self.follow_through_revision,
            "snapshot_count": self.snapshot_count,
        }


def _json_object(content: bytes, *, label: str) -> dict[str, Any]:
    try:
        raw = json.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SchemaError(f"{label} is not valid UTF-8 JSON") from exc
    if not isinstance(raw, dict):
        raise SchemaError(f"{label} must contain an object")
    return raw


def _owned_file_bytes(path: Path, *, label: str) -> bytes:
    if path.is_symlink():
        raise SchemaError(f"{label} must not be a symbolic link")
    if not path.is_file():
        raise FileNotFoundError(path)
    return path.read_bytes()


def _workspace_members(store: WorkspaceStore) -> dict[str, bytes]:
    workspace_bytes = _owned_file_bytes(store.workspace_path, label=WORKSPACE_FILENAME)
    workspace = parse_workspace(_json_object(workspace_bytes, label=WORKSPACE_FILENAME))
    responses_bytes = _owned_file_bytes(store.responses_path, label=RESPONSES_FILENAME)
    responses = parse_workspace_responses(
        _json_object(responses_bytes, label=RESPONSES_FILENAME),
        workspace,
    )
    members = {
        WORKSPACE_FILENAME: workspace_bytes,
        RESPONSES_FILENAME: responses_bytes,
    }
    snapshots_directory = store.directory / "snapshots"
    snapshots: dict[str, WorkspaceSnapshot] = {}
    if snapshots_directory.exists():
        if snapshots_directory.is_symlink() or not snapshots_directory.is_dir():
            raise SchemaError("workspace snapshots path must be a regular directory")
        for path in sorted(snapshots_directory.glob("*.json")):
            member_name = f"snapshots/{path.name}"
            snapshot_bytes = _owned_file_bytes(path, label=member_name)
            snapshot = parse_workspace_snapshot(_json_object(snapshot_bytes, label=member_name))
            if snapshot.snapshot_id in snapshots:
                raise SchemaError(
                    f"workspace snapshots contain duplicate embedded snapshot_id: "
                    f"{snapshot.snapshot_id}"
                )
            validate_workspace_snapshot_context(
                snapshot,
                workspace,
                responses,
                storage_name=member_name,
                storage_prefix="snapshots/",
            )
            snapshots[snapshot.snapshot_id] = snapshot
            members[member_name] = snapshot_bytes

    follow_path = store.directory / FOLLOW_THROUGH_FILENAME
    if follow_path.exists():
        follow_bytes = _owned_file_bytes(follow_path, label=FOLLOW_THROUGH_FILENAME)
        parse_workspace_follow_through(
            _json_object(follow_bytes, label=FOLLOW_THROUGH_FILENAME),
            workspace,
            responses=responses,
            snapshots_by_id=snapshots,
        )
        # Preserve the exact validated on-disk bytes rather than reserializing.
        members[FOLLOW_THROUGH_FILENAME] = follow_bytes
    return members


def create_workspace_backup(
    store: WorkspaceStore,
    output_path: str | Path,
    *,
    created_at: str | None = None,
    source_package_version: str | None = None,
    overwrite: bool = False,
) -> BackupInspection:
    destination = Path(output_path)
    if destination.exists() and not overwrite:
        raise FileExistsError(f"refusing to overwrite backup: {destination}")
    moment = created_at or utc_now()
    members = _workspace_members(store)
    workspace_document = json.loads(members[WORKSPACE_FILENAME])
    backup_members = tuple(
        BackupMember(path=name, size=len(content), sha256=_sha256_bytes(content))
        for name, content in sorted(members.items())
    )
    manifest = {
        "schema_version": WORKSPACE_BACKUP_MANIFEST_SCHEMA_VERSION,
        "backup_id": _safe_backup_id(str(workspace_document["id"]), moment),
        "source_package_version": source_package_version or _package_version(),
        "workspace_id": workspace_document["id"],
        "created_at": moment,
        "snapshot_count": sum(name.startswith("snapshots/") for name in members),
        "members": [item.to_dict() for item in backup_members],
    }
    validate_workspace_backup_manifest_document(manifest)
    manifest_bytes = _canonical_json(manifest)

    def writer(handle: Any) -> None:
        with zipfile.ZipFile(handle, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
            _write_zip_member(archive, BACKUP_MANIFEST_FILENAME, manifest_bytes)
            for name, content in sorted(members.items()):
                _write_zip_member(archive, name, content)

    _atomic_write_file(destination, writer, overwrite=overwrite)
    return inspect_workspace_backup(destination)


def _read_archive_members(
    path: Path,
) -> tuple[dict[str, bytes], dict[str, Any], str, int]:
    if not path.is_file():
        raise FileNotFoundError(path)
    declared_archive_size = path.stat().st_size
    if declared_archive_size > MAX_ARCHIVE_BYTES:
        raise SchemaError("workspace backup archive is outside the supported size limit")
    archive_bytes = path.read_bytes()
    archive_size = len(archive_bytes)
    if archive_size > MAX_ARCHIVE_BYTES:
        raise SchemaError("workspace backup archive is outside the supported size limit")

    try:
        with zipfile.ZipFile(io.BytesIO(archive_bytes), mode="r") as archive:
            infos = archive.infolist()
            if not infos or len(infos) > MAX_BACKUP_MEMBERS:
                raise SchemaError("workspace backup member count is outside the supported limit")
            names = [info.filename for info in infos]
            if len(names) != len(set(names)):
                raise SchemaError("workspace backup contains duplicate member names")
            total_size = 0
            for info in infos:
                if info.is_dir() or not _safe_member_name(info.filename):
                    raise SchemaError(
                        f"workspace backup contains an unsafe member: {info.filename}"
                    )
                if info.flag_bits & 0x1:
                    raise SchemaError(
                        f"workspace backup contains an encrypted member: {info.filename}"
                    )
                if _is_symlink(info):
                    raise SchemaError(f"workspace backup contains a symbolic link: {info.filename}")
                if not _is_regular_file(info):
                    raise SchemaError(
                        f"workspace backup member is not a regular file: {info.filename}"
                    )
                if info.file_size > MAX_MEMBER_BYTES:
                    raise SchemaError(f"workspace backup member is too large: {info.filename}")
                total_size += info.file_size
                if total_size > MAX_TOTAL_BYTES:
                    raise SchemaError("workspace backup exceeds the total uncompressed-size limit")
                compressed = max(info.compress_size, 1)
                if info.file_size / compressed > MAX_COMPRESSION_RATIO:
                    raise SchemaError(
                        f"workspace backup member has an unsafe compression ratio: {info.filename}"
                    )
            if BACKUP_MANIFEST_FILENAME not in names:
                raise SchemaError("workspace backup is missing manifest.json")

            content: dict[str, bytes] = {}
            for info in infos:
                with archive.open(info, mode="r") as handle:
                    member = handle.read(info.file_size + 1)
                    trailing = handle.read(1)
                if len(member) != info.file_size or trailing:
                    raise SchemaError(
                        f"workspace backup member size metadata is invalid: {info.filename}"
                    )
                content[info.filename] = member
    except SchemaError:
        raise
    except (EOFError, NotImplementedError, RuntimeError, zipfile.BadZipFile) as exc:
        raise SchemaError("workspace backup is not a supported valid ZIP archive") from exc

    manifest_raw = _json_object(
        content[BACKUP_MANIFEST_FILENAME],
        label="workspace backup manifest",
    )
    validate_workspace_backup_manifest_document(manifest_raw)
    return content, manifest_raw, _sha256_bytes(archive_bytes), archive_size


def _inspect_loaded_archive(
    source: Path,
    content: dict[str, bytes],
    manifest: dict[str, Any],
    *,
    archive_sha256: str,
    archive_size: int,
) -> BackupInspection:
    archive_members = set(content) - {BACKUP_MANIFEST_FILENAME}
    manifest_paths = [str(item["path"]) for item in manifest["members"]]
    if len(manifest_paths) != len(set(manifest_paths)):
        raise SchemaError("workspace backup manifest contains duplicate member paths")
    manifest_members = {str(item["path"]): item for item in manifest["members"]}
    if archive_members != set(manifest_members):
        raise SchemaError("workspace backup manifest member list does not match the archive")
    for name, record in manifest_members.items():
        member = content[name]
        if len(member) != int(record["size"]):
            raise SchemaError(f"workspace backup size mismatch for {name}")
        if _sha256_bytes(member) != record["sha256"]:
            raise SchemaError(f"workspace backup hash mismatch for {name}")
    if {WORKSPACE_FILENAME, RESPONSES_FILENAME} - archive_members:
        raise SchemaError("workspace backup must contain workspace.json and responses.json")

    workspace = parse_workspace(
        _json_object(content[WORKSPACE_FILENAME], label="workspace backup workspace.json")
    )
    responses = parse_workspace_responses(
        _json_object(content[RESPONSES_FILENAME], label="workspace backup responses.json"),
        workspace,
    )
    if manifest["workspace_id"] != workspace.id:
        raise SchemaError("workspace backup manifest workspace_id does not match workspace.json")

    snapshot_names = sorted(name for name in archive_members if name.startswith("snapshots/"))
    if len(snapshot_names) != int(manifest["snapshot_count"]):
        raise SchemaError("workspace backup snapshot_count does not match archive members")
    snapshots: dict[str, WorkspaceSnapshot] = {}
    for name in snapshot_names:
        snapshot = parse_workspace_snapshot(
            _json_object(content[name], label=f"workspace backup snapshot {name}")
        )
        if snapshot.snapshot_id in snapshots:
            raise SchemaError(
                f"workspace backup contains duplicate embedded snapshot_id: {snapshot.snapshot_id}"
            )
        validate_workspace_snapshot_context(
            snapshot,
            workspace,
            responses,
            storage_name=name,
            storage_prefix="snapshots/",
        )
        snapshots[snapshot.snapshot_id] = snapshot

    follow_through_revision: int | None = None
    if FOLLOW_THROUGH_FILENAME in archive_members:
        follow = parse_workspace_follow_through(
            _json_object(
                content[FOLLOW_THROUGH_FILENAME],
                label="workspace backup follow-through data",
            ),
            workspace,
            responses=responses,
            snapshots_by_id=snapshots,
        )
        follow_through_revision = follow.revision

    return BackupInspection(
        path=source.resolve(),
        archive_sha256=archive_sha256,
        archive_size=archive_size,
        manifest=manifest,
        workspace_revision=workspace.revision,
        responses_revision=responses.revision,
        follow_through_revision=follow_through_revision,
        snapshot_count=len(snapshot_names),
    )


def inspect_workspace_backup(path: str | Path) -> BackupInspection:
    source = Path(path)
    content, manifest, archive_sha256, archive_size = _read_archive_members(source)
    return _inspect_loaded_archive(
        source,
        content,
        manifest,
        archive_sha256=archive_sha256,
        archive_size=archive_size,
    )


def restore_workspace_backup(
    backup_path: str | Path,
    destination_directory: str | Path,
) -> WorkspaceStore:
    source = Path(backup_path)
    content, manifest, archive_sha256, archive_size = _read_archive_members(source)
    inspection = _inspect_loaded_archive(
        source,
        content,
        manifest,
        archive_sha256=archive_sha256,
        archive_size=archive_size,
    )
    destination = Path(destination_directory)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"restore destination already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(
        tempfile.mkdtemp(prefix=f".{destination.name}.", suffix=".restore", dir=destination.parent)
    )
    try:
        for name, member in sorted(content.items()):
            if name == BACKUP_MANIFEST_FILENAME:
                continue
            target = temporary / PurePosixPath(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as handle:
                handle.write(member)
                handle.flush()
                os.fsync(handle.fileno())
        restored = WorkspaceStore(temporary)
        workspace, _responses = restored.validate()
        FollowThroughStore(restored).validate()
        if workspace.id != inspection.manifest["workspace_id"]:
            raise SchemaError("restored workspace identity does not match the backup manifest")
        try:
            _atomic_publish_directory(temporary, destination)
        except FileExistsError as exc:
            raise FileExistsError(f"restore destination already exists: {destination}") from exc
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return WorkspaceStore(destination)
