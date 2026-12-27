from __future__ import annotations

import hashlib
import json
import re
import stat
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, cast

import yaml

from .truth_models import RepositoryIdentity, TruthLedger, TruthProjectionTarget, TruthScopeKind
from .truth_projection import build_truth_projection, render_truth_projection_yaml
from .truth_resolution import resolve_truths
from .truth_store import (
    _interprocess_lock,
    _thread_lock,
    atomic_replace_bytes,
    canonical_truth_json,
)
from .truth_validation import parse_truth_json_object

TRUTH_BINDINGS_FILENAME: Final = "truth-bindings.local.json"
TRUTH_PROJECTION_FILENAME: Final = ".truth"
TRUTH_BINDINGS_SCHEMA: Final = "nobodyworld.truth/bindings-local-v1"
MAX_BINDINGS = 1000


class TruthBindingError(ValueError):
    """A path-free local binding or materialization error."""


@dataclass(frozen=True)
class GitRepositoryContext:
    repository_root: Path
    git_common_dir: Path
    git_dir: Path
    branch_ref: str | None
    detached_commit: str | None
    repository: RepositoryIdentity | None
    stable_id: str
    git_common_dir_hash: str


_SCP_REMOTE = re.compile(r"^(?:(?P<user>[^@/\s]+)@)?(?P<host>[^:/\s]+):(?P<path>.+)$")


def _normalize_hostname(value: str, port: int | None = None) -> str:
    hostname = value.strip().casefold().rstrip(".")
    return f"{hostname}:{port}" if port is not None else hostname


def _remote_identity(remote: str) -> RepositoryIdentity | None:
    value = remote.strip()
    if not value or value.casefold().startswith("file:"):
        return None
    host = ""
    path = ""
    match = _SCP_REMOTE.fullmatch(value)
    if match is not None and "://" not in value:
        if match.group("user") not in {None, "git"}:
            return None
        host, path = match.group("host"), match.group("path")
    else:
        from urllib.parse import urlsplit

        try:
            parsed = urlsplit(value)
        except ValueError:
            return None
        if not parsed.scheme or parsed.password:
            return None
        if parsed.username and not (parsed.scheme.casefold() == "ssh" and parsed.username == "git"):
            return None
        try:
            port = parsed.port
        except ValueError:
            return None
        host, path = _normalize_hostname(parsed.hostname or "", port), parsed.path
    parts = [part for part in path.replace("\\", "/").strip("/").split("/") if part]
    if len(parts) < 2 or not host:
        return None
    full_name = "/".join(parts[-2:])
    if full_name.casefold().endswith(".git"):
        full_name = full_name[:-4]
    hostname = _normalize_hostname(host)
    provider = "github" if hostname == "github.com" else "git"
    return RepositoryIdentity(provider, full_name, hostname=hostname)


def inspect_repository_context(repository: Path) -> GitRepositoryContext:
    root_text = _safe_git(repository, "rev-parse", "--show-toplevel")
    common_text = _safe_git(repository, "rev-parse", "--git-common-dir")
    git_dir_text = _safe_git(repository, "rev-parse", "--git-dir")
    if root_text is None or common_text is None or git_dir_text is None:
        raise TruthBindingError("truth binding target is not a readable Git worktree")
    root = Path(root_text).resolve(strict=True)
    common = Path(common_text)
    if not common.is_absolute():
        common = (root / common).resolve(strict=True)
    else:
        common = common.resolve(strict=True)
    git_dir = Path(git_dir_text)
    if not git_dir.is_absolute():
        git_dir = (root / git_dir).resolve(strict=True)
    else:
        git_dir = git_dir.resolve(strict=True)
    branch_ref, detached = detect_repository_context(root)
    remote = _safe_git(root, "config", "--get", "remote.origin.url")
    identity = _remote_identity(remote) if remote is not None else None
    common_stat = common.stat()
    common_identity = f"{str(common).casefold()}:{common_stat.st_dev}:{common_stat.st_ino}"
    stable_source = (
        f"{identity.provider}:{identity.hostname}:{identity.full_name.casefold()}"
        if identity is not None
        else f"local:{common_identity}"
    )
    stable_id = "sha256:" + hashlib.sha256(stable_source.encode("utf-8")).hexdigest().upper()
    common_source = "git-common-dir:" + common_identity
    common_hash = "sha256:" + hashlib.sha256(common_source.encode("utf-8")).hexdigest().upper()
    return GitRepositoryContext(
        repository_root=root,
        git_common_dir=common,
        git_dir=git_dir,
        branch_ref=branch_ref,
        detached_commit=detached,
        repository=identity,
        stable_id=stable_id,
        git_common_dir_hash=common_hash,
    )


