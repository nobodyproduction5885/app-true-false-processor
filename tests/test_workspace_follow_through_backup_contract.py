from __future__ import annotations

import hashlib
import json
import zipfile
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from true_false_processor.schema import SchemaError
from true_false_processor.workspace_backup import (
    create_workspace_backup,
    inspect_workspace_backup,
    restore_workspace_backup,
)
from true_false_processor.workspace_follow_through import (
    FollowThroughRecordType,
    parse_workspace_follow_through,
)
from true_false_processor.workspace_follow_through_store import (
    FOLLOW_THROUGH_FILENAME,
    FollowThroughStore,
    WorkspaceFollowThroughService,
)
from true_false_processor.workspace_models import (
    ReviewMode,
    ReviewSession,
    ReviewSessionStatus,
)
from true_false_processor.workspace_packs import export_workspace_pack
from true_false_processor.workspace_snapshots import save_workspace_snapshot
from true_false_processor.workspace_store import WorkspaceStore
from true_false_processor.workspace_templates import export_workspace_template


def _workspace_with_follow_through(tmp_path: Path) -> tuple[WorkspaceStore, FollowThroughStore]:
    workspace_store = WorkspaceStore(tmp_path / "workspace")
    workspace_store.initialize()
    workspace = workspace_store.load()[0]
    follow_store = FollowThroughStore(workspace_store)
    service = WorkspaceFollowThroughService(follow_store)
    node = next(item for item in workspace.nodes if item.id != workspace.human_id)
    service.create(
        expected_revision=1,
        record_type=FollowThroughRecordType.ACTION,
        node_id=node.id,
        title="Preserve this follow-through record",
        description="The backup must retain the complete local record and event history.",
        occurred_at="2026-08-12T01:00:00Z",
        record_id="follow_001",
    )
    return workspace_store, follow_store


def _rewrite_backup(
    source: Path,
    destination: Path,
    mutate: Callable[[dict[str, bytes]], dict[str, bytes]],
) -> None:
    with zipfile.ZipFile(source) as archive:
        members = {info.filename: archive.read(info) for info in archive.infolist()}
    rewritten = mutate(members)
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in rewritten.items():
            archive.writestr(name, content)


def _manifest_member(document: dict[str, Any], path: str) -> dict[str, Any]:
    members = document["members"]
    assert isinstance(members, list)
    return next(item for item in members if isinstance(item, dict) and item["path"] == path)


def _update_member_digest(manifest: dict[str, Any], name: str, content: bytes) -> None:
    record = _manifest_member(manifest, name)
    record["size"] = len(content)
    record["sha256"] = hashlib.sha256(content).hexdigest().upper()


def test_full_backup_includes_valid_follow_through_member(tmp_path: Path) -> None:
    workspace_store, follow_store = _workspace_with_follow_through(tmp_path)
    output = tmp_path / "workspace.tfp-backup.zip"

    inspection = create_workspace_backup(
        workspace_store,
        output,
        created_at="2026-08-12T02:00:00Z",
        source_package_version="0.7.0",
    )

    with zipfile.ZipFile(output) as archive:
        assert FOLLOW_THROUGH_FILENAME in archive.namelist()
        assert f".{FOLLOW_THROUGH_FILENAME}.lock" not in archive.namelist()
        raw = json.loads(archive.read(FOLLOW_THROUGH_FILENAME))
    workspace, responses = workspace_store.load()
    parsed = parse_workspace_follow_through(raw, workspace, responses=responses)
    assert parsed == follow_store.load()
    assert inspection.follow_through_revision == parsed.revision
    assert any(
        member["path"] == FOLLOW_THROUGH_FILENAME for member in inspection.manifest["members"]
    )


