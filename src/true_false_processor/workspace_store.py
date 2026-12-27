from __future__ import annotations

import errno
import json
import os
import stat
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

from .io_utils import atomic_create_text, atomic_write_text
from .models import utc_now
from .schema import SchemaError
from .workspace_defaults import default_responses
from .workspace_models import MeaningWorkspace, WorkspaceResponses
from .workspace_validation import (
    load_workspace,
    load_workspace_responses,
    parse_workspace,
    parse_workspace_responses,
)

WORKSPACE_FILENAME = "workspace.json"
RESPONSES_FILENAME = "responses.json"
FOLLOW_THROUGH_FILENAME = "follow-through.json"
OWNED_WORKSPACE_FILES = (
    WORKSPACE_FILENAME,
    RESPONSES_FILENAME,
    FOLLOW_THROUGH_FILENAME,
)
_PATH_LOCKS_GUARD = threading.Lock()
_PATH_LOCKS: dict[str, threading.RLock] = {}


def _path_scoped_lock(path: Path) -> threading.RLock:
    key = os.path.normcase(str(path.resolve()))
    with _PATH_LOCKS_GUARD:
        return _PATH_LOCKS.setdefault(key, threading.RLock())


@contextmanager
def _interprocess_path_lock(path: Path) -> Iterator[None]:
    lock_path = path.with_name(f".{path.name}.lock")
    if lock_path.is_symlink():
        raise OSError(f"lock path may not be a symlink: {lock_path}")
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(lock_path, flags, 0o600)
    with os.fdopen(descriptor, "r+b") as handle:
        lock_stat = os.fstat(handle.fileno())
        if not stat.S_ISREG(lock_stat.st_mode):
            raise OSError(f"lock path is not a regular file: {lock_path}")
        if lock_stat.st_size == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            while True:
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if exc.errno not in {errno.EACCES, errno.EDEADLK}:
                        raise
                    time.sleep(0.01)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl = cast(Any, __import__("fcntl"))

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


class RevisionConflict(RuntimeError):
    """Raised when a caller attempts to overwrite a newer local revision."""


