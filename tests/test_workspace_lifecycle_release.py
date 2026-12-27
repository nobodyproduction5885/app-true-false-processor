from __future__ import annotations

import json
import tomllib
from pathlib import Path

from jsonschema import Draft202012Validator

from true_false_processor.schema import (
    WORKSPACE_BACKUP_MANIFEST_SCHEMA_VERSION,
    WORKSPACE_TEMPLATE_SCHEMA_VERSION,
    load_workspace_backup_manifest_schema,
    load_workspace_template_schema,
)
from true_false_processor.workspace_defaults import default_workspace
from true_false_processor.workspace_lifecycle_cli import LIFECYCLE_COMMANDS
from true_false_processor.workspace_templates import export_workspace_template

ROOT = Path(__file__).parents[1]
VERSION = "0.9.0"


def test_v090_metadata_and_runtime_dependency_boundary() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]

    assert project["version"] == VERSION
    assert set(
        requirement.split("<")[0].split(">=")[0] for requirement in project["dependencies"]
    ) == {
        "jsonschema",
        "PyYAML",
        "rfc3339-validator",
    }
    assert project["optional-dependencies"]["acceptance"] == ["selenium>=4.46,<5"]


def test_template_and_backup_schemas_are_public_draft_202012_contracts() -> None:
    assert WORKSPACE_TEMPLATE_SCHEMA_VERSION == "1.0"
    assert WORKSPACE_BACKUP_MANIFEST_SCHEMA_VERSION == "1.0"
    for schema in (
        load_workspace_template_schema(),
        load_workspace_backup_manifest_schema(),
    ):
        Draft202012Validator.check_schema(schema)
        assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
        assert "v1.0" in schema["title"]


def test_required_lifecycle_sources_and_guide_exist() -> None:
    for relative in (
        "docs/LIFECYCLE_AND_PORTABILITY.md",
        "src/true_false_processor/workspace_backup.py",
        "src/true_false_processor/workspace_lifecycle.py",
        "src/true_false_processor/workspace_lifecycle_cli.py",
        "src/true_false_processor/workspace_lifecycle_http.py",
        "src/true_false_processor/workspace_lifecycle_service.py",
        "src/true_false_processor/workspace_templates.py",
        "src/true_false_processor/schemas/workspace-template-v1.schema.json",
        "src/true_false_processor/schemas/workspace-backup-manifest-v1.schema.json",
    ):
        assert (ROOT / relative).is_file(), relative


def test_manifest_packages_lifecycle_guide_and_all_schemas() -> None:
    manifest = (ROOT / "MANIFEST.in").read_text(encoding="utf-8")
    assert "include docs/LIFECYCLE_AND_PORTABILITY.md" in manifest
    assert "recursive-include src/true_false_processor/schemas *.json" in manifest


def test_lifecycle_acceptance_is_available_locally_without_actions() -> None:
    assert not (ROOT / ".github" / "workflows").exists()
    assert {"template-export", "backup-inspect", "restore"} <= LIFECYCLE_COMMANDS
    process = (ROOT / "docs" / "RELEASE_PROCESS.md").read_text(encoding="utf-8")
    assert "python -m pytest" in process
    assert "python scripts/verify_release_candidate.py" in process
    assert "publication" in process.casefold()


def test_template_contract_contains_no_response_or_history_surface() -> None:
    template = export_workspace_template(
        default_workspace(),
        node_id="first_project",
        created_at="2026-08-09T00:00:00Z",
    )
    rendered = json.dumps(template, sort_keys=True)

    for forbidden in (
        '"values"',
        '"events"',
        '"review_sessions"',
        '"snapshots"',
        '"scorecard"',
        "C:\\",
    ):
        assert forbidden not in rendered


def test_release_and_privacy_language_preserve_authorization_boundary() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    guide = (ROOT / "docs/LIFECYCLE_AND_PORTABILITY.md").read_text(encoding="utf-8")

    assert "private, unpublished alpha" in readme
    assert "Version `0.7.0`" in readme
    assert "publication" in changelog.casefold()
    assert "Archive is not secure deletion" in guide
    assert "Templates never contain" in readme
    assert "Backups contain personal" in readme
