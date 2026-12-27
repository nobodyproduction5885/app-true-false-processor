from __future__ import annotations

import json
from pathlib import Path

from true_false_processor.cli import main


def _load(path: Path) -> dict[str, object]:
    document = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def test_schema_cli_exports_template_and_backup_contracts(tmp_path: Path) -> None:
    for kind in ("workspace-template", "workspace-backup-manifest"):
        output = tmp_path / f"{kind}.json"
        assert main(["schema", kind, "--output", str(output)]) == 0
        document = _load(output)
        assert document["$schema"] == "https://json-schema.org/draft/2020-12/schema"
        assert "v1.0" in str(document["title"])


def test_lifecycle_preview_apply_search_and_clone_cli(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    operation = tmp_path / "operation.json"
    preview_output = tmp_path / "preview.json"
    apply_output = tmp_path / "apply.json"
    search_output = tmp_path / "search.json"
    clone_output = tmp_path / "clone.json"

    assert main(["workspace", "init", str(workspace)]) == 0
    operation.write_text(
        json.dumps(
            {
                "operation_version": "1.0",
                "kind": "update_node",
                "target_id": "first_project",
                "changes": {"title": "Long Horizon Project"},
                "options": {},
            }
        ),
        encoding="utf-8",
    )
    assert (
        main(
            [
                "workspace",
                "lifecycle-preview",
                str(workspace),
                str(operation),
                "--output",
                str(preview_output),
            ]
        )
        == 0
    )
    preview = _load(preview_output)
    assert len(str(preview["fingerprint"])) == 64
    assert (
        main(
            [
                "workspace",
                "lifecycle-apply",
                str(workspace),
                str(operation),
                "--expected-revision",
                "1",
                "--preview-fingerprint",
                str(preview["fingerprint"]),
                "--output",
                str(apply_output),
            ]
        )
        == 0
    )
    assert _load(apply_output)["workspace_revision"] == 2
    assert (
        main(
            [
                "workspace",
                "search",
                str(workspace),
                "clarity",
                "--type",
                "measure",
                "--type",
                "question",
                "--output",
                str(search_output),
            ]
        )
        == 0
    )
    assert int(_load(search_output)["result_count"]) > 0
    assert (
        main(
            [
                "workspace",
                "clone",
                str(workspace),
                "first_project",
                "--title",
                "Second Project",
                "--expected-revision",
                "2",
                "--output",
                str(clone_output),
            ]
        )
        == 0
    )
    assert _load(clone_output)["root_node_id"] != "first_project"


def test_template_cli_round_trip(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    template = tmp_path / "project-template.json"
    inspection = tmp_path / "inspection.json"
    preview_output = tmp_path / "import-preview.json"
    import_output = tmp_path / "import.json"

    assert main(["workspace", "init", str(workspace)]) == 0
    assert (
        main(
            [
                "workspace",
                "template-export",
                str(workspace),
                "first_project",
                "--title",
                "Reusable Project",
                "--created-at",
                "2026-08-09T00:00:00Z",
                "--output",
                str(template),
            ]
        )
        == 0
    )
    template_document = _load(template)
    assert "values" not in template_document
    assert "events" not in template_document
    assert (
        main(
            [
                "workspace",
                "template-inspect",
                str(template),
                "--output",
                str(inspection),
            ]
        )
        == 0
    )
    assert _load(inspection)["valid"] is True
    assert (
        main(
            [
                "workspace",
                "template-import-preview",
                str(workspace),
                str(template),
                "--parent",
                "projects",
                "--output",
                str(preview_output),
            ]
        )
        == 0
    )
    preview = _load(preview_output)
    assert (
        main(
            [
                "workspace",
                "template-import",
                str(workspace),
                str(template),
                "--parent",
                "projects",
                "--expected-revision",
                "1",
                "--preview-fingerprint",
                str(preview["fingerprint"]),
                "--output",
                str(import_output),
            ]
        )
        == 0
    )
    assert _load(import_output)["root_node_id"] != "first_project"


def test_backup_inspect_restore_cli_round_trip(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    backup = tmp_path / "workspace.tfp-backup.zip"
    inspection = tmp_path / "backup-inspection.json"
    restored = tmp_path / "restored"
    restore_report = tmp_path / "restore.json"

    assert main(["workspace", "init", str(workspace)]) == 0
    assert (
        main(
            [
                "workspace",
                "backup",
                str(workspace),
                "--created-at",
                "2026-08-09T00:00:00Z",
                "--output",
                str(backup),
            ]
        )
        == 0
    )
    assert backup.is_file()
    assert (
        main(
            [
                "workspace",
                "backup-inspect",
                str(backup),
                "--output",
                str(inspection),
            ]
        )
        == 0
    )
    assert len(str(_load(inspection)["archive_sha256"])) == 64
    assert (
        main(
            [
                "workspace",
                "restore",
                str(backup),
                str(restored),
                "--output",
                str(restore_report),
            ]
        )
        == 0
    )
    assert _load(restore_report)["workspace_id"] == "meaning-workspace"
    assert (restored / "workspace.json").is_file()
    assert (restored / "responses.json").is_file()