def _identity_location(identity: RepositoryIdentity) -> tuple[str, str, str]:
    hostname = identity.hostname or ("github.com" if identity.provider == "github" else "")
    return identity.provider, hostname.casefold(), identity.full_name.casefold()


def _identity_matches(
    expected: RepositoryIdentity,
    actual: RepositoryIdentity | None,
    *,
    allow_unobserved_repository_id: bool = True,
) -> bool:
    if expected.provider == "local":
        return actual is None or expected.full_name == actual.full_name
    if actual is None:
        return False
    if expected.repository_id is not None and actual.repository_id is not None:
        return str(expected.repository_id) == str(actual.repository_id)
    if (
        expected.repository_id is not None or actual.repository_id is not None
    ) and not allow_unobserved_repository_id:
        return False
    return _identity_location(expected) == _identity_location(actual)


def repository_identities_match(
    expected: RepositoryIdentity,
    actual: RepositoryIdentity | None,
    *,
    allow_unobserved_repository_id: bool = True,
) -> bool:
    return _identity_matches(
        expected,
        actual,
        allow_unobserved_repository_id=allow_unobserved_repository_id,
    )


@dataclass(frozen=True)
class TruthBinding:
    id: str
    project_scope_id: str
    repository_path: Path
    repository: RepositoryIdentity
    repository_stable_id: str | None = None
    git_common_dir_hash: str | None = None

    def portable_dict(self) -> dict[str, Any]:
        document = {
            "id": self.id,
            "project_scope_id": self.project_scope_id,
            "repository": self.repository.to_dict(),
        }
        if self.repository_stable_id is not None:
            document["repository_stable_id"] = self.repository_stable_id
        if self.git_common_dir_hash is not None:
            document["git_common_dir_hash"] = self.git_common_dir_hash
        return document


@dataclass(frozen=True)
class TruthWorkingCopyInspection:
    binding_id: str
    binding_revision: int
    stored_materialized_ledger_revision: int | None
    stored_projection_hash: str | None
    stored_file_sha256: str | None
    actual_file_sha256: str | None
    file_missing: bool
    repository: RepositoryIdentity | None
    repository_stable_id: str | None
    branch_ref: str | None
    detached_commit: str | None
    pending_proposal_id: str | None
    diff_fingerprint: str | None
    reconciliation_status: str
    status: str
    error_code: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "binding_id": self.binding_id,
            "binding_revision": self.binding_revision,
            "stored_materialized_ledger_revision": self.stored_materialized_ledger_revision,
            "stored_projection_hash": self.stored_projection_hash,
            "stored_file_sha256": self.stored_file_sha256,
            "actual_file_sha256": self.actual_file_sha256,
            "file_missing": self.file_missing,
            "repository": self.repository.to_dict() if self.repository is not None else None,
            "repository_stable_id": self.repository_stable_id,
            "branch_ref": self.branch_ref,
            "detached_commit": self.detached_commit,
            "pending_proposal_id": self.pending_proposal_id,
            "diff_fingerprint": self.diff_fingerprint,
            "reconciliation_status": self.reconciliation_status,
            "status": self.status,
            "error_code": self.error_code,
        }


@dataclass(frozen=True)
class MaterializationResult:
    binding_id: str
    target_scope_id: str
    projection_hash: str
    ledger_revision: int
    status: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "binding_id": self.binding_id,
            "target_scope_id": self.target_scope_id,
            "projection_hash": self.projection_hash,
            "ledger_revision": self.ledger_revision,
            "status": self.status,
        }


