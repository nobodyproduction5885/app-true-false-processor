from __future__ import annotations

import json
from pathlib import Path

from true_false_processor.cli import main
from true_false_processor.truth_operations import TruthOperation, TruthOperationKind


def test_truth_cli_init_preview_apply_resolve_and_schema_export(
    tmp_path: Path, capsys: object
) -> None:
    ledger = tmp_path / "ledger"
    assert main(["truth", "init", str(ledger), "--ledger-id", "synthetic.cli"]) == 0
    capsys.readouterr()  # type: ignore[attr-defined]
    operation = TruthOperation.create(
        TruthOperationKind.CREATE_TRUTH,
        truth_id="feature.cli",
        payload={"statement": "CLI feature is enabled.", "domain_path": ["feature"]},
    )
    operation_path = tmp_path / "operation.json"
    operation_path.write_text(json.dumps(operation.to_dict()), encoding="utf-8")
    assert main(["truth", "preview", str(ledger), str(operation_path)]) == 0
    preview = json.loads(capsys.readouterr().out)  # type: ignore[attr-defined]
    assert (
        main(
            [
                "truth",
                "apply",
                str(ledger),
                str(operation_path),
                "--expected-revision",
                str(preview["expected_revision"]),
                "--fingerprint",
                preview["fingerprint"],
            ]
        )
        == 0
    )
    capsys.readouterr()  # type: ignore[attr-defined]
    assert main(["truth", "resolve", str(ledger), "global", "--format", "markdown"]) == 0
    assert "Resolved truths" in capsys.readouterr().out  # type: ignore[attr-defined]
    schema_path = tmp_path / "truth-ledger.schema.json"
    assert main(["schema", "truth-ledger", "--output", str(schema_path)]) == 0
    assert json.loads(schema_path.read_text(encoding="utf-8"))["title"].startswith(
        "True/False Processor Boolean"
    )
