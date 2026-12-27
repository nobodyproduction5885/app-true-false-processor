from __future__ import annotations

import shutil
from pathlib import Path

from true_false_processor.workspace_store import WorkspaceStore

ROOT = Path(__file__).resolve().parents[1]


def test_opening_historical_workspace_does_not_create_or_invent_ledger(tmp_path: Path) -> None:
    shutil.copy(ROOT / "tests/fixtures/workspace-v020.json", tmp_path / "workspace.json")
    shutil.copy(ROOT / "tests/fixtures/responses-v030.json", tmp_path / "responses.json")
    workspace_before = (tmp_path / "workspace.json").read_bytes()
    responses_before = (tmp_path / "responses.json").read_bytes()
    WorkspaceStore(tmp_path).load()
    assert not (tmp_path / "truth-ledger.json").exists()
    assert (tmp_path / "workspace.json").read_bytes() == workspace_before
    assert (tmp_path / "responses.json").read_bytes() == responses_before
