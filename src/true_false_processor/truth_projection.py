from __future__ import annotations

import hashlib
import json
import re
from collections import OrderedDict
from typing import Any, cast

import yaml

from .schema import SchemaError
from .truth_models import (
    RepositoryIdentity,
    TruthLedger,
    TruthProjectionTarget,
    TruthResolution,
    TruthScopeKind,
)
from .truth_validation import (
    TRUTH_EFFECTIVE_PROJECTION_SCHEMA,
    validate_truth_projection_document,
)

TRUTH_PROJECTION_INSTRUCTIONS = (
    "Every block below is an established truth for this context.",
    "Read scopes from broadest to most specific.",
    "More-specific truths may add detail but may not contradict owner-controlled truths.",
    ("owner_only means use the truth as a primitive and propose changes instead of replacing it."),
)
_SCOPE_ORDER = (
    TruthScopeKind.GLOBAL,
    TruthScopeKind.PROJECT,
    TruthScopeKind.BRANCH,
)
_PRIVATE_PROJECTION_TEXT = re.compile(
    r"(?i)(?:[A-Z]:[\\/]|\\\\[^\\\s]+\\|/(?:home|Users|root|tmp|var/tmp)/|"
    r"file://|(?:https?|ssh)://[^/\s]+@)"
)


def validate_projection_privacy(value: Any) -> None:
    if isinstance(value, dict):
        for item in value.values():
            validate_projection_privacy(item)
    elif isinstance(value, list):
        for item in value:
            validate_projection_privacy(item)
    elif isinstance(value, str) and _PRIVATE_PROJECTION_TEXT.search(value):
        raise ValueError("truth projection contains private path or credential content")


def _canonical_json(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True, ensure_ascii=False)


def _projection_hash(document: dict[str, Any]) -> str:
    payload = dict(document)
    payload.pop("projection_hash", None)
    digest = hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest().upper()
    return f"sha256:{digest}"


def _repository_document(identity: RepositoryIdentity) -> dict[str, Any]:
    return identity.to_dict()


def _scope_kind_by_id(ledger: TruthLedger) -> dict[str, TruthScopeKind]:
    return {scope.id: scope.kind for scope in ledger.scopes}


def _resolved_for(target: TruthProjectionTarget) -> dict[str, Any]:
    if target.branch_ref is not None and target.detached_commit is not None:
        raise ValueError("truth projection cannot target both a branch and detached commit")
    branch = {"ref": target.branch_ref} if target.branch_ref is not None else None
    detached = {"commit": target.detached_commit} if target.detached_commit is not None else None
    return {
        "project_scope_id": target.project_scope_id,
        "repository": _repository_document(target.repository),
        "branch": branch,
        "detached": detached,
    }


