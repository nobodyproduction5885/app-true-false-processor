from __future__ import annotations

from pathlib import Path

from jsonschema import Draft202012Validator

from true_false_processor.schema import (
    load_schema,
    load_truth_ledger_schema,
    load_truth_projection_schema,
)

ROOT = Path(__file__).resolve().parents[1]


def test_public_schema_registry_and_package_contract_include_both_truth_schemas() -> None:
    ledger = load_truth_ledger_schema()
    projection = load_truth_projection_schema()
    Draft202012Validator.check_schema(ledger)
    Draft202012Validator.check_schema(projection)
    ledger["title"] = "mutated"
    assert load_schema("truth-ledger")["title"] != "mutated"
    assert load_schema("truth-projection")["properties"]["schema"]["const"] == (
        "nobodyworld.truth/effective-v1"
    )
    verifier = (ROOT / "scripts/verify_release_candidate.py").read_text(encoding="utf-8")
    assert "truth-ledger-v1.schema.json" in verifier
    assert "truth-projection-v1.schema.json" in verifier
    assert "publication_authorized" in verifier
