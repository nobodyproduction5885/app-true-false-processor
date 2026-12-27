from __future__ import annotations

import hashlib
import json

import pytest

from true_false_processor.schema import SchemaError
from true_false_processor.truth_validation import parse_truth_ledger_json


def test_strict_json_rejects_duplicates_nonfinite_invalid_utf8_and_oversize(
    truth_service: object,
) -> None:
    del truth_service
    with pytest.raises(SchemaError, match="duplicate"):
        parse_truth_ledger_json('{"ledger_id":"safe","ledger_id":"other"}')
    with pytest.raises(SchemaError, match="non-finite"):
        parse_truth_ledger_json('{"value":NaN}')
    with pytest.raises(SchemaError, match="strict UTF-8"):
        parse_truth_ledger_json(b"\xff")
    with pytest.raises(SchemaError, match="size limit"):
        parse_truth_ledger_json(b" " * (16 * 1024 * 1024 + 1))


def test_safe_diagnostic_does_not_echo_statement_or_arbitrary_key(truth_service: object) -> None:
    service = truth_service
    document = service.store.load().to_dict()  # type: ignore[attr-defined]
    document["truths"] = [
        {
            "id": "safe.id",
            "statement": "PRIVATE SENTENCE MUST NOT ECHO",
            "context": [],
            "domain_path": ["private-domain-key"],
            "order": True,
            "default_change_control": "editable",
            "archived": False,
        }
    ]
    with pytest.raises(SchemaError) as caught:
        parse_truth_ledger_json(json.dumps(document))
    rendered = str(caught.value)
    assert "PRIVATE SENTENCE" not in rendered
    assert "private-domain-key" not in rendered


def test_event_hash_tampering_is_rejected(truth_service: object) -> None:
    document = truth_service.store.load().to_dict()  # type: ignore[attr-defined]
    document["events"][0]["content_hash"] = "sha256:" + "0" * 64
    with pytest.raises(SchemaError, match="content hash"):
        parse_truth_ledger_json(json.dumps(document))


def test_nested_private_event_state_is_rejected(truth_service: object) -> None:
    document = truth_service.store.load().to_dict()  # type: ignore[attr-defined]
    event = document["events"][0]
    event["before"] = {
        "entity": "truth_bundle",
        "record": {"truth": {"local_path": "synthetic-private-path"}},
    }
    payload = dict(event)
    payload.pop("content_hash")
    encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    event["content_hash"] = "sha256:" + hashlib.sha256(encoded).hexdigest().upper()
    with pytest.raises(SchemaError, match="private field"):
        parse_truth_ledger_json(json.dumps(document))