def build_truth_projection(
    ledger: TruthLedger,
    resolution: TruthResolution,
    target: TruthProjectionTarget,
) -> dict[str, Any]:
    if resolution.ledger_id != ledger.id or resolution.ledger_revision != ledger.revision:
        raise ValueError("truth resolution does not match the current ledger")
    if resolution.target_scope_id not in resolution.scope_chain:
        raise ValueError("truth resolution target is not present in its scope chain")
    if target.project_scope_id not in resolution.scope_chain:
        raise ValueError("truth projection project scope is outside the resolution chain")

    scope_kind_by_id = _scope_kind_by_id(ledger)
    grouped: dict[TruthScopeKind, dict[str, list[dict[str, Any]]]] = {
        kind: {} for kind in _SCOPE_ORDER
    }
    for truth in resolution.effective_true_truths:
        if truth.origin_scope_id is None or truth.established_revision is None:
            raise ValueError("effective true truth lacks assignment provenance")
        kind = scope_kind_by_id.get(truth.origin_scope_id)
        if kind is None:
            raise ValueError("effective truth references an unknown origin scope")
        domain = ".".join(truth.domain_path)
        block: dict[str, Any] = {
            "id": truth.truth_id,
            "value": True,
            "statement": truth.statement,
        }
        if truth.context:
            block["context"] = list(truth.context)
        block.update(
            {
                "change_control": truth.change_control.value,
                "order": truth.order,
                "origin_scope_id": truth.origin_scope_id,
                "established_revision": truth.established_revision,
            }
        )
        grouped[kind].setdefault(domain, []).append(block)

    scopes: OrderedDict[str, Any] = OrderedDict()
    truth_by_id = {truth.truth_id: truth for truth in resolution.truths}
    for kind in _SCOPE_ORDER:
        domains = grouped[kind]
        if not domains:
            continue
        rendered_domains: OrderedDict[str, Any] = OrderedDict()
        for domain in sorted(domains):
            rendered_domains[domain] = sorted(
                domains[domain],
                key=lambda block: (
                    truth_by_id[str(block["id"])].order,
                    str(block["id"]),
                ),
            )
        scopes[kind.value] = rendered_domains

    document: dict[str, Any] = {
        "schema": TRUTH_EFFECTIVE_PROJECTION_SCHEMA,
        "kind": "effective_context",
        "ledger_id": ledger.id,
        "ledger_revision": ledger.revision,
        "projection_hash": "",
        "resolved_for": _resolved_for(target),
        "instructions": list(TRUTH_PROJECTION_INSTRUCTIONS),
        "scopes": scopes,
    }
    document["projection_hash"] = _projection_hash(document)
    validate_projection_privacy(document)
    validate_truth_projection_document(document)
    return cast(dict[str, Any], json.loads(json.dumps(document)))


def verify_truth_projection(document: dict[str, Any]) -> dict[str, Any]:
    validate_truth_projection_document(document)
    expected = _projection_hash(document)
    if document["projection_hash"] != expected:
        raise SchemaError("truth_projection.projection_hash does not match canonical content")
    return cast(dict[str, Any], json.loads(json.dumps(document)))


def render_truth_projection_yaml(document: dict[str, Any]) -> str:
    verified = verify_truth_projection(document)
    return yaml.safe_dump(
        verified,
        sort_keys=False,
        allow_unicode=True,
        width=1000,
        default_flow_style=False,
    )


def parse_truth_projection_yaml(content: str) -> dict[str, Any]:
    try:
        raw = yaml.safe_load(content)
    except yaml.YAMLError as exc:
        raise SchemaError("truth projection must contain valid YAML") from exc
    if not isinstance(raw, dict):
        raise SchemaError("truth projection must contain a YAML mapping")
    return verify_truth_projection(cast(dict[str, Any], raw))


def render_truth_projection_json(document: dict[str, Any]) -> str:
    verified = verify_truth_projection(document)
    return json.dumps(verified, indent=2, ensure_ascii=False) + "\n"


def render_truth_projection_markdown(document: dict[str, Any]) -> str:
    verified = verify_truth_projection(document)
    lines = [
        "# Effective truths",
        "",
        f"Ledger revision: `{verified['ledger_revision']}`  ",
        f"Projection hash: `{verified['projection_hash']}`",
        "",
    ]
    scopes = cast(dict[str, dict[str, list[dict[str, Any]]]], verified["scopes"])
    for scope_name in ("global", "project", "branch"):
        domains = scopes.get(scope_name)
        if not domains:
            continue
        lines.extend((f"## {scope_name.title()}", ""))
        for domain, blocks in domains.items():
            lines.extend((f"### {domain}", ""))
            for block in blocks:
                lines.append(f"- **{block['id']}** — {block['statement']}")
                for context in block.get("context", []):
                    lines.append(f"  - {context}")
                lines.append(
                    f"  - Scope: `{block['origin_scope_id']}`; change control: "
                    f"`{block['change_control']}`; revision: "
                    f"`{block['established_revision']}`"
                )
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"
