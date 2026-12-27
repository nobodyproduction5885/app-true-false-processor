from __future__ import annotations

import http.client
import json
import threading
from pathlib import Path
from typing import Any

import pytest

from true_false_processor import truth_agent
from true_false_processor.cli import build_parser
from true_false_processor.truth_authorization import TruthOwnerAuthorizationError
from true_false_processor.truth_operations import (
    TruthOperation,
    TruthOperationError,
    TruthOperationKind,
    parse_truth_operation,
)
from true_false_processor.truth_service import TruthService
from true_false_processor.truth_store import TruthLedgerStore
from true_false_processor.workspace_server import create_workspace_server
from true_false_processor.workspace_store import WorkspaceStore


def _owner_token(service: TruthService, operation: TruthOperation) -> tuple[str, str, int]:
    preview = service.preview(operation)
    context = service.owner_authorization_context(
        operation,
        expected_revision=preview.expected_revision,
        fingerprint=preview.fingerprint,
    )
    challenge = service.owner_authorization.issue(context)
    token = service.owner_authorization.confirm(challenge.challenge_id, challenge.confirmation_text)
    return token, preview.fingerprint, preview.expected_revision


def test_owner_token_is_bound_single_use_and_failed_use_consumes(
    populated_truth_service: TruthService,
) -> None:
    operation = TruthOperation.create(
        TruthOperationKind.ASSIGN_FALSE,
        truth_id="product.identity.arcade",
        scope_id="project.arcade",
    )
    before = populated_truth_service.store.read_bytes()
    preview = populated_truth_service.preview(operation)
    assert preview.requires_owner_authorization is True
    with pytest.raises(TruthOwnerAuthorizationError):
        populated_truth_service.apply(
            operation,
            expected_revision=preview.expected_revision,
            fingerprint=preview.fingerprint,
        )
    assert populated_truth_service.store.read_bytes() == before

    token, fingerprint, revision = _owner_token(populated_truth_service, operation)
    other = TruthOperation.create(
        TruthOperationKind.ASSIGN_FALSE,
        truth_id="product.identity.arcade",
        scope_id="project.arcade",
    )
    other_preview = populated_truth_service.preview(other)
    with pytest.raises(TruthOwnerAuthorizationError):
        populated_truth_service.apply(
            other,
            expected_revision=other_preview.expected_revision,
            fingerprint=other_preview.fingerprint,
            owner_token=token,
        )
    with pytest.raises(TruthOwnerAuthorizationError):
        populated_truth_service.apply(
            operation,
            expected_revision=revision,
            fingerprint=fingerprint,
            owner_token=token,
        )
    assert populated_truth_service.store.read_bytes() == before


def test_operation_json_cannot_supply_owner_confirmation_or_event_time() -> None:
    raw = TruthOperation.create(TruthOperationKind.CREATE_TRUTH).to_dict()
    with pytest.raises(TruthOperationError):
        parse_truth_operation({**raw, "owner_confirmed": True})
    with pytest.raises(TruthOperationError):
        parse_truth_operation({**raw, "occurred_at": "2999-01-01T00:00:00Z"})


def test_cli_and_agent_surfaces_cannot_mint_owner_authority() -> None:
    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(
            [
                "truth",
                "assign",
                "--directory",
                "synthetic",
                "product.identity.arcade",
                "project.arcade",
                "false",
                "--owner-confirmed",
            ]
        )
    assert not hasattr(truth_agent, "accept_truth_change")
    assert not hasattr(truth_agent, "set_owner_truth")


def _request(
    port: int,
    path: str,
    payload: dict[str, Any],
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    body = json.dumps(payload)
    request_headers = {"Content-Type": "application/json", **(headers or {})}
    connection.request("POST", path, body=body, headers=request_headers)
    response = connection.getresponse()
    document = json.loads(response.read())
    connection.close()
    return response.status, document


def test_owner_challenge_requires_same_origin_browser_headers(tmp_path: Path) -> None:
    workspace = WorkspaceStore(tmp_path / "workspace")
    workspace.initialize(profile="minimal")
    truth = TruthLedgerStore(tmp_path / "ledger")
    truth.initialize("synthetic.owner.http")
    server = create_workspace_server(workspace, port=0, truth_store=truth)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = int(server.server_address[1])
    try:
        operation = TruthOperation.create(
            TruthOperationKind.CREATE_TRUTH,
            truth_id="owner.http",
            payload={"statement": "Owner HTTP truth is active.", "domain_path": ["owner"]},
        )
        status, preview = _request(port, "/api/truth/preview", {"operation": operation.to_dict()})
        assert status == 200
        challenge_payload = {
            "kind": "operation",
            "operation": operation.to_dict(),
            "expected_revision": preview["expected_revision"],
            "fingerprint": preview["fingerprint"],
        }
        status, _ = _request(port, "/api/truth/owner/challenge", challenge_payload)
        assert status == 403
        status, _ = _request(
            port,
            "/api/truth/owner/challenge",
            challenge_payload,
            {"Origin": f"http://127.0.0.1:{port}"},
        )
        assert status == 403
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
