from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from .workspace_backup import (
    BackupInspection,
    create_workspace_backup,
    inspect_workspace_backup,
)
from .workspace_follow_through import WorkspaceFollowThrough
from .workspace_follow_through_store import FollowThroughStore
from .workspace_lifecycle import (
    LifecycleApplyResult,
    LifecycleMutationPreview,
    LifecycleOperation,
    WorkspaceSearchResult,
    apply_lifecycle_operation,
    preview_lifecycle_operation,
    search_workspace,
)
from .workspace_snapshots import WorkspaceSnapshot, list_workspace_snapshots
from .workspace_store import WorkspaceStore
from .workspace_templates import (
    TemplateApplyResult,
    TemplateImportPreview,
    apply_workspace_template,
    clone_workspace_subtree,
    export_workspace_template,
    parse_workspace_template,
    preview_template_import,
)


class WorkspaceLifecycleService:
    """Revision-aware lifecycle, template, search, and backup operations."""

    def __init__(self, store: WorkspaceStore) -> None:
        self.store = store

    def _follow_through(self) -> WorkspaceFollowThrough | None:
        follow_store = FollowThroughStore(self.store)
        return follow_store.load() if follow_store.path.exists() else None

    def _align_follow_through(self) -> None:
        follow_store = FollowThroughStore(self.store)
        if follow_store.path.exists():
            follow_store.align_workspace_revision()

    def _snapshot_bindings(
        self,
        workspace: Any,
        responses: Any,
    ) -> tuple[tuple[WorkspaceSnapshot, str], ...]:
        return tuple(
            (
                snapshot,
                hashlib.sha256(path.read_bytes()).hexdigest().upper(),
            )
            for snapshot, path in list_workspace_snapshots(
                self.store,
                workspace=workspace,
                responses=responses,
            )
        )

    def preview(
        self,
        operation: LifecycleOperation | dict[str, Any],
    ) -> LifecycleMutationPreview:
        follow_store = FollowThroughStore(self.store)
        with follow_store._read_reservation() as (follow_through, workspace, responses):
            return preview_lifecycle_operation(
                workspace,
                responses,
                operation,
                follow_through=follow_through,
                snapshots=self._snapshot_bindings(workspace, responses),
            )

    def apply(
        self,
        operation: LifecycleOperation | dict[str, Any],
        *,
        expected_revision: int,
        preview_fingerprint: str,
    ) -> LifecycleApplyResult:
        follow_store = FollowThroughStore(self.store)
        # Follow-through mutations acquire their lock before reading the workspace.
        # Use the same order here, and retain the follow-through reservation through
        # preview revalidation and the workspace commit so the fingerprint cannot
        # become stale in between those two operations.
        with follow_store._read_reservation() as (follow_through, workspace, responses):
            result = apply_lifecycle_operation(
                workspace,
                responses,
                operation,
                expected_revision=expected_revision,
                preview_fingerprint=preview_fingerprint,
                follow_through=follow_through,
                snapshots=self._snapshot_bindings(workspace, responses),
            )
            saved = self.store._save_workspace_reserved(
                result.workspace,
                expected_revision=expected_revision,
            )
        self.store.align_responses()
        if follow_store.path.exists():
            follow_store.align_workspace_revision()
        return LifecycleApplyResult(
            workspace=saved,
            preview=result.preview,
            clone=result.clone,
        )

    def clone(
        self,
        *,
        node_id: str,
        expected_revision: int,
        parent_id: str | None = None,
        title: str | None = None,
    ) -> TemplateApplyResult:
        workspace, _responses = self.store.load()
        if workspace.revision != expected_revision:
            raise ValueError(
                f"workspace revision conflict: expected {expected_revision}, "
                f"found {workspace.revision}"
            )
        result = clone_workspace_subtree(
            workspace,
            node_id=node_id,
            parent_id=parent_id,
            title=title,
        )
        saved = self.store.save_workspace(
            result.workspace,
            expected_revision=expected_revision,
        )
        self.store.align_responses()
        self._align_follow_through()
        return TemplateApplyResult(
            workspace=saved,
            preview=result.preview,
            root_node_id=result.root_node_id,
        )

    def export_template(
        self,
        *,
        node_id: str,
        title: str | None = None,
        description: str = "",
        author: str = "",
        tags: tuple[str, ...] = (),
        created_at: str | None = None,
        include_archived: bool = False,
    ) -> dict[str, Any]:
        workspace, _responses = self.store.load()
        return export_workspace_template(
            workspace,
            node_id=node_id,
            title=title,
            description=description,
            author=author,
            tags=tags,
            created_at=created_at,
            include_archived=include_archived,
        )

    def preview_template_import(
        self,
        template: dict[str, Any],
        *,
        parent_id: str,
    ) -> TemplateImportPreview:
        workspace, _responses = self.store.load()
        return preview_template_import(
            workspace,
            parse_workspace_template(template),
            parent_id=parent_id,
        )

    def import_template(
        self,
        template: dict[str, Any],
        *,
        parent_id: str,
        expected_revision: int,
        preview_fingerprint: str,
    ) -> TemplateApplyResult:
        workspace, _responses = self.store.load()
        result = apply_workspace_template(
            workspace,
            parse_workspace_template(template),
            parent_id=parent_id,
            expected_revision=expected_revision,
            preview_fingerprint=preview_fingerprint,
        )
        saved = self.store.save_workspace(
            result.workspace,
            expected_revision=expected_revision,
        )
        self.store.align_responses()
        self._align_follow_through()
        return TemplateApplyResult(
            workspace=saved,
            preview=result.preview,
            root_node_id=result.root_node_id,
        )

    def search(
        self,
        **filters: Any,
    ) -> tuple[WorkspaceSearchResult, ...]:
        workspace, responses = self.store.load()
        return search_workspace(
            workspace,
            responses,
            follow_through=self._follow_through(),
            **filters,
        )

    def backup(
        self,
        output_path: str | Path,
        *,
        created_at: str | None = None,
        overwrite: bool = False,
    ) -> BackupInspection:
        return create_workspace_backup(
            self.store,
            output_path,
            created_at=created_at,
            overwrite=overwrite,
        )

    @staticmethod
    def inspect_backup(path: str | Path) -> BackupInspection:
        return inspect_workspace_backup(path)