def test_backup_restore_preserves_follow_through_bytes_and_behavior(tmp_path: Path) -> None:
    workspace_store, follow_store = _workspace_with_follow_through(tmp_path)
    output = tmp_path / "workspace.tfp-backup.zip"
    original = follow_store.path.read_bytes()
    create_workspace_backup(
        workspace_store,
        output,
        created_at="2026-08-12T02:00:00Z",
        source_package_version="0.7.0",
    )

    restored_workspace_store = restore_workspace_backup(output, tmp_path / "restored")
    restored_follow_store = FollowThroughStore(restored_workspace_store)

    assert restored_follow_store.path.read_bytes() == original
    assert restored_follow_store.load() == follow_store.load()
    assert output.is_file()


def test_backup_round_trip_preserves_canonical_plural_review_session_links(
    tmp_path: Path,
) -> None:
    workspace_store, follow_store = _workspace_with_follow_through(tmp_path)
    workspace, responses = workspace_store.load()
    question_id = workspace.questions[0].id
    sessions = tuple(
        ReviewSession(
            id=session_id,
            node_id=workspace.human_id,
            node_path=(workspace.human_id,),
            mode=ReviewMode.ALL,
            question_ids=(question_id,),
            started_at=f"2026-08-{day:02d}T00:00:00Z",
            start_response_revision=1,
            status=ReviewSessionStatus.COMPLETED,
            completed_at=f"2026-08-{day:02d}T01:00:00Z",
            end_response_revision=2,
            unanswered_count=1,
        )
        for session_id, day in (("review_one", 10), ("review_two", 11))
    )
    workspace_store.save_responses(
        replace(responses, review_sessions=sessions),
        expected_revision=responses.revision,
    )
    WorkspaceFollowThroughService(follow_store).update(
        "follow_001",
        expected_revision=2,
        changes={"linked_review_session_ids": ["review_one", "review_two"]},
        occurred_at="2026-08-12T01:30:00Z",
    )
    output = tmp_path / "plural.tfp-backup.zip"
    create_workspace_backup(workspace_store, output, created_at="2026-08-12T02:00:00Z")

    restored = restore_workspace_backup(output, tmp_path / "restored-plural")
    restored_record = FollowThroughStore(restored).load().records[0]
    assert restored_record.linked_review_session_ids == ("review_one", "review_two")
    raw = json.loads((restored.directory / FOLLOW_THROUGH_FILENAME).read_text(encoding="utf-8"))
    assert raw["records"][0]["linked_review_session_ids"] == ["review_one", "review_two"]
    assert "linked_review_session_id" not in raw["records"][0]


def test_pre_v070_backup_without_follow_through_remains_valid(tmp_path: Path) -> None:
    workspace_store = WorkspaceStore(tmp_path / "workspace")
    workspace_store.initialize()
    # Model a historical workspace rather than current 0.7.0 initialization.
    (workspace_store.directory / FOLLOW_THROUGH_FILENAME).unlink()
    output = tmp_path / "legacy.tfp-backup.zip"

    inspection = create_workspace_backup(
        workspace_store,
        output,
        created_at="2026-08-12T02:00:00Z",
        source_package_version="0.6.0",
    )

    assert inspection.follow_through_revision is None
    restored = restore_workspace_backup(output, tmp_path / "restored")
    assert not (restored.directory / FOLLOW_THROUGH_FILENAME).exists()
    assert FollowThroughStore(restored).load().records == ()


def test_follow_through_hash_tampering_is_rejected(tmp_path: Path) -> None:
    workspace_store, _follow_store = _workspace_with_follow_through(tmp_path)
    original = tmp_path / "original.zip"
    tampered = tmp_path / "tampered.zip"
    create_workspace_backup(
        workspace_store,
        original,
        created_at="2026-08-12T02:00:00Z",
        source_package_version="0.7.0",
    )

    with zipfile.ZipFile(original) as source, zipfile.ZipFile(tampered, "w") as target:
        for info in source.infolist():
            content = source.read(info.filename)
            if info.filename == FOLLOW_THROUGH_FILENAME:
                content = content.replace(b"Preserve", b"Corrupt!", 1)
            target.writestr(info, content)

    with pytest.raises(SchemaError, match="hash mismatch"):
        inspect_workspace_backup(tampered)


