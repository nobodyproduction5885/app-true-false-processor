from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "src" / "true_false_processor" / "web"


REQUIRED_LIFECYCLE_IDS = {
    "lifecycle-panel",
    "workspace-search",
    "search-entity-type",
    "search-archived-state",
    "search-results",
    "selected-entity-type",
    "selected-entity-title",
    "selected-node-form",
    "selected-node-description",
    "selected-node-order",
    "selected-node-parent",
    "preview-node-edit",
    "archive-node",
    "restore-node",
    "clone-node",
    "selected-measure-form",
    "selected-question-form",
    "lifecycle-preview",
    "apply-lifecycle-preview",
    "template-export",
    "template-import-file",
    "template-import-preview",
    "template-import-apply",
    "backup-download",
}

REQUIRED_LIFECYCLE_ROUTES = {
    "/api/search",
    "/api/lifecycle/preview",
    "/api/lifecycle/apply",
    "/api/clone",
    "/api/templates/export",
    "/api/templates/import-preview",
    "/api/templates/import",
    "/api/backup",
}

REQUIRED_ACCEPTANCE_CHECKS = {
    "lifecycle-search",
    "lifecycle-search-filters",
    "lifecycle-node-edit-preview",
    "lifecycle-node-edit-apply",
    "lifecycle-stale-preview",
    "lifecycle-archive",
    "lifecycle-restore",
    "lifecycle-active-session-block",
    "lifecycle-clone",
    "lifecycle-measure-edit",
    "lifecycle-measure-archive",
    "lifecycle-measure-restore",
    "lifecycle-question-edit",
    "lifecycle-question-archive",
    "lifecycle-question-restore",
    "template-export",
    "template-import-file",
    "template-import-preview",
    "template-import-apply",
    "backup-download",
    "backup-download-inspection",
    "no-hard-delete-control",
    "lifecycle-refresh-persistence",
    "lifecycle-restart-persistence",
}


def test_packaged_browser_exposes_the_complete_lifecycle_surface() -> None:
    index = (WEB / "index.html").read_text(encoding="utf-8")
    lifecycle = (WEB / "lifecycle.js").read_text(encoding="utf-8")
    stylesheet = (WEB / "lifecycle.css").read_text(encoding="utf-8")

    assert '<script src="/lifecycle.js" defer></script>' in index
    assert '<link rel="stylesheet" href="/lifecycle.css">' in index
    for identifier in REQUIRED_LIFECYCLE_IDS:
        assert f'id="{identifier}"' in index
    for route in REQUIRED_LIFECYCLE_ROUTES:
        assert route in lifecycle

    combined = f"{index}\n{lifecycle}\n{stylesheet}".casefold()
    assert "hard delete" not in combined
    assert 'id="restore-backup"' not in index.casefold()
    assert "/api/restore" not in lifecycle
    assert "innerhtml" not in lifecycle.casefold()
    assert "http://" not in lifecycle
    assert "https://" not in lifecycle


def test_lifecycle_browser_uses_preview_before_destructive_or_semantic_apply() -> None:
    lifecycle = (WEB / "lifecycle.js").read_text(encoding="utf-8")

    assert "previewLifecycleOperation" in lifecycle
    assert "applyLifecyclePreview" in lifecycle
    assert "previewTemplateImport" in lifecycle
    assert "applyTemplateImport" in lifecycle
    assert "preview_fingerprint" in lifecycle
    assert "expected_revision" in lifecycle
    assert "active review session" in lifecycle.casefold()
    assert "backup recommended" in lifecycle.casefold()


def test_edge_harness_requires_the_full_lifecycle_matrix() -> None:
    acceptance = (ROOT / "src" / "true_false_processor" / "workspace_acceptance.py").read_text(
        encoding="utf-8"
    )

    for check in REQUIRED_ACCEPTANCE_CHECKS:
        assert f'"{check}"' in acceptance
    assert "lifecycle.js" in acceptance
    assert "lifecycle.css" in acceptance
