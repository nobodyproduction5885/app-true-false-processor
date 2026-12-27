from __future__ import annotations

import http.client
import json
import subprocess
import threading
from pathlib import Path
from typing import Any

import yaml

from true_false_processor.truth_bindings import (
    TruthBinding,
    TruthBindingStore,
    materialize_truth_binding,
)
from true_false_processor.truth_models import RepositoryIdentity
from true_false_processor.truth_operations import TruthOperation, TruthOperationKind
from true_false_processor.truth_service import TruthService
from true_false_processor.truth_store import TruthLedgerStore
from true_false_processor.truth_sync import sync_truth_binding
from true_false_processor.workspace_server import create_workspace_server
from true_false_processor.workspace_store import WorkspaceStore


def _request(
    port: int,
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    *,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any], dict[str, str]]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    body = json.dumps(payload) if payload is not None else None
    request_headers = dict(headers or {})
    if payload is not None:
        request_headers.setdefault("Content-Type", "application/json")
    connection.request(method, path, body=body, headers=request_headers)
    response = connection.getresponse()
    document = json.loads(response.read())
    response_headers = {key.casefold(): value for key, value in response.getheaders()}
    connection.close()
    return response.status, document, response_headers


def test_fixed_truth_routes_preview_apply_and_stale_conflict(tmp_path: Path) -> None:
    workspace = WorkspaceStore(tmp_path / "workspace")
    workspace.initialize(profile="minimal")
    truth = TruthLedgerStore(tmp_path / "ledger")
    truth.initialize("synthetic.http")
    server = create_workspace_server(workspace, host="127.0.0.1", port=0, truth_store=truth)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = int(server.server_address[1])
    try:
        status, state, headers = _request(port, "GET", "/api/truth/state")
        assert status == 200
        assert state["ledger_id"] == "synthetic.http"
        assert headers["cache-control"] == "no-store"
        assert "default-src 'self'" in headers["content-security-policy"]

        operation = TruthOperation.create(
            TruthOperationKind.CREATE_TRUTH,
            truth_id="feature.http",
            payload={"statement": "HTTP feature is enabled.", "domain_path": ["feature"]},
        )
        status, preview, _ = _request(
            port, "POST", "/api/truth/preview", {"operation": operation.to_dict()}
        )
        assert status == 200
        status, applied, _ = _request(
            port,
            "POST",
            "/api/truth/apply",
            {
                "operation": operation.to_dict(),
                "expected_revision": preview["expected_revision"],
                "fingerprint": preview["fingerprint"],
            },
        )
        assert status == 200 and applied["revision"] == 2
        before = truth.read_bytes()
        status, error, _ = _request(
            port,
            "POST",
            "/api/truth/apply",
            {
                "operation": operation.to_dict(),
                "expected_revision": preview["expected_revision"],
                "fingerprint": preview["fingerprint"],
            },
        )
        assert status == 409 and error["error"] == "truth preview conflict"
        assert truth.read_bytes() == before
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


def test_workspace_server_without_truth_configuration_preserves_existing_startup(
    tmp_path: Path,
) -> None:
    workspace = WorkspaceStore(tmp_path / "workspace")
    workspace.initialize(profile="minimal")
    server = create_workspace_server(workspace, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, _, _ = _request(int(server.server_address[1]), "GET", "/api/health")
        assert status == 200
        status, error, _ = _request(int(server.server_address[1]), "GET", "/api/truth/state")
        assert status == 404 and error == {"error": "not found"}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


def test_http_stale_proposal_rejection_returns_409_and_preserves_every_file(
    tmp_path: Path,
    populated_truth_service: TruthService,
) -> None:
    repository = tmp_path / "repository"
    repository.mkdir()
    subprocess.run(
        ["git", "init", "-b", "feat/snake", str(repository)],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "-C", str(repository), "config", "user.name", "HTTP Contract"],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "-C", str(repository), "config", "user.email", "http.invalid"],
        check=True,
        capture_output=True,
        text=True,
    )
    workspace_file = repository / "README.md"
    workspace_file.write_text("# HTTP rejection fixture\n", encoding="utf-8")
    subprocess.run(
        ["git", "-C", str(repository), "add", "README.md"],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "-C", str(repository), "commit", "-m", "test: initialize fixture"],
        check=True,
        capture_output=True,
        text=True,
    )
    binding_store = TruthBindingStore(tmp_path / "bindings")
    binding = TruthBinding(
        "http-binding",
        "project.arcade",
        repository,
        RepositoryIdentity("local", "synthetic/http-rejection-fixture"),
    )
    binding_store.add(populated_truth_service.store.load(), binding)
    persisted_binding = binding_store.bindings(ledger_id=populated_truth_service.store.load().id)[0]
    materialize_truth_binding(
        populated_truth_service.store.load(), binding_store, persisted_binding
    )
    projection_path = repository / ".truth"
    projection = yaml.safe_load(projection_path.read_text(encoding="utf-8"))
    block = projection["scopes"]["project"]["product.identity"][0]
    block["statement"] = "The HTTP proposal has an exact first edit."
    projection_path.write_text(yaml.safe_dump(projection, sort_keys=False), encoding="utf-8")
    service = TruthService(populated_truth_service.store, binding_store)
    sync = sync_truth_binding(service, binding_store, persisted_binding)
    assert len(sync.proposal_ids) == 1
    proposal_id = sync.proposal_ids[0]

    workspace = WorkspaceStore(tmp_path / "workspace")
    workspace.initialize(profile="minimal")
    server = create_workspace_server(
        workspace,
        host="127.0.0.1",
        port=0,
        truth_store=populated_truth_service.store,
        truth_binding_store=binding_store,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = int(server.server_address[1])
    try:
        status, preview, _ = _request(
            port,
            "POST",
            "/api/truth/proposal/reject/preview",
            {"proposal_id": proposal_id},
        )
        assert status == 200
        projection_path.write_bytes(
            projection_path.read_bytes() + b"\n# changed after rejection preview\n"
        )
        ledger_before = populated_truth_service.store.read_bytes()
        bindings_before = binding_store.path.read_bytes()
        projection_before = projection_path.read_bytes()
        workspace_before = workspace_file.read_bytes()
        status, error, _ = _request(
            port,
            "POST",
            "/api/truth/proposal/reject",
            {
                "proposal_id": proposal_id,
                "expected_revision": preview["expected_revision"],
                "fingerprint": preview["fingerprint"],
            },
        )
        assert status == 409 and error["error"] == "truth preview conflict"
        assert populated_truth_service.store.read_bytes() == ledger_before
        assert binding_store.path.read_bytes() == bindings_before
        assert projection_path.read_bytes() == projection_before
        assert workspace_file.read_bytes() == workspace_before
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
