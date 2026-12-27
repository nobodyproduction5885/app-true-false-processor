from __future__ import annotations

import json
from pathlib import Path

from true_false_processor.cli import build_parser, main
from true_false_processor.workspace_defaults import default_workspace
from true_false_processor.workspace_store import WorkspaceStore


def _read_json(path: Path) -> dict[str, object]:
    document = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def test_cli_registers_pack_commands_and_schema() -> None:
    help_text = build_parser().format_help()
    workspace_help = build_parser().parse_args(["workspace", "pack-list"])

    assert workspace_help.workspace_command == "pack-list"
    for command in (
        "pack-list",
        "pack-inspect",
        "pack-preview",
        "pack-install",
        "pack-status",
        "pack-export",
        "pack-audit",
        "pack-diff",
    ):
        assert command in str(build_parser()._subparsers._group_actions)
    assert "workspace-pack" in str(build_parser()._subparsers._group_actions)
    assert "workspace" in help_text


def test_workspace_init_minimal_and_standard_profiles(tmp_path: Path) -> None:
    minimal_path = tmp_path / "minimal"
    standard_path = tmp_path / "standard"

    assert main(["workspace", "init", str(minimal_path), "--profile", "minimal"]) == 0
    assert main(["workspace", "init", str(standard_path), "--profile", "standard"]) == 0

    minimal, _ = WorkspaceStore(minimal_path).load()
    standard, _ = WorkspaceStore(standard_path).load()
    expected = default_workspace()

    assert [node.id for node in minimal.nodes] == ["human", "projects"]
    assert minimal.attributes == ()
    assert minimal.questions == ()
    assert [node.to_dict() for node in standard.nodes] == [
        node.to_dict() for node in expected.nodes
    ]
    assert [item.to_dict() for item in standard.attributes] == [
        item.to_dict() for item in expected.attributes
    ]
    assert [item.to_dict() for item in standard.questions] == [
        item.to_dict() for item in expected.questions
    ]
    assert standard.to_dict()["installed_packs"][0]["pack_id"] == "core_meaning_workspace"


def test_cli_pack_list_inspect_and_audit(capsys: object, tmp_path: Path) -> None:
    list_output = tmp_path / "catalog.json"
    inspect_output = tmp_path / "inspect.json"
    audit_output = tmp_path / "audit.json"

    assert main(["workspace", "pack-list", "--output", str(list_output)]) == 0
    assert (
        main(
            [
                "workspace",
                "pack-inspect",
                "core_meaning_workspace",
                "--output",
                str(inspect_output),
            ]
        )
        == 0
    )
    assert (
        main(
            [
                "workspace",
                "pack-audit",
                "core_meaning_workspace",
                "--output",
                str(audit_output),
                "--fail-on-warning",
            ]
        )
        == 0
    )

    catalog = _read_json(list_output)
    inspection = _read_json(inspect_output)
    audit = _read_json(audit_output)
    assert {item["pack_id"] for item in catalog["packs"]} >= {"core_meaning_workspace"}
    assert inspection["pack"]["pack_id"] == "core_meaning_workspace"
    assert audit["status"] == "clean"


def test_cli_preview_install_status_and_diff(tmp_path: Path) -> None:
    directory = tmp_path / "workspace"
    preview_path = tmp_path / "preview.json"
    status_path = tmp_path / "status.json"
    diff_path = tmp_path / "diff.json"

    assert main(["workspace", "init", str(directory), "--profile", "minimal"]) == 0
    assert (
        main(
            [
                "workspace",
                "pack-preview",
                str(directory),
                "core_meaning_workspace",
                "--source-kind",
                "builtin",
                "--output",
                str(preview_path),
            ]
        )
        == 0
    )
    preview = _read_json(preview_path)
    workspace, responses = WorkspaceStore(directory).load()

    assert (
        main(
            [
                "workspace",
                "pack-install",
                str(directory),
                "core_meaning_workspace",
                "--source-kind",
                "builtin",
                "--expected-workspace-revision",
                str(workspace.revision),
                "--expected-responses-revision",
                str(responses.revision),
                "--preview-fingerprint",
                str(preview["fingerprint"]),
                "--installed-at",
                "2026-08-10T00:05:00Z",
            ]
        )
        == 0
    )
    assert main(["workspace", "pack-status", str(directory), "--output", str(status_path)]) == 0
    assert (
        main(
            [
                "workspace",
                "pack-diff",
                str(directory),
                "core_meaning_workspace",
                "--output",
                str(diff_path),
            ]
        )
        == 0
    )

    status = _read_json(status_path)
    difference = _read_json(diff_path)
    assert status["installed_packs"][0]["pack_id"] == "core_meaning_workspace"
    assert difference["status"] == "installed-current"


def test_cli_pack_export_is_definition_only(tmp_path: Path) -> None:
    directory = tmp_path / "workspace"
    output = tmp_path / "project.pack.json"
    assert main(["workspace", "init", str(directory), "--profile", "standard"]) == 0

    assert (
        main(
            [
                "workspace",
                "pack-export",
                str(directory),
                "first_project",
                "--pack-id",
                "exported_project",
                "--pack-version",
                "1.0.0",
                "--title",
                "Exported Project",
                "--purpose",
                "Reuse transparent project definitions.",
                "--limitation",
                "Structural self-report content only.",
                "--created-at",
                "2026-08-10T00:00:00Z",
                "--output",
                str(output),
            ]
        )
        == 0
    )
    rendered = output.read_text(encoding="utf-8")
    assert '"pack_id": "exported_project"' in rendered
    assert '"values"' not in rendered
    assert '"events"' not in rendered
