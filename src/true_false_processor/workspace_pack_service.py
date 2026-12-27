from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

from .workspace_follow_through_store import FollowThroughStore
from .workspace_pack_io import load_assessment_pack
from .workspace_packs import (
    PackAuditReport,
    PackInstallPreview,
    PackInstallResult,
    apply_pack_install,
    audit_assessment_pack,
    builtin_pack,
    builtin_pack_catalog,
    export_workspace_pack,
    parse_assessment_pack,
    preview_pack_install,
)
from .workspace_store import WorkspaceStore


class WorkspacePackService:
    """Revision-aware local assessment-pack operations."""

    def __init__(self, store: WorkspaceStore) -> None:
        self.store = store

    @staticmethod
    def list_builtin() -> tuple[dict[str, Any], ...]:
        return builtin_pack_catalog()

    @staticmethod
    def builtin(pack_id: str) -> dict[str, Any]:
        return builtin_pack(pack_id)

    @staticmethod
    def resolve(reference: str | Path) -> tuple[dict[str, Any], str]:
        text = str(reference)
        path = Path(text)
        is_explicit_path = path.suffix.casefold() == ".json" or any(
            separator in text for separator in ("/", "\\")
        )
        if is_explicit_path:
            return load_assessment_pack(path), "local"
        try:
            return builtin_pack(text), "builtin"
        except ValueError:
            raise ValueError(
                "PACK must be a known built-in pack ID or an explicit local .json path: " + text
            ) from None

    @staticmethod
    def inspect(pack: dict[str, Any]) -> dict[str, Any]:
        parsed = parse_assessment_pack(pack)
        audit = audit_assessment_pack(parsed)
        return {
            "pack": parsed,
            "audit": audit.to_dict(),
        }

    @staticmethod
    def inspect_path(path: str | Path) -> dict[str, Any]:
        return WorkspacePackService.inspect(load_assessment_pack(path))

    @staticmethod
    def audit(pack: dict[str, Any]) -> PackAuditReport:
        return audit_assessment_pack(pack)

    def status(self) -> dict[str, Any]:
        workspace, _responses = self.store.load()
        raw_records = workspace.to_dict().get("installed_packs", [])
        records = [
            cast(dict[str, Any], json.loads(json.dumps(item)))
            for item in raw_records
            if isinstance(item, dict)
        ]
        installations = [{**item, **self._definition_report(workspace, item)} for item in records]
        return {
            "workspace_id": workspace.id,
            "workspace_revision": workspace.revision,
            "installed_packs": installations,
            "installed_pack_count": len(installations),
            "automatic_updates": False,
        }

    @staticmethod
    def _definition_report(workspace: Any, record: dict[str, Any]) -> dict[str, Any]:
        from .workspace_packs import installed_definition_report

        return installed_definition_report(workspace, record)

    def diff(self, pack: dict[str, Any]) -> dict[str, Any]:
        parsed = parse_assessment_pack(pack)
        status = self.status()
        matching = [
            item for item in status["installed_packs"] if item.get("pack_id") == parsed["pack_id"]
        ]
        installed = matching[0] if matching else None
        if not matching:
            state = "not-installed"
            changed: list[str] = []
        else:
            assert installed is not None
            if len(matching) > 1:
                state = "multiple-installations"
                changed = sorted(
                    {
                        str(definition_id)
                        for record in matching
                        for definition_id in record.get("root_node_ids", [])
                    }
                )
            elif installed.get("status") == "user-diverged":
                state = "installed-user-diverged"
                changed = list(installed.get("changed_definition_ids", []))
            elif installed.get("content_sha256") == parsed["content_sha256"]:
                state = "installed-current"
                changed = []
            else:
                state = "installed-different-version"
                changed = list(installed.get("changed_definition_ids", []))
        return {
            "workspace_id": status["workspace_id"],
            "workspace_revision": status["workspace_revision"],
            "pack_id": parsed["pack_id"],
            "pack_version": parsed["pack_version"],
            "pack_hash": parsed["content_sha256"],
            "status": state,
            "installed_record": installed,
            "installed_records": matching,
            "changed_definition_ids": changed,
            "automatic_update_authorized": False,
            "update_preview": {
                "creates": [],
                "reuses": [],
                "remaps": [],
                "conflicts": changed,
                "blocked_definitions": changed,
                "automatic_overwrite": False,
            },
        }

    def preview_install(
        self,
        pack: dict[str, Any],
        *,
        bindings: dict[str, dict[str, Any]] | None = None,
        source_kind: str = "local",
    ) -> PackInstallPreview:
        workspace, responses = self.store.load()
        return preview_pack_install(
            workspace,
            responses,
            pack,
            bindings=bindings,
            source_kind=source_kind,
        )

    def install(
        self,
        pack: dict[str, Any],
        *,
        expected_workspace_revision: int,
        expected_responses_revision: int,
        preview_fingerprint: str,
        bindings: dict[str, dict[str, Any]] | None = None,
        source_kind: str = "local",
        installed_at: str | None = None,
    ) -> PackInstallResult:
        # The install preview binds both definition and response state, including
        # active review sessions. Keep both files reserved through revalidation and
        # the workspace commit so a response mutation cannot stale that preview in
        # between those operations.
        with self.store._mutation_reservation() as (workspace, responses):
            result = apply_pack_install(
                workspace,
                responses,
                pack,
                expected_workspace_revision=expected_workspace_revision,
                expected_responses_revision=expected_responses_revision,
                preview_fingerprint=preview_fingerprint,
                bindings=bindings,
                source_kind=source_kind,
                installed_at=installed_at,
            )
            if result.preview.no_op:
                return result
            saved = self.store._save_workspace_reserved(
                result.workspace,
                expected_revision=expected_workspace_revision,
            )
        self.store.align_responses()
        follow_store = FollowThroughStore(self.store)
        if follow_store.path.exists():
            follow_store.align_workspace_revision()
        return PackInstallResult(
            workspace=saved,
            preview=result.preview,
            provenance=result.provenance,
        )

    def export(
        self,
        *,
        node_ids: tuple[str, ...],
        pack_id: str,
        pack_version: str,
        title: str,
        purpose: str,
        limitations: tuple[str, ...],
        description: str = "",
        author: str = "",
        tags: tuple[str, ...] = (),
        created_at: str | None = None,
    ) -> dict[str, Any]:
        workspace, _responses = self.store.load()
        return export_workspace_pack(
            workspace,
            node_ids=node_ids,
            pack_id=pack_id,
            pack_version=pack_version,
            title=title,
            purpose=purpose,
            limitations=limitations,
            description=description,
            author=author,
            tags=tags,
            created_at=created_at,
        )