def test_backup_rejects_snapshot_link_event_before_snapshot_creation(tmp_path: Path) -> None:
    workspace_store, follow_store = _workspace_with_follow_through(tmp_path)
    snapshot, _ = save_workspace_snapshot(
        workspace_store,
        node_id="human",
        label="Timing baseline",
        created_at="2026-08-12T01:30:00Z",
    )
    WorkspaceFollowThroughService(follow_store).link_snapshot(
        "follow_001",
        snapshot.snapshot_id,
        slot="baseline",
        expected_revision=2,
        occurred_at="2026-08-12T02:00:00Z",
    )
    original = tmp_path / "original.zip"
    tampered = tmp_path / "tampered-link-time.zip"
    create_workspace_backup(
        workspace_store,
        original,
        created_at="2026-08-12T03:00:00Z",
    )

    def move_link_before_snapshot(members: dict[str, bytes]) -> dict[str, bytes]:
        manifest = json.loads(members["manifest.json"])
        document = json.loads(members[FOLLOW_THROUGH_FILENAME])
        link_event = next(item for item in document["events"] if item["snapshot_id"] is not None)
        link_event["occurred_at"] = "2026-08-12T01:15:00Z"
        document["records"][0]["updated_at"] = link_event["occurred_at"]
        document["updated_at"] = link_event["occurred_at"]
        follow_bytes = (json.dumps(document, indent=2, sort_keys=True) + "\n").encode()
        members[FOLLOW_THROUGH_FILENAME] = follow_bytes
        _update_member_digest(manifest, FOLLOW_THROUGH_FILENAME, follow_bytes)
        members["manifest.json"] = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
        return members

    _rewrite_backup(original, tampered, move_link_before_snapshot)

    with pytest.raises(SchemaError, match="cannot precede snapshot creation"):
        inspect_workspace_backup(tampered)


def test_backup_rejects_same_unrelated_snapshot_scope_after_digest_rewrite(
    tmp_path: Path,
) -> None:
    workspace_store, follow_store = _workspace_with_follow_through(tmp_path)
    valid_baseline, _ = save_workspace_snapshot(
        workspace_store,
        node_id="human",
        label="Valid baseline",
        created_at="2026-08-12T01:10:00Z",
    )
    valid_follow_up, _ = save_workspace_snapshot(
        workspace_store,
        node_id="human",
        label="Valid follow-up",
        created_at="2026-08-12T01:20:00Z",
    )
    unrelated_baseline, _ = save_workspace_snapshot(
        workspace_store,
        node_id="first_project",
        label="Unrelated baseline",
        created_at="2026-08-12T01:15:00Z",
    )
    unrelated_follow_up, _ = save_workspace_snapshot(
        workspace_store,
        node_id="first_project",
        label="Unrelated follow-up",
        created_at="2026-08-12T01:25:00Z",
    )
    service = WorkspaceFollowThroughService(follow_store)
    service.link_snapshot(
        "follow_001",
        valid_baseline.snapshot_id,
        slot="baseline",
        expected_revision=2,
        occurred_at="2026-08-12T02:00:00Z",
    )
    service.link_snapshot(
        "follow_001",
        valid_follow_up.snapshot_id,
        slot="follow_up",
        expected_revision=3,
        occurred_at="2026-08-12T03:00:00Z",
    )
    original = tmp_path / "original.zip"
    tampered = tmp_path / "same-unrelated-node.zip"
    create_workspace_backup(workspace_store, original, created_at="2026-08-12T04:00:00Z")

    def redirect_links(members: dict[str, bytes]) -> dict[str, bytes]:
        manifest = json.loads(members["manifest.json"])
        document = json.loads(members[FOLLOW_THROUGH_FILENAME])
        record = document["records"][0]
        record["baseline_snapshot_id"] = unrelated_baseline.snapshot_id
        record["follow_up_snapshot_id"] = unrelated_follow_up.snapshot_id
        link_events = [event for event in document["events"] if event["snapshot_id"] is not None]
        link_events[0]["snapshot_id"] = unrelated_baseline.snapshot_id
        link_events[1]["snapshot_id"] = unrelated_follow_up.snapshot_id
        follow_bytes = (json.dumps(document, indent=2, sort_keys=True) + "\n").encode()
        members[FOLLOW_THROUGH_FILENAME] = follow_bytes
        _update_member_digest(manifest, FOLLOW_THROUGH_FILENAME, follow_bytes)
        members["manifest.json"] = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
        return members

    _rewrite_backup(original, tampered, redirect_links)

    with pytest.raises(SchemaError, match="invalid link-time scope provenance"):
        inspect_workspace_backup(tampered)


