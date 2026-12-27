from __future__ import annotations

import http.client
import json
import subprocess
import threading
from pathlib import Path

import yaml

from true_false_processor.truth_bindings import (
    TruthBinding,
    TruthBindingStore,
    materialize_truth_binding,
)
from true_false_processor.truth_models import RepositoryIdentity
from true_false_processor.truth_service import TruthService
from true_false_processor.workspace_server import create_workspace_server
from true_false_processor.workspace_store import WorkspaceStore


def _get(port: int, path: str) -> tuple[int, dict[str, object]]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    connection.request("GET", path)
    response = connection.getresponse()
    payload = json.loads(response.read())
    connection.close()
    return response.status, payload


def test_server_startup_detects_offline_edit_before_manual_sync(
    populated_truth_service: TruthService, tmp_path: Path
) -> None:
    repository = tmp_path / "repository"
    subprocess.run(["git", "init", "-b", "feat/snake", str(repository)], check=True)
    bindings = TruthBindingStore(tmp_path / "truth-bindings.local.json")
    binding = TruthBinding(
        "arcade",
        "project.arcade",
        repository,
        RepositoryIdentity("local", "synthetic/repository"),
    )
    bindings.add(populated_truth_service.store.load(), binding)
    materialize_truth_binding(populated_truth_service.store.load(), bindings, binding)
    projection_path = repository / ".truth"
    projection = yaml.safe_load(projection_path.read_text(encoding="utf-8"))
    projection["scopes"]["project"]["product.identity"][0]["statement"] = (
        "This repository is an offline-edited arcade."
    )
    projection_path.write_text(yaml.safe_dump(projection, sort_keys=False), encoding="utf-8")
    assignments_before = populated_truth_service.store.load().assignments

    workspace = WorkspaceStore(tmp_path / "workspace")
    workspace.initialize(profile="minimal")
    server = create_workspace_server(
        workspace,
        port=0,
        truth_store=populated_truth_service.store,
        truth_binding_store=bindings,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = int(server.server_address[1])
        status, proposals = _get(port, "/api/truth/proposals")
        assert status == 200
        assert len([item for item in proposals["proposals"] if item["status"] == "pending"]) == 1
        status, materialization = _get(port, "/api/truth/materialization")
        assert status == 200
        assert materialization["bindings"][0]["state"]["reconciliation_status"] == "pending"
        assert materialization["bindings"][0]["state"]["status"] == ("pending_external_change")
        assert populated_truth_service.store.load().assignments == assignments_before
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


def test_one_startup_conflict_does_not_prevent_server_reads(
    populated_truth_service: TruthService, tmp_path: Path
) -> None:
    repository = tmp_path / "repository"
    subprocess.run(["git", "init", "-b", "feat/snake", str(repository)], check=True)
    bindings = TruthBindingStore(tmp_path / "truth-bindings.local.json")
    binding = TruthBinding(
        "arcade",
        "project.arcade",
        repository,
        RepositoryIdentity("local", "synthetic/repository"),
    )
    bindings.add(populated_truth_service.store.load(), binding)
    materialize_truth_binding(populated_truth_service.store.load(), bindings, binding)
    (repository / ".truth").write_text("scopes: [", encoding="utf-8")
    workspace = WorkspaceStore(tmp_path / "workspace")
    workspace.initialize(profile="minimal")
    server = create_workspace_server(
        workspace,
        port=0,
        truth_store=populated_truth_service.store,
        truth_binding_store=bindings,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, state = _get(int(server.server_address[1]), "/api/truth/state")
        assert status == 200 and state["ledger_id"] == "synthetic.context"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
