from __future__ import annotations

import http.client
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from true_false_processor.cli import build_parser, main
from true_false_processor.truth_agent import preview_truth_plan
from true_false_processor.truth_plans import TruthOperationPlan
from true_false_processor.truth_service import TruthService
from true_false_processor.workspace_server import create_workspace_server
from true_false_processor.workspace_store import WorkspaceStore


@pytest.fixture
def plan_port(sealed_plan_service: TruthService, tmp_path: Path) -> Iterator[int]:
    workspace = WorkspaceStore(tmp_path / "workspace")
    workspace.initialize(profile="minimal")
    server = create_workspace_server(workspace, port=0, truth_store=sealed_plan_service.store)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield int(server.server_address[1])
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


def _post(
    port: int,
    route: str,
    payload: dict[str, Any],
    *,
    browser: bool = False,
    origin: str | None = None,
) -> tuple[int, dict[str, Any]]:
    headers = {"Content-Type": "application/json"}
    if browser:
        headers.update(
            {
                "Origin": origin or f"http://127.0.0.1:{port}",
                "Sec-Fetch-Site": "same-origin",
                "Sec-Fetch-Mode": "cors",
            }
        )
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request("POST", "/api/truth/" + route, json.dumps(payload), headers)
    response = connection.getresponse()
    document = json.loads(response.read())
    connection.close()
    return response.status, document


def test_whole_plan_http_challenge_wrong_phrase_cancel_no_authority_and_single_commit(
    plan_port: int,
    sealed_plan_service: TruthService,
    sealed_plan: TruthOperationPlan,
) -> None:
    port = plan_port
    before = sealed_plan_service.store.read_bytes()
    raw = sealed_plan.to_dict()
    status, preview = _post(port, "plan/preview", {"plan": raw})
    assert status == 200 and len(preview["operation_changes"]) == 7
    assert "repository_path" not in json.dumps(preview)
    request = {"plan": raw, "fingerprint": preview["fingerprint"]}
    status, _ = _post(port, "plan/apply", request)
    assert status == 403
    challenge_request = {"kind": "plan", **request}
    status, _ = _post(port, "owner/challenge", challenge_request)
    assert status == 403
    status, _ = _post(
        port, "owner/challenge", challenge_request, browser=True, origin="https://evil.invalid"
    )
    assert status == 403
    status, challenge = _post(port, "owner/challenge", challenge_request, browser=True)
    assert status == 201
    status, _ = _post(
        port,
        "owner/confirm",
        {"challenge_id": challenge["challenge_id"], "confirmation_text": "wrong phrase"},
        browser=True,
    )
    assert status == 403
    status, _ = _post(
        port,
        "owner/confirm",
        {
            "challenge_id": challenge["challenge_id"],
            "confirmation_text": challenge["confirmation_text"],
        },
        browser=True,
    )
    assert status == 403
    # Cancelling a displayed challenge performs no confirmation or apply request.
    status, _ = _post(port, "owner/challenge", challenge_request, browser=True)
    assert status == 201 and sealed_plan_service.store.read_bytes() == before
    status, challenge = _post(port, "owner/challenge", challenge_request, browser=True)
    assert status == 201
    status, confirmed = _post(
        port,
        "owner/confirm",
        {
            "challenge_id": challenge["challenge_id"],
            "confirmation_text": challenge["confirmation_text"],
        },
        browser=True,
    )
    assert status == 200
    status, applied = _post(port, "plan/apply", {**request, **confirmed}, browser=True)
    assert status == 200 and applied["revision"] == 10
    assert len(sealed_plan_service.store.load().assignments) == 7
    committed = sealed_plan_service.store.read_bytes()
    assert confirmed["owner_token"].encode() not in committed
    assert challenge["confirmation_text"].encode() not in committed
    status, _ = _post(port, "plan/apply", {**request, **confirmed}, browser=True)
    assert status == 409 and sealed_plan_service.store.read_bytes() == committed


def test_http_plan_rejects_authority_fields_and_stale_fingerprint_without_writes(
    plan_port: int,
    sealed_plan_service: TruthService,
    sealed_plan: TruthOperationPlan,
) -> None:
    before = sealed_plan_service.store.read_bytes()
    for extra in ({"owner_confirmed": True}, {"owner_authorized": True}, {"path": "private-path"}):
        status, error = _post(
            plan_port, "plan/preview", {"plan": {**sealed_plan.to_dict(), **extra}}
        )
        assert status == 400 and "private-path" not in json.dumps(error)
    status, _ = _post(
        plan_port, "plan/apply", {"plan": sealed_plan.to_dict(), "fingerprint": "changed"}
    )
    assert status == 409
    assert sealed_plan_service.store.read_bytes() == before


def test_plan_http_supports_aggregate_body_larger_than_one_primitive(
    plan_port: int,
    sealed_plan_service: TruthService,
) -> None:
    plan = {
        "plan_id": "plan.large",
        "expected_revision": 9,
        "operations": [
            {
                "kind": "create_truth",
                "operation_id": f"large{i}",
                "truth_id": f"large.truth{i}",
                "payload": {
                    "statement": "A bounded large review.",
                    "context": [f"context{index:02}" + "x" * 480 for index in range(32)],
                },
            }
            for i in range(5)
        ],
    }
    assert len(json.dumps(plan).encode()) > 64 * 1024
    before = sealed_plan_service.store.read_bytes()
    status, preview = _post(plan_port, "plan/preview", {"plan": plan})
    assert status == 200 and len(preview["operation_changes"]) == 5
    assert sealed_plan_service.store.read_bytes() == before


def test_cli_and_agent_can_preview_but_cannot_manufacture_plan_authority(
    sealed_plan_service: TruthService,
    sealed_plan: TruthOperationPlan,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(sealed_plan.to_dict()), encoding="utf-8")
    argv = ["truth", "plan", str(sealed_plan_service.store.path.parent), "preview", str(plan_path)]
    assert main(argv) == 0
    preview = json.loads(capsys.readouterr().out)
    assert (
        preview_truth_plan(sealed_plan_service, sealed_plan.to_dict())["fingerprint"]
        == preview["fingerprint"]
    )
    before = sealed_plan_service.store.read_bytes()
    argv[3] = "apply"
    with pytest.raises(SystemExit) as denied:
        main([*argv, "--fingerprint", preview["fingerprint"]])
    assert denied.value.code == 2
    assert sealed_plan_service.store.read_bytes() == before
    for flag in ("--force-owner", "--owner-authorized", "--owner-token"):
        with pytest.raises(SystemExit):
            build_parser().parse_args([*argv, flag, "true"])