def test_backup_rejects_follow_up_event_before_baseline_after_digest_rewrite(
    tmp_path: Path,
) -> None:
    workspace_store, follow_store = _workspace_with_follow_through(tmp_path)
    baseline, _ = save_workspace_snapshot(
        workspace_store,
        node_id="human",
        label="Baseline",
        created_at="2026-08-12T01:10:00Z",
    )
    follow_up, _ = save_workspace_snapshot(
        workspace_store,
        node_id="human",
        label="Follow-up",
        created_at="2026-08-12T01:20:00Z",
    )
    service = WorkspaceFollowThroughService(follow_store)
    service.link_snapshot(
        "follow_001",
        baseline.snapshot_id,
        slot="baseline",
        expected_revision=2,
        occurred_at="2026-08-12T02:00:00Z",
    )
    service.link_snapshot(
        "follow_001",
        follow_up.snapshot_id,
        slot="follow_up",
        expected_revision=3,
        occurred_at="2026-08-12T03:00:00Z",
    )
    original = tmp_path / "original-order.zip"
    tampered = tmp_path / "follow-up-first.zip"
    create_workspace_backup(workspace_store, original, created_at="2026-08-12T04:00:00Z")

    def swap_link_slots(members: dict[str, bytes]) -> dict[str, bytes]:
        manifest = json.loads(members["manifest.json"])
        document = json.loads(members[FOLLOW_THROUGH_FILENAME])
        link_events = [event for event in document["events"] if event["snapshot_id"] is not None]
        baseline_event, follow_up_event = link_events
        baseline_event["changed_fields"] = ["follow_up_snapshot_id"]
        baseline_event["snapshot_id"] = follow_up.snapshot_id
        follow_up_event["changed_fields"] = ["baseline_snapshot_id"]
        follow_up_event["snapshot_id"] = baseline.snapshot_id
        follow_bytes = (json.dumps(document, indent=2, sort_keys=True) + "\n").encode()
        members[FOLLOW_THROUGH_FILENAME] = follow_bytes
        _update_member_digest(manifest, FOLLOW_THROUGH_FILENAME, follow_bytes)
        members["manifest.json"] = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
        return members

    _rewrite_backup(original, tampered, swap_link_slots)

    with pytest.raises(SchemaError, match="follow-up before its baseline"):
        inspect_workspace_backup(tampered)


def test_backup_rejects_snapshot_filename_that_disagrees_with_embedded_id(
    tmp_path: Path,
) -> None:
    workspace_store, _follow_store = _workspace_with_follow_through(tmp_path)
    save_workspace_snapshot(
        workspace_store,
        node_id="human",
        label="Integrity baseline",
        created_at="2026-08-12T01:30:00Z",
    )
    original = tmp_path / "original.zip"
    tampered = tmp_path / "renamed-snapshot.zip"
    create_workspace_backup(workspace_store, original, created_at="2026-08-12T02:00:00Z")

    def rename_snapshot(members: dict[str, bytes]) -> dict[str, bytes]:
        manifest = json.loads(members["manifest.json"])
        original_name = next(name for name in members if name.startswith("snapshots/"))
        renamed = "snapshots/wrong_snapshot_id.json"
        snapshot_bytes = members.pop(original_name)
        _manifest_member(manifest, original_name)["path"] = renamed
        members["manifest.json"] = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
        members[renamed] = snapshot_bytes
        return members

    _rewrite_backup(original, tampered, rename_snapshot)

    with pytest.raises(SchemaError, match="filename does not match embedded snapshot_id"):
        inspect_workspace_backup(tampered)


