from __future__ import annotations

from pathlib import Path

import true_false_processor as tfp
from true_false_processor.cli import build_parser

PUBLIC_EXPORTS = {
    "WORKSPACE_PACK_SCHEMA_VERSION",
    "PackAuditFinding",
    "PackAuditReport",
    "PackInstallPreview",
    "PackInstallResult",
    "PackProvenanceRecord",
    "WorkspacePackService",
    "apply_pack_install",
    "audit_assessment_pack",
    "build_assessment_pack",
    "builtin_pack",
    "builtin_pack_catalog",
    "builtin_pack_documents",
    "export_workspace_pack",
    "load_assessment_pack",
    "load_workspace_pack_schema",
    "minimal_workspace",
    "parse_assessment_pack",
    "preview_pack_install",
    "render_assessment_pack",
    "save_assessment_pack",
    "validate_workspace_pack_document",
}


def test_pack_public_python_api_is_exported() -> None:
    for name in PUBLIC_EXPORTS:
        assert hasattr(tfp, name), name
        assert name in tfp.__all__


def test_local_pack_cli_contract_replaces_retired_hosted_workflow() -> None:
    assert not (Path(__file__).resolve().parents[1] / ".github" / "workflows").exists()
    parser = build_parser()
    samples = (
        ("pack-list",),
        ("pack-inspect", "core-meaning-workspace-v1"),
        ("pack-audit", "core-meaning-workspace-v1"),
        ("pack-preview", "workspace", "core-meaning-workspace-v1"),
        (
            "pack-install",
            "workspace",
            "core-meaning-workspace-v1",
            "--expected-workspace-revision",
            "1",
            "--expected-responses-revision",
            "1",
            "--preview-fingerprint",
            "sha256:sample",
        ),
        ("pack-status", "workspace"),
        ("pack-diff", "workspace", "core-meaning-workspace-v1"),
        (
            "pack-export",
            "workspace",
            "first_project",
            "--pack-id",
            "local.pack",
            "--pack-version",
            "1.0",
            "--title",
            "Local pack",
            "--purpose",
            "Acceptance",
            "--limitation",
            "Synthetic only",
            "--output",
            "pack.json",
        ),
    )
    schema = parser.parse_args(["schema", "workspace-pack"])
    assert schema.kind == "workspace-pack"
    for command in samples:
        args = parser.parse_args(["workspace", *command])
        assert args.workspace_command == command[0]


def test_release_verifier_requires_pack_source_schema_assets_and_guide() -> None:
    root = Path(__file__).resolve().parents[1]
    verifier = (root / "scripts" / "verify_release_candidate.py").read_text(encoding="utf-8")
    manifest = (root / "MANIFEST.in").read_text(encoding="utf-8")

    for required in (
        "true_false_processor/workspace_packs.py",
        "true_false_processor/workspace_pack_io.py",
        "true_false_processor/workspace_pack_service.py",
        "true_false_processor/workspace_pack_http.py",
        "true_false_processor/schemas/workspace-pack-v1.schema.json",
        "true_false_processor/packs/core-meaning-workspace-v1.json",
        "true_false_processor/packs/personal-operating-profile-v1.json",
        "true_false_processor/packs/portfolio-fit-v1.json",
        "true_false_processor/packs/project-health-v1.json",
        "true_false_processor/web/packs.js",
        "true_false_processor/web/packs.css",
        "docs/ASSESSMENT_PACKS.md",
    ):
        assert required in verifier
    assert "include scripts/generate_builtin_packs.py" in manifest


def test_active_release_documents_preserve_v070_as_unpublished_baseline() -> None:
    root = Path(__file__).resolve().parents[1]
    active = (
        root / "README.md",
        root / "CHANGELOG.md",
        root / "SPEC.md",
        root / "docs" / "RELEASE_PROCESS.md",
        root / "docs" / "SCHEMA_AND_PERSISTENCE.md",
        root / "docs" / "PRIVACY_AND_GOVERNANCE.md",
        root / "docs" / "RENDERED_ACCEPTANCE.md",
        root / "docs" / "index.md",
    )
    for path in active:
        text = path.read_text(encoding="utf-8")
        assert "0.7.0" in text, path
        assert "publication_authorized" in text or "publication" in text.casefold(), path