class WorkspaceStore:
    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory)
        self.workspace_path = self.directory / WORKSPACE_FILENAME
        self.responses_path = self.directory / RESPONSES_FILENAME
        self._workspace_lock = _path_scoped_lock(self.workspace_path)
        self._responses_lock = _path_scoped_lock(self.responses_path)

    @staticmethod
    def _render(document: dict[str, object]) -> str:
        return json.dumps(document, indent=2, sort_keys=True) + "\n"

    def initialize(
        self,
        *,
        force: bool = False,
        title: str | None = None,
        profile: str = "standard",
    ) -> tuple[Path, Path]:
        self.directory.mkdir(parents=True, exist_ok=True)
        with self._workspace_lock, self._responses_lock:
            with (
                _interprocess_path_lock(self.workspace_path),
                _interprocess_path_lock(self.responses_path),
            ):
                owned_paths = tuple(self.directory / name for name in OWNED_WORKSPACE_FILES)
                collisions = [path for path in owned_paths if path.exists()]
                if collisions and not force:
                    rendered = ", ".join(str(path) for path in collisions)
                    raise FileExistsError(f"refusing to overwrite workspace files: {rendered}")

                if profile not in {"standard", "minimal"}:
                    raise ValueError("workspace profile must be standard or minimal")
                if profile == "minimal":
                    # Local import keeps the defaults/pack-generator dependency acyclic.
                    from .workspace_packs import minimal_workspace

                    workspace = minimal_workspace()
                else:
                    # Standard initialization is a composition of the packaged core pack,
                    # not a second, dynamically-derived definition source.
                    from .workspace_packs import (
                        apply_pack_install,
                        builtin_pack,
                        minimal_workspace,
                        preview_pack_install,
                    )

                    workspace = minimal_workspace()
                    responses = default_responses(workspace)
                    pack = builtin_pack("core_meaning_workspace")
                    install_preview = preview_pack_install(
                        workspace,
                        responses,
                        pack,
                        source_kind="builtin",
                    )
                    workspace = apply_pack_install(
                        workspace,
                        responses,
                        pack,
                        expected_workspace_revision=workspace.revision,
                        expected_responses_revision=responses.revision,
                        preview_fingerprint=install_preview.fingerprint,
                        source_kind="builtin",
                    ).workspace
                if title and title.strip():
                    workspace = parse_workspace(replace(workspace, title=title.strip()).to_dict())
                responses = default_responses(workspace)
                write_text = atomic_write_text if force else atomic_create_text
                # The initial collision scan gives callers one useful aggregate error,
                # while exclusive creation closes the race between that scan and each
                # individual write. The files remain separate atomic commits rather than
                # one multi-file transaction.
                write_text(self.workspace_path, self._render(workspace.to_dict()))
                write_text(self.responses_path, self._render(responses.to_dict()))
        # Acquire no workspace/response lock while entering the follow-through
        # reservation: follow-through mutations use follow→workspace ordering.
        # These three files remain separate atomic commits rather than one
        # multi-file transaction.
        from .workspace_follow_through_store import FollowThroughStore

        FollowThroughStore(self).initialize(
            force=force,
            updated_at=workspace.updated_at,
        )
        return self.workspace_path, self.responses_path

    def load(self) -> tuple[MeaningWorkspace, WorkspaceResponses]:
        with self._workspace_lock, self._responses_lock:
            workspace = load_workspace(self.workspace_path)
            responses = load_workspace_responses(self.responses_path, workspace)
            return workspace, responses

    @contextmanager
    def _mutation_reservation(self) -> Iterator[tuple[MeaningWorkspace, WorkspaceResponses]]:
        """Internal W→R reservation; callers must already respect global F→W→R order."""

        with self._workspace_lock, self._responses_lock:
            with (
                _interprocess_path_lock(self.workspace_path),
                _interprocess_path_lock(self.responses_path),
            ):
                workspace, responses = self.load()
                yield workspace, responses

    def _save_workspace_reserved(
        self,
        workspace: MeaningWorkspace,
        *,
        expected_revision: int,
    ) -> MeaningWorkspace:
        current = load_workspace(self.workspace_path)
        if current.revision != expected_revision:
            raise RevisionConflict(
                f"workspace revision conflict: expected {expected_revision}, "
                f"found {current.revision}"
            )
        if workspace.id != current.id:
            raise SchemaError("workspace identity cannot change during an in-place save")
        candidate = replace(
            workspace,
            revision=current.revision + 1,
            created_at=current.created_at,
            updated_at=utc_now(),
        )
        validated = parse_workspace(candidate.to_dict())
        atomic_write_text(self.workspace_path, self._render(validated.to_dict()))
        return validated

    def save_workspace(
        self,
        workspace: MeaningWorkspace,
        *,
        expected_revision: int,
    ) -> MeaningWorkspace:
        with self._workspace_lock:
            with _interprocess_path_lock(self.workspace_path):
                return self._save_workspace_reserved(
                    workspace,
                    expected_revision=expected_revision,
                )

    def save_responses(
        self,
        responses: WorkspaceResponses,
        *,
        expected_revision: int,
    ) -> WorkspaceResponses:
        with self._workspace_lock, self._responses_lock:
            # Response validation is workspace-contextual. Reserve that context
            # before the response CAS so another process cannot change definitions
            # between the reload and response publication.
            with (
                _interprocess_path_lock(self.workspace_path),
                _interprocess_path_lock(self.responses_path),
            ):
                return self._save_responses_reserved(
                    responses,
                    expected_revision=expected_revision,
                )

    def _save_responses_reserved(
        self,
        responses: WorkspaceResponses,
        *,
        expected_revision: int,
    ) -> WorkspaceResponses:
        workspace = load_workspace(self.workspace_path)
        current = load_workspace_responses(self.responses_path, workspace)
        if current.revision != expected_revision:
            raise RevisionConflict(
                f"responses revision conflict: expected {expected_revision}, "
                f"found {current.revision}"
            )
        known_question_ids = {question.id for question in workspace.questions}
        unknown = sorted(set(responses.values) - known_question_ids)
        if unknown:
            raise SchemaError("responses contain unknown question ids: " + ", ".join(unknown))
        candidate = replace(
            responses,
            workspace_id=workspace.id,
            workspace_revision=workspace.revision,
            revision=current.revision + 1,
            updated_at=utc_now(),
            values=dict(responses.values),
        )
        validated = parse_workspace_responses(candidate.to_dict(), workspace)
        atomic_write_text(self.responses_path, self._render(validated.to_dict()))
        return validated

    def align_responses(self) -> WorkspaceResponses:
        with self._workspace_lock, self._responses_lock:
            workspace, responses = self.load()
            if responses.workspace_revision == workspace.revision:
                return responses
            candidate = replace(responses, workspace_revision=workspace.revision)
            return self.save_responses(candidate, expected_revision=responses.revision)

    def validate(self) -> tuple[MeaningWorkspace, WorkspaceResponses]:
        return self.load()