def test_backup_rejects_duplicate_embedded_snapshot_ids(tmp_path: Path) -> None:
    workspace_store, _follow_store = _workspace_with_follow_through(tmp_path)
    save_workspace_snapshot(
        workspace_store,
        node_id="human",
        label="Integrity baseline",
        created_at="2026-08-12T01:30:00Z",
    )
    original = tmp_path / "original.zip"
    tampered = tmp_path / "duplicate-snapshot.zip"
    create_workspace_backup(workspace_store, original, created_at="2026-08-12T02:00:00Z")

    def duplicate_snapshot(members: dict[str, bytes]) -> dict[str, bytes]:
        manifest = json.loads(members["manifest.json"])
        original_name = next(name for name in members if name.startswith("snapshots/"))
        duplicate_name = "snapshots/zz_duplicate_snapshot.json"
        snapshot_bytes = members[original_name]
        manifest["snapshot_count"] = 2
        manifest["members"].append(
            {
                "path": duplicate_name,
                "size": len(snapshot_bytes),
                "sha256": hashlib.sha256(snapshot_bytes).hexdigest().upper(),
            }
        )
        members["manifest.json"] = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
        members[duplicate_name] = snapshot_bytes
        return members

    _rewrite_backup(original, tampered, duplicate_snapshot)

    with pytest.raises(SchemaError, match="duplicate embedded snapshot_id"):
        inspect_workspace_backup(tampered)


def test_backup_rejects_snapshot_with_future_workspace_revision(tmp_path: Path) -> None:
    workspace_store, _follow_store = _workspace_with_follow_through(tmp_path)
    save_workspace_snapshot(
        workspace_store,
        node_id="human",
        label="Integrity baseline",
        created_at="2026-08-12T01:30:00Z",
    )
    original = tmp_path / "original.zip"
    tampered = tmp_path / "future-snapshot.zip"
    create_workspace_backup(workspace_store, original, created_at="2026-08-12T02:00:00Z")

    def advance_snapshot(members: dict[str, bytes]) -> dict[str, bytes]:
        manifest = json.loads(members["manifest.json"])
        snapshot_name = next(name for name in members if name.startswith("snapshots/"))
        snapshot = json.loads(members[snapshot_name])
        snapshot["workspace_revision"] += 1
        snapshot["scorecard"]["workspace_revision"] += 1
        snapshot_bytes = (json.dumps(snapshot, indent=2, sort_keys=True) + "\n").encode()
        members[snapshot_name] = snapshot_bytes
        _update_member_digest(manifest, snapshot_name, snapshot_bytes)
        members["manifest.json"] = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
        return members

    _rewrite_backup(original, tampered, advance_snapshot)

    with pytest.raises(SchemaError, match="future workspace revision"):
        inspect_workspace_backup(tampered)


def test_templates_and_packs_remain_definition_only(tmp_path: Path) -> None:
    workspace_store, _follow_store = _workspace_with_follow_through(tmp_path)
    workspace = workspace_store.load()[0]
    template = export_workspace_template(
        workspace,
        node_id="first_project",
        title="Project template",
        created_at="2026-08-12T02:00:00Z",
    )
    pack = export_workspace_pack(
        workspace,
        node_ids=("first_project",),
        pack_id="project_pack",
        pack_version="1.0.0",
        title="Project pack",
        purpose="Reuse definitions only.",
        limitations=("Structural content only.",),
        created_at="2026-08-12T02:00:00Z",
    )

    for document in (template, pack):
        rendered = json.dumps(document, sort_keys=True)
        assert "follow-through" not in rendered
        assert "follow_through" not in rendered
        assert '"records"' not in rendered
        assert '"events"' not in rendered
        assert '"observations"' not in rendered