def _is_reparse_point(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    attributes = getattr(info, "st_file_attributes", 0)
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return path.is_symlink() or bool(attributes & reparse)


def _assert_no_reparse_escape(root: Path, target: Path) -> None:
    resolved_root = root.resolve(strict=True)
    try:
        relative = target.resolve(strict=False).relative_to(resolved_root)
    except (OSError, ValueError) as exc:
        raise TruthBindingError("truth materialization target escapes the repository") from exc
    current = resolved_root
    if _is_reparse_point(current):
        raise TruthBindingError("truth repository root must not be a reparse point")
    for part in relative.parts:
        current = current / part
        if current.exists() and _is_reparse_point(current):
            raise TruthBindingError("truth materialization target contains a reparse point")


def _safe_git(repository: Path, *arguments: str) -> str | None:
    try:
        completed = subprocess.run(
            ["git", "-C", str(repository), *arguments],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="strict",
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout.strip() or None


def detect_repository_context(repository: Path) -> tuple[str | None, str | None]:
    """Return a full local branch ref or detached commit without changing Git."""
    branch = _safe_git(repository, "symbolic-ref", "--quiet", "HEAD")
    if branch is not None and branch.startswith("refs/heads/"):
        return branch, None
    commit = _safe_git(repository, "rev-parse", "--verify", "HEAD")
    if commit is not None and len(commit) in {40, 64}:
        return None, commit
    return None, None


class TruthBindingStore:
    """Machine-local paths and materialization state, never portable ledger data."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.lock_path = self.path.with_suffix(self.path.suffix + ".lock")

    @contextmanager
    def locked(self) -> Iterator[None]:
        lock = _thread_lock(self.lock_path)
        with lock, _interprocess_lock(self.lock_path):
            yield

    def _empty(self, ledger_id: str) -> dict[str, Any]:
        return {
            "schema": TRUTH_BINDINGS_SCHEMA,
            "ledger_id": ledger_id,
            "revision": 1,
            "bindings": [],
            "materialized": {},
            "reconciliation": {},
        }

    def load_document(self, *, ledger_id: str) -> dict[str, Any]:
        if not self.path.exists():
            return self._empty(ledger_id)
        if self.path.is_symlink():
            raise TruthBindingError("truth binding file must not be a symbolic link")
        document = parse_truth_json_object(self.path.read_bytes(), label="truth bindings")
        allowed = {
            "schema",
            "ledger_id",
            "revision",
            "bindings",
            "materialized",
            "reconciliation",
        }
        if set(document) - allowed or not {
            "schema",
            "ledger_id",
            "revision",
            "bindings",
            "materialized",
        }.issubset(document):
            raise TruthBindingError("truth bindings contain unsupported fields")
        document.setdefault("reconciliation", {})
        if document["schema"] != TRUTH_BINDINGS_SCHEMA or document["ledger_id"] != ledger_id:
            raise TruthBindingError("truth binding identity does not match the ledger")
        if (
            not isinstance(document["revision"], int)
            or isinstance(document["revision"], bool)
            or document["revision"] < 1
        ):
            raise TruthBindingError("truth binding revision is invalid")
        bindings = document["bindings"]
        if not isinstance(bindings, list) or len(bindings) > MAX_BINDINGS:
            raise TruthBindingError("truth binding list is invalid")
        if not isinstance(document["materialized"], dict):
            raise TruthBindingError("truth materialization state is invalid")
        if not isinstance(document["reconciliation"], dict):
            raise TruthBindingError("truth reconciliation state is invalid")
        return document

    def save_document(self, document: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_replace_bytes(self.path, canonical_truth_json(document))

    def bindings(self, *, ledger_id: str) -> tuple[TruthBinding, ...]:
        document = self.load_document(ledger_id=ledger_id)
        result: list[TruthBinding] = []
        seen: set[str] = set()
        for raw in document["bindings"]:
            if (
                not isinstance(raw, dict)
                or set(raw)
                - {
                    "id",
                    "project_scope_id",
                    "repository_path",
                    "repository",
                    "repository_stable_id",
                    "git_common_dir_hash",
                }
                or not {"id", "project_scope_id", "repository_path", "repository"}.issubset(raw)
            ):
                raise TruthBindingError("truth binding record is invalid")
            binding_id = raw.get("id")
            if not isinstance(binding_id, str) or not binding_id or binding_id in seen:
                raise TruthBindingError("truth binding ID is invalid")
            seen.add(binding_id)
            repository = raw.get("repository")
            if not isinstance(repository, dict):
                raise TruthBindingError("truth binding repository identity is invalid")
            result.append(
                TruthBinding(
                    id=binding_id,
                    project_scope_id=str(raw["project_scope_id"]),
                    repository_path=Path(str(raw["repository_path"])),
                    repository=RepositoryIdentity(
                        provider=str(repository.get("provider", "local")),
                        full_name=str(repository.get("full_name", "local/repository")),
                        repository_id=cast(str | int | None, repository.get("repository_id")),
                        hostname=(
                            str(repository["hostname"])
                            if repository.get("hostname") is not None
                            else None
                        ),
                    ),
                    repository_stable_id=(
                        str(raw["repository_stable_id"])
                        if raw.get("repository_stable_id") is not None
                        else None
                    ),
                    git_common_dir_hash=(
                        str(raw["git_common_dir_hash"])
                        if raw.get("git_common_dir_hash") is not None
                        else None
                    ),
                )
            )
        return tuple(result)

    def add(self, ledger: TruthLedger, binding: TruthBinding) -> None:
        with self.locked():
            document = self.load_document(ledger_id=ledger.id)
            if any(item.get("id") == binding.id for item in document["bindings"]):
                raise TruthBindingError("truth binding already exists")
            project = next(
                (scope for scope in ledger.scopes if scope.id == binding.project_scope_id), None
            )
            if project is None or project.kind is not TruthScopeKind.PROJECT or project.archived:
                raise TruthBindingError("truth binding project scope is unavailable")
            if project.repository is not None and not _identity_matches(
                project.repository,
                binding.repository,
                allow_unobserved_repository_id=False,
            ):
                raise TruthBindingError("truth binding repository identity requires rebinding")
            root = binding.repository_path.resolve(strict=True)
            if not root.is_dir() or not (root / ".git").exists():
                raise TruthBindingError("truth binding target is not a local Git repository")
            repository_context = inspect_repository_context(root)
            if not _identity_matches(binding.repository, repository_context.repository):
                raise TruthBindingError("truth binding repository identity requires rebinding")
            _assert_no_reparse_escape(root, root / TRUTH_PROJECTION_FILENAME)
            document["bindings"].append(
                {
                    **binding.portable_dict(),
                    "repository_path": str(root),
                    "repository_stable_id": repository_context.stable_id,
                    "git_common_dir_hash": repository_context.git_common_dir_hash,
                }
            )
            document["revision"] += 1
            self.save_document(document)

    def materialization_state(self, *, ledger_id: str, binding_id: str) -> dict[str, Any] | None:
        document = self.load_document(ledger_id=ledger_id)
        state = document["materialized"].get(binding_id)
        return copy_document(state) if isinstance(state, dict) else None

    def record_materialization(
        self,
        *,
        ledger_id: str,
        binding_id: str,
        projection: dict[str, Any],
        file_sha256: str,
        status: str,
    ) -> bool:
        with self.locked():
            document = self.load_document(ledger_id=ledger_id)
            candidate = {
                "ledger_revision": projection["ledger_revision"],
                "projection_hash": projection["projection_hash"],
                "file_sha256": file_sha256,
                "base_projection": copy_document(projection),
                "relative_path": TRUTH_PROJECTION_FILENAME,
                "status": status,
            }
            changed = document["materialized"].get(binding_id) != candidate
            changed = changed or binding_id in document["reconciliation"]
            if not changed:
                return False
            document["materialized"][binding_id] = candidate
            document["reconciliation"].pop(binding_id, None)
            document["revision"] += 1
            self.save_document(document)
            return True

    def record_materialization_failure(
        self,
        *,
        ledger_id: str,
        binding_id: str,
        ledger_revision: int,
        error_code: str,
    ) -> bool:
        with self.locked():
            document = self.load_document(ledger_id=ledger_id)
            previous = document["materialized"].get(binding_id)
            candidate = copy_document(previous) if isinstance(previous, dict) else {}
            candidate.update(
                {
                    "status": "stale_after_commit",
                    "failed_ledger_revision": ledger_revision,
                    "error_code": error_code,
                }
            )
            if previous == candidate:
                return False
            document["materialized"][binding_id] = candidate
            document["revision"] += 1
            self.save_document(document)
            return True

    def reconciliation_state(self, *, ledger_id: str, binding_id: str) -> dict[str, Any] | None:
        document = self.load_document(ledger_id=ledger_id)
        state = document["reconciliation"].get(binding_id)
        return copy_document(state) if isinstance(state, dict) else None

    def record_reconciliation(
        self,
        *,
        ledger_id: str,
        binding_id: str,
        file_sha256: str,
        diff_fingerprint: str,
        pending_proposal_id: str | None,
        status: str,
    ) -> bool:
        with self.locked():
            document = self.load_document(ledger_id=ledger_id)
            candidate = {
                "file_sha256": file_sha256,
                "diff_fingerprint": diff_fingerprint,
                "pending_proposal_id": pending_proposal_id,
                "status": status,
            }
            if document["reconciliation"].get(binding_id) == candidate:
                return False
            document["reconciliation"][binding_id] = candidate
            document["revision"] += 1
            self.save_document(document)
            return True


def copy_document(value: Any) -> Any:
    return json.loads(json.dumps(value, allow_nan=False))


def binding_relevant_state(
    binding_store: TruthBindingStore, *, ledger_id: str, binding_id: str
) -> dict[str, Any]:
    state = binding_store.materialization_state(ledger_id=ledger_id, binding_id=binding_id)
    if state is None:
        return {"binding_id": binding_id, "materialized": None}
    return {
        "binding_id": binding_id,
        "ledger_revision": state.get("ledger_revision"),
        "projection_hash": state.get("projection_hash"),
        "file_sha256": state.get("file_sha256"),
    }


def _target_scope(ledger: TruthLedger, binding: TruthBinding) -> tuple[str, str | None, str | None]:
    branch_ref, detached = detect_repository_context(binding.repository_path)
    if branch_ref is not None:
        branch = next(
            (
                scope
                for scope in ledger.scopes
                if scope.kind is TruthScopeKind.BRANCH
                and scope.parent_id == binding.project_scope_id
                and scope.ref == branch_ref
                and not scope.archived
            ),
            None,
        )
        if branch is not None:
            return branch.id, branch_ref, None
    return binding.project_scope_id, branch_ref, detached


def binding_target_scope(
    ledger: TruthLedger, binding: TruthBinding
) -> tuple[str, str | None, str | None]:
    return _target_scope(ledger, binding)


def inspect_truth_working_copy(
    ledger: TruthLedger,
    binding_store: TruthBindingStore,
    binding: TruthBinding,
) -> TruthWorkingCopyInspection:
    """Inspect one derived projection without writing canonical or local state."""
    document = binding_store.load_document(ledger_id=ledger.id)
    state = binding_store.materialization_state(ledger_id=ledger.id, binding_id=binding.id)
    reconciliation = binding_store.reconciliation_state(ledger_id=ledger.id, binding_id=binding.id)
    stored_revision = (
        int(state["ledger_revision"])
        if isinstance(state, dict) and isinstance(state.get("ledger_revision"), int)
        else None
    )
    stored_projection_hash = (
        str(state["projection_hash"])
        if isinstance(state, dict) and isinstance(state.get("projection_hash"), str)
        else None
    )
    stored_file_hash = (
        str(state["file_sha256"])
        if isinstance(state, dict) and isinstance(state.get("file_sha256"), str)
        else None
    )
    pending_id = (
        str(reconciliation["pending_proposal_id"])
        if isinstance(reconciliation, dict)
        and isinstance(reconciliation.get("pending_proposal_id"), str)
        else None
    )
    diff_fingerprint = (
        str(reconciliation["diff_fingerprint"])
        if isinstance(reconciliation, dict)
        and isinstance(reconciliation.get("diff_fingerprint"), str)
        else None
    )
    reconciliation_status = (
        str(reconciliation.get("status", "not_reconciled"))
        if isinstance(reconciliation, dict)
        else "not_reconciled"
    )
    repository: RepositoryIdentity | None = None
    stable_id: str | None = None
    branch_ref: str | None = None
    detached_commit: str | None = None
    status = "failed"
    error_code: str | None = None
    try:
        context = inspect_repository_context(binding.repository_path)
        repository = context.repository or RepositoryIdentity("local", binding.repository.full_name)
        stable_id = context.stable_id
        branch_ref = context.branch_ref
        detached_commit = context.detached_commit
        if (
            binding.repository_stable_id is None
            or binding.git_common_dir_hash is None
            or binding.repository_stable_id != context.stable_id
            or binding.git_common_dir_hash != context.git_common_dir_hash
            or not _identity_matches(binding.repository, context.repository)
        ):
            status = "repository_rebind_required"
            error_code = "repository_rebind_required"
    except (OSError, ValueError):
        status = "repository_rebind_required"
        error_code = "repository_inspection_failed"

    target = binding.repository_path / TRUTH_PROJECTION_FILENAME
    file_missing = not target.exists()
    actual_hash: str | None = None
    content: bytes | None = None
    if not file_missing:
        try:
            if target.is_symlink() or not target.is_file():
                status = "conflict"
                error_code = "projection_target_invalid"
            else:
                content = target.read_bytes()
                actual_hash = "sha256:" + hashlib.sha256(content).hexdigest().upper()
        except OSError:
            status = "conflict"
            error_code = "projection_read_failed"

    if status not in {"repository_rebind_required", "conflict"}:
        if file_missing:
            status = "missing"
        elif state is None or stored_file_hash is None or stored_projection_hash is None:
            status = "failed"
            error_code = "materialization_state_missing"
        elif actual_hash != stored_file_hash:
            try:
                parsed = yaml.safe_load((content or b"").decode("utf-8"))
                structurally_valid = (
                    isinstance(parsed, dict)
                    and parsed.get("schema") == "nobodyworld.truth/effective-v1"
                    and parsed.get("ledger_id") == ledger.id
                )
            except (UnicodeDecodeError, yaml.YAMLError):
                structurally_valid = False
            if not structurally_valid:
                status = "conflict"
                error_code = "projection_content_invalid"
            else:
                status = "pending_external_change"
        elif pending_id is not None:
            status = "pending_external_change"
        elif (
            (
                isinstance(state, dict)
                and state.get("status") == "stale_after_commit"
                and int(state.get("failed_ledger_revision", ledger.revision)) >= ledger.revision
            )
            or stored_revision is None
            or stored_revision < ledger.revision
        ):
            status = "stale_after_commit"
            error_code = (
                str(state.get("error_code", "projection_revision_stale"))
                if isinstance(state, dict)
                else "projection_revision_stale"
            )
        else:
            status = "current"

    return TruthWorkingCopyInspection(
        binding_id=binding.id,
        binding_revision=int(document["revision"]),
        stored_materialized_ledger_revision=stored_revision,
        stored_projection_hash=stored_projection_hash,
        stored_file_sha256=stored_file_hash,
        actual_file_sha256=actual_hash,
        file_missing=file_missing,
        repository=repository,
        repository_stable_id=stable_id,
        branch_ref=branch_ref,
        detached_commit=detached_commit,
        pending_proposal_id=pending_id,
        diff_fingerprint=diff_fingerprint,
        reconciliation_status=reconciliation_status,
        status=status,
        error_code=error_code,
    )


def materialize_truth_binding(
    ledger: TruthLedger,
    binding_store: TruthBindingStore,
    binding: TruthBinding,
    *,
    expected_current_sha256: str | None = None,
    enforce_expected_current: bool = False,
) -> MaterializationResult:
    persisted = next(
        (item for item in binding_store.bindings(ledger_id=ledger.id) if item.id == binding.id),
        None,
    )
    if persisted is None:
        raise TruthBindingError("truth binding is unavailable")
    binding = persisted
    root = binding.repository_path.resolve(strict=True)
    repository_context = inspect_repository_context(root)
    if not _identity_matches(binding.repository, repository_context.repository):
        raise TruthBindingError("truth binding repository identity requires rebinding")
    if (
        binding.repository_stable_id is None
        or binding.git_common_dir_hash is None
        or binding.repository_stable_id != repository_context.stable_id
        or binding.git_common_dir_hash != repository_context.git_common_dir_hash
    ):
        raise TruthBindingError("truth binding stable identity requires rebinding")
    target_path = root / TRUTH_PROJECTION_FILENAME
    _assert_no_reparse_escape(root, target_path)
    target_scope_id, projection, content = expected_truth_projection(ledger, binding)
    previous = (
        target_path.read_bytes() if target_path.exists() and not target_path.is_symlink() else None
    )
    previous_hash = (
        "sha256:" + hashlib.sha256(previous).hexdigest().upper() if previous is not None else None
    )
    if enforce_expected_current and previous_hash != expected_current_sha256:
        raise TruthBindingError("truth working copy changed before materialization")
    status = "current" if previous == content else "materialized"
    if previous != content:
        atomic_replace_bytes(target_path, content)
    file_hash = "sha256:" + hashlib.sha256(content).hexdigest().upper()
    binding_store.record_materialization(
        ledger_id=ledger.id,
        binding_id=binding.id,
        projection=projection,
        file_sha256=file_hash,
        status=status,
    )
    return MaterializationResult(
        binding_id=binding.id,
        target_scope_id=target_scope_id,
        projection_hash=str(projection["projection_hash"]),
        ledger_revision=ledger.revision,
        status=status,
    )


def expected_truth_projection(
    ledger: TruthLedger, binding: TruthBinding
) -> tuple[str, dict[str, Any], bytes]:
    """Build deterministic projection bytes without writing the working copy."""
    target_scope_id, branch_ref, detached = _target_scope(ledger, binding)
    resolution = resolve_truths(ledger, target_scope_id)
    projection = build_truth_projection(
        ledger,
        resolution,
        TruthProjectionTarget(
            project_scope_id=binding.project_scope_id,
            repository=binding.repository,
            branch_ref=branch_ref,
            detached_commit=detached,
        ),
    )
    content = render_truth_projection_yaml(projection).encode("utf-8")
    return target_scope_id, projection, content


def materialize_all_bindings(
    ledger: TruthLedger, binding_store: TruthBindingStore
) -> tuple[MaterializationResult, ...]:
    return tuple(
        materialize_truth_binding(ledger, binding_store, binding)
        for binding in binding_store.bindings(ledger_id=ledger.id)
    )


@dataclass(frozen=True)
class GitExclusionPreview:
    repository_path: Path
    fingerprint: str
    change_required: bool


@dataclass(frozen=True)
class RepositoryRebindingPreview:
    binding_id: str
    expected_binding_revision: int
    repository: RepositoryIdentity | None
    repository_stable_id: str
    fingerprint: str


def _git_exclusion_path(repository_path: Path) -> Path:
    context = inspect_repository_context(repository_path)
    exclude_text = _safe_git(context.repository_root, "rev-parse", "--git-path", "info/exclude")
    if exclude_text is None:
        raise TruthBindingError("Git exclusion location is unavailable")
    candidate = Path(exclude_text)
    if not candidate.is_absolute():
        candidate = context.repository_root / candidate
    candidate = candidate.absolute()
    for approved in (context.git_common_dir, context.git_dir):
        approved = approved.resolve(strict=True)
        try:
            relative = candidate.relative_to(approved)
        except ValueError:
            continue
        if _is_reparse_point(approved):
            raise TruthBindingError("Git metadata root must not be a reparse point")
        current = approved
        for part in relative.parts:
            current = current / part
            if current.exists() and _is_reparse_point(current):
                raise TruthBindingError("Git exclusion target must not contain a reparse point")
        try:
            candidate.resolve(strict=False).relative_to(approved)
        except (OSError, ValueError) as exc:
            raise TruthBindingError("Git exclusion target escapes approved metadata") from exc
        if candidate.exists() and (not candidate.is_file() or _is_reparse_point(candidate)):
            raise TruthBindingError("Git exclusion target must be a regular file")
        return candidate
    raise TruthBindingError("Git exclusion target escapes approved metadata")


def preview_repository_rebinding(
    binding_store: TruthBindingStore, *, ledger_id: str, binding_id: str
) -> RepositoryRebindingPreview:
    document = binding_store.load_document(ledger_id=ledger_id)
    binding = next(
        (item for item in binding_store.bindings(ledger_id=ledger_id) if item.id == binding_id),
        None,
    )
    if binding is None:
        raise TruthBindingError("truth binding is unavailable")
    context = inspect_repository_context(binding.repository_path)
    detected = context.repository or RepositoryIdentity("local", binding.repository.full_name)
    if detected is not None and _identity_matches(binding.repository, detected):
        detected = RepositoryIdentity(
            detected.provider,
            detected.full_name,
            repository_id=binding.repository.repository_id,
            hostname=detected.hostname,
        )
    payload = {
        "binding_id": binding.id,
        "binding_revision": document["revision"],
        "before": binding.repository.to_dict(),
        "after": detected.to_dict() if detected is not None else None,
        "repository_stable_id": context.stable_id,
    }
    fingerprint = (
        "sha256:"
        + hashlib.sha256(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
        .hexdigest()
        .upper()
    )
    return RepositoryRebindingPreview(
        binding_id=binding.id,
        expected_binding_revision=int(document["revision"]),
        repository=detected,
        repository_stable_id=context.stable_id,
        fingerprint=fingerprint,
    )


def apply_repository_rebinding(
    binding_store: TruthBindingStore,
    *,
    ledger_id: str,
    preview: RepositoryRebindingPreview,
    fingerprint: str,
) -> None:
    current = preview_repository_rebinding(
        binding_store, ledger_id=ledger_id, binding_id=preview.binding_id
    )
    if current != preview or fingerprint != preview.fingerprint:
        raise TruthBindingError("truth repository rebinding preview is stale")
    if preview.repository is None:
        raise TruthBindingError("truth repository rebinding identity is unavailable")
    with binding_store.locked():
        document = binding_store.load_document(ledger_id=ledger_id)
        if document["revision"] != preview.expected_binding_revision:
            raise TruthBindingError("truth repository rebinding preview is stale")
        raw = next(
            (item for item in document["bindings"] if item.get("id") == preview.binding_id),
            None,
        )
        if raw is None:
            raise TruthBindingError("truth binding is unavailable")
        raw["repository"] = preview.repository.to_dict()
        raw["repository_stable_id"] = preview.repository_stable_id
        context = inspect_repository_context(Path(str(raw["repository_path"])))
        raw["git_common_dir_hash"] = context.git_common_dir_hash
        document["revision"] += 1
        binding_store.save_document(document)


def preview_git_exclusion(repository_path: str | Path) -> GitExclusionPreview:
    root = Path(repository_path).resolve(strict=True)
    exclude = _git_exclusion_path(root)
    content = exclude.read_bytes() if exclude.exists() else b""
    lines = content.decode("utf-8", errors="strict").splitlines()
    fingerprint = "sha256:" + hashlib.sha256(content).hexdigest().upper()
    return GitExclusionPreview(root, fingerprint, TRUTH_PROJECTION_FILENAME not in lines)


def apply_git_exclusion(preview: GitExclusionPreview, *, fingerprint: str) -> bool:
    current = preview_git_exclusion(preview.repository_path)
    if current.fingerprint != fingerprint:
        raise TruthBindingError("Git exclusion preview is stale")
    if not current.change_required:
        return False
    exclude = _git_exclusion_path(preview.repository_path)
    exclude.parent.mkdir(parents=True, exist_ok=True)
    content = exclude.read_bytes() if exclude.exists() else b""
    separator = b"" if not content or content.endswith(b"\n") else b"\n"
    atomic_replace_bytes(exclude, content + separator + b".truth\n")
    return True
