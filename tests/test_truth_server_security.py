from __future__ import annotations

import http.client
import threading
from pathlib import Path

from true_false_processor.truth_store import TruthLedgerStore
from true_false_processor.workspace_server import create_workspace_server
from true_false_processor.workspace_store import WorkspaceStore


def _raw_post(port: int, body: bytes, headers: dict[str, str]) -> tuple[int, bytes]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    connection.request("POST", "/api/truth/preview", body=body, headers=headers)
    response = connection.getresponse()
    content = response.read()
    connection.close()
    return response.status, content


def test_truth_http_rejects_cross_origin_duplicate_nonfinite_and_non_json_without_mutation(
    tmp_path: Path,
) -> None:
    workspace = WorkspaceStore(tmp_path / "workspace")
    workspace.initialize(profile="minimal")
    truth = TruthLedgerStore(tmp_path / "ledger")
    truth.initialize("synthetic.security")
    server = create_workspace_server(workspace, host="127.0.0.1", port=0, truth_store=truth)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = int(server.server_address[1])
    before = truth.read_bytes()
    try:
        status, _ = _raw_post(
            port,
            b"{}",
            {"Content-Type": "application/json", "Origin": "https://external.invalid"},
        )
        assert status == 403
        status, content = _raw_post(
            port,
            b'{"operation":{},"operation":{}}',
            {"Content-Type": "application/json"},
        )
        assert status == 400 and content == b'{\n  "error": "truth request is invalid"\n}\n'
        status, content = _raw_post(
            port,
            b'{"operation":{"payload":{"order":NaN}}}',
            {"Content-Type": "application/json"},
        )
        assert status == 400 and b"NaN" not in content
        status, _ = _raw_post(port, b"{}", {"Content-Type": "text/plain"})
        assert status == 400
        assert truth.read_bytes() == before
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
