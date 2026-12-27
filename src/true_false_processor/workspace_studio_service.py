from __future__ import annotations

import hashlib
from typing import Any

from .workspace_follow_through_store import FollowThroughStore
from .workspace_snapshots import WorkspaceSnapshot, list_workspace_snapshots
from .workspace_store import WorkspaceStore
from .workspace_studio import (
    StudioApplyResult,
    StudioAuditReport,
    StudioOperation,
    StudioPreview,
    apply_studio_operation,
    audit_studio_workspace,
    preview_studio_operation,
)


class WorkspaceStudioService:
    """Persistence-aware coordinator for explicit Studio definition mutations.

    The pure Studio module owns deterministic candidate construction. This service
    owns the workspace compare-and-swap boundary and aligns the response and
    follow-through workspace revisions after a successful definition commit.
    """

    def __init__(self, store: WorkspaceStore) -> None:
        self.store = store

    def audit(self) -> StudioAuditReport:
        workspace, _responses = self.store.load()
        return audit_studio_workspace(workspace)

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

    def preview(self, operation: StudioOperation) -> StudioPreview:
        follow_store = FollowThroughStore(self.store)
        with follow_store._read_reservation() as (follow_through, workspace, responses):
            return preview_studio_operation(
                workspace,
                responses,
                operation,
                follow_through=follow_through,
                snapshots=self._snapshot_bindings(workspace, responses),
            )

    def apply(
        self,
        operation: StudioOperation,
        *,
        expected_revision: int,
        preview_fingerprint: str,
    ) -> StudioApplyResult:
        follow_store = FollowThroughStore(self.store)
        if follow_store.path.exists():
            with follow_store._read_reservation() as (
                _follow_through,
                workspace,
                responses,
            ):
                result = apply_studio_operation(
                    workspace,
                    responses,
                    operation,
                    expected_revision=expected_revision,
                    preview_fingerprint=preview_fingerprint,
                    follow_through=_follow_through,
                    snapshots=self._snapshot_bindings(workspace, responses),
                )
                saved = self.store._save_workspace_reserved(
                    result.workspace,
                    expected_revision=expected_revision,
                )
        else:
            with self.store._mutation_reservation() as (workspace, responses):
                result = apply_studio_operation(
                    workspace,
                    responses,
                    operation,
                    expected_revision=expected_revision,
                    preview_fingerprint=preview_fingerprint,
                    snapshots=self._snapshot_bindings(workspace, responses),
                )
                saved = self.store._save_workspace_reserved(
                    result.workspace,
                    expected_revision=expected_revision,
                )

        self.store.align_responses()
        if follow_store.path.exists():
            follow_store.align_workspace_revision()
        return StudioApplyResult(workspace=saved, preview=result.preview)

    def state(self) -> dict[str, Any]:
        workspace, responses = self.store.load()
        audit = audit_studio_workspace(workspace)
        return {
            "workspace_revision": workspace.revision,
            "responses_revision": responses.revision,
            "workspace": workspace.to_dict(),
            "studio_audit": audit.to_dict(),
            "studio_boundaries": {
                "drafts_persist_automatically": False,
                "psychometric_validation": False,
                "scientific_validity": False,
                "population_norms": False,
                "automatic_scoring_generation": False,
            },
        }
