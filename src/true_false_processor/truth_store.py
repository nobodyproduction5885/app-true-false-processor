from __future__ import annotations

import json
import os
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, cast

from .schema import SchemaError
from .truth_models import (
    TruthEvent,
    TruthEventKind,
    TruthLedger,
    TruthScope,
    TruthScopeKind,
)
from .truth_validation import compute_truth_event_hash, parse_truth_ledger, parse_truth_ledger_json

TRUTH_LEDGER_FILENAME: Final = "truth-ledger.json"
TRUTH_LOCK_FILENAME: Final = ".truth-ledger.lock"


class TruthRevisionConflict(RuntimeError):
    """Raised when a canonical ledger mutation is based on stale state."""


_LOCKS_GUARD = threading.Lock()
_PATH_LOCKS: dict[Path, threading.RLock] = {}


def canonical_truth_json(document: dict[str, Any]) -> bytes:
    return (
        json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    ).encode("utf-8")


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _thread_lock(path: Path) -> threading.RLock:
    resolved = path.resolve(strict=False)
    with _LOCKS_GUARD:
        return _PATH_LOCKS.setdefault(resolved, threading.RLock())


@contextmanager
def _interprocess_lock(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            posix_lock = cast(Any, fcntl)
            posix_lock.flock(handle.fileno(), posix_lock.LOCK_EX)
            try:
                yield
            finally:
                posix_lock.flock(handle.fileno(), posix_lock.LOCK_UN)


def _ensure_regular_owned_path(path: Path) -> None:
    if path.is_symlink():
        raise SchemaError("truth store owned file must not be a symbolic link")
    if path.exists() and not path.is_file():
        raise SchemaError("truth store owned path must be a regular file")


def atomic_replace_bytes(path: Path, content: bytes) -> None:
    _ensure_regular_owned_path(path)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


class TruthLedgerStore:
    """Own one strict canonical ledger with per-file optimistic commits.

    Lock order is process-local path lock, then interprocess lock file, then
    canonical ledger read/write. Projection and binding files are never locked
    while this canonical lock is held.
    """

    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory)
        self.path = self.directory / TRUTH_LEDGER_FILENAME
        self.lock_path = self.directory / TRUTH_LOCK_FILENAME
        self._lock = _thread_lock(self.path)

    @contextmanager
    def locked(self) -> Iterator[None]:
        with self._lock:
            with _interprocess_lock(self.lock_path):
                yield

    def exists(self) -> bool:
        return self.path.is_file() and not self.path.is_symlink()

    def read_bytes(self) -> bytes:
        _ensure_regular_owned_path(self.path)
        try:
            return self.path.read_bytes()
        except FileNotFoundError as exc:
            raise FileNotFoundError("truth ledger has not been initialized") from exc

    def load(self) -> TruthLedger:
        return parse_truth_ledger_json(self.read_bytes())

    def initialize(self, ledger_id: str, *, occurred_at: str | None = None) -> TruthLedger:
        moment = occurred_at or _utc_now()
        with self.locked():
            if self.path.exists() or self.path.is_symlink():
                raise FileExistsError("truth ledger already exists")
            self.directory.mkdir(parents=True, exist_ok=True)
            event = TruthEvent(
                id="event.init",
                kind=TruthEventKind.LEDGER_INITIALIZED,
                revision=1,
                occurred_at=moment,
                reason="",
            )
            event = replace(event, content_hash=compute_truth_event_hash(event))
            ledger = TruthLedger(
                schema_version="1.0",
                id=ledger_id,
                revision=1,
                created_at=moment,
                updated_at=moment,
                scopes=(
                    TruthScope(
                        id="global",
                        kind=TruthScopeKind.GLOBAL,
                        parent_id=None,
                        title="Global",
                    ),
                ),
                truths=(),
                assignments=(),
                proposals=(),
                events=(event,),
            )
            document = ledger.to_dict()
            parse_truth_ledger(document)
            atomic_replace_bytes(self.path, canonical_truth_json(document))
            return ledger

    def commit(self, candidate: TruthLedger, *, expected_revision: int) -> TruthLedger:
        document = candidate.to_dict()
        validated = parse_truth_ledger(document)
        content = canonical_truth_json(validated.to_dict())
        with self.locked():
            current = self.load()
            if current.revision != expected_revision:
                raise TruthRevisionConflict("truth ledger revision conflict")
            if validated.id != current.id:
                raise TruthRevisionConflict("truth ledger identity conflict")
            if validated.revision != current.revision + 1:
                raise TruthRevisionConflict("truth ledger candidate revision conflict")
            atomic_replace_bytes(self.path, content)
        return validated
