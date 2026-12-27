import tomllib
from pathlib import Path

import true_false_processor as package
from true_false_processor.cli import build_parser
from true_false_processor.workspace_follow_through_cli import FOLLOW_THROUGH_COMMANDS

PUBLIC_FOLLOW_THROUGH_NAMES = {
    "FOLLOW_THROUGH_FILENAME",
    "FOLLOW_THROUGH_SCHEMA_VERSION",
    "NON_CAUSALITY_NOTICE",
    "WORKSPACE_FOLLOW_THROUGH_SCHEMA_VERSION",
    "FollowThroughEvent",
    "FollowThroughEventKind",
    "FollowThroughOrigin",
    "FollowThroughRecord",
    "FollowThroughRecordType",
    "FollowThroughStatus",
    "FollowThroughStore",
    "LongitudinalDirection",
    "LongitudinalMeasureComparison",
    "LongitudinalMeasurePoint",
    "LongitudinalMeasureSeries",
    "LongitudinalFollowThroughOverlay",
    "LongitudinalOverlayType",
    "ProjectComparisonCell",
    "ProjectComparisonMatrix",
    "ProjectComparisonRow",
    "WorkspaceFollowThrough",
    "WorkspaceFollowThroughApi",
    "WorkspaceFollowThroughService",
    "compare_longitudinal_measure",
    "deterministic_insight_reference",
    "build_longitudinal_measure_series",
    "build_project_comparison_matrix",
    "empty_workspace_follow_through",
    "load_workspace_follow_through_schema",
    "measure_definition_sha256",
    "measure_semantic_sha256",
    "parse_workspace_follow_through",
    "validate_workspace_follow_through_document",
}


def test_current_candidate_preserves_follow_through_at_v090() -> None:
    root = Path(__file__).resolve().parents[1]
    metadata = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))

    assert metadata["project"]["version"] == "0.9.0"
    assert "longitudinal" in metadata["project"]["description"].casefold()
    assert "follow-through" in metadata["project"]["description"].casefold()


def test_public_follow_through_api_is_complete_and_selenium_independent() -> None:
    assert PUBLIC_FOLLOW_THROUGH_NAMES <= set(package.__all__)
    for name in PUBLIC_FOLLOW_THROUGH_NAMES:
        assert hasattr(package, name)

    root = Path(__file__).resolve().parents[1]
    package_init = (root / "src" / "true_false_processor" / "__init__.py").read_text(
        encoding="utf-8"
    )
    assert "selenium" not in package_init


def test_cli_exports_eleventh_schema_and_follow_through_commands() -> None:
    parser = build_parser()
    schema_args = parser.parse_args(["schema", "workspace-follow-through"])
    follow_args = parser.parse_args(["workspace", "follow-list", "."])
    assert schema_args.kind == "workspace-follow-through"
    assert follow_args.workspace_command == "follow-list"
    assert {
        "follow-list",
        "follow-create",
        "follow-show",
        "follow-update",
        "follow-activate",
        "follow-complete",
        "follow-abandon",
        "follow-observe",
        "follow-link-snapshot",
        "follow-timeline",
        "follow-compare",
        "follow-export",
    } <= FOLLOW_THROUGH_COMMANDS


def test_local_release_verifier_and_cli_preserve_follow_through_in_v090() -> None:
    root = Path(__file__).resolve().parents[1]
    verifier = (root / "scripts" / "verify_release_candidate.py").read_text(encoding="utf-8")
    assert not (root / ".github" / "workflows").exists()
    for required in (
        "workspace_follow_through.py",
        "workspace_follow_through_store.py",
        "workspace_follow_through_http.py",
        "workspace-follow-through-v1.schema.json",
        "follow-through.js",
        "follow-through.css",
        "FOLLOW_THROUGH_AND_LONGITUDINAL.md",
        "PROJECT_RULESET.md",
    ):
        assert required in verifier
    assert "publication_authorized" in verifier
    assert {
        "follow-create",
        "follow-observe",
        "follow-link-snapshot",
    } <= FOLLOW_THROUGH_COMMANDS
    assert build_parser().parse_args(["schema", "workspace-follow-through"]).kind == (
        "workspace-follow-through"
    )


def test_manifest_includes_ruleset_and_follow_through_guide() -> None:
    root = Path(__file__).resolve().parents[1]
    manifest = (root / "MANIFEST.in").read_text(encoding="utf-8")

    assert "include PROJECT_RULESET.md" in manifest
    assert "include docs/FOLLOW_THROUGH_AND_LONGITUDINAL.md" in manifest
