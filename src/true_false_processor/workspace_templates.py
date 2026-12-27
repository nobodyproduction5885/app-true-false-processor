from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from typing import Any, Final, cast

from .models import utc_now
from .schema import SchemaError, validate_workspace_template_document
from .workspace_models import MeaningWorkspace, NodeKind, WorkspaceNode
from .workspace_scoring import descendant_node_ids
from .workspace_validation import parse_workspace

WORKSPACE_TEMPLATE_SCHEMA_VERSION: Final = "1.0"


def _package_version() -> str:
    try:
        return version("true-false-processor")
    except PackageNotFoundError:
        return "0.6.0"


def _normalize_json_numbers(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _normalize_json_numbers(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_normalize_json_numbers(item) for item in value]
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _canonical_json(document: dict[str, Any]) -> str:
    """Render hashes that survive JSON round trips in browser clients."""

    return json.dumps(
        _normalize_json_numbers(document),
        separators=(",", ":"),
        sort_keys=True,
        ensure_ascii=False,
    )


def _legacy_content_hash(document: dict[str, Any]) -> str:
    """Recognize templates created before browser-stable numeric canonicalization."""

    payload = dict(document)
    payload.pop("content_sha256", None)
    rendered = json.dumps(payload, separators=(",", ":"), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(rendered.encode("utf-8")).hexdigest().upper()


def _content_hash(document: dict[str, Any]) -> str:
    payload = dict(document)
    payload.pop("content_sha256", None)
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest().upper()


def _safe_id(value: str, *, maximum: int = 64) -> str:
    rendered = "".join(character if character.isalnum() else "_" for character in value.casefold())
    rendered = "_".join(part for part in rendered.split("_") if part)
    rendered = rendered[:maximum].rstrip("_")
    if not rendered or not rendered[0].isalnum():
        rendered = f"item_{rendered}".rstrip("_")
    return rendered[:maximum]


def _unique_id(base: str, existing: set[str], *, maximum: int = 64) -> str:
    candidate = _safe_id(base, maximum=maximum)
    suffix = 2
    while candidate in existing:
        rendered_suffix = f"_{suffix}"
        candidate = f"{_safe_id(base, maximum=maximum - len(rendered_suffix))}{rendered_suffix}"
        suffix += 1
    existing.add(candidate)
    return candidate


def _template_id(title: str, root_node_id: str) -> str:
    return _safe_id(f"template_{title}_{root_node_id}", maximum=64)


@dataclass(frozen=True)
class TemplateImportPreview:
    workspace_id: str
    workspace_revision: int
    template_id: str
    template_hash: str
    parent_id: str
    node_id_map: dict[str, str]
    attribute_id_map: dict[str, str]
    question_id_map: dict[str, str]
    reused_attribute_ids: tuple[str, ...]
    new_node_count: int
    new_attribute_count: int
    new_question_count: int
    warnings: tuple[str, ...]
    fingerprint: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "workspace_id": self.workspace_id,
            "workspace_revision": self.workspace_revision,
            "template_id": self.template_id,
            "template_hash": self.template_hash,
            "parent_id": self.parent_id,
            "node_id_map": dict(sorted(self.node_id_map.items())),
            "attribute_id_map": dict(sorted(self.attribute_id_map.items())),
            "question_id_map": dict(sorted(self.question_id_map.items())),
            "reused_attribute_ids": list(self.reused_attribute_ids),
            "new_node_count": self.new_node_count,
            "new_attribute_count": self.new_attribute_count,
            "new_question_count": self.new_question_count,
            "warnings": list(self.warnings),
            "fingerprint": self.fingerprint,
        }


@dataclass(frozen=True)
class TemplateApplyResult:
    workspace: MeaningWorkspace
    preview: TemplateImportPreview
    root_node_id: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "root_node_id": self.root_node_id,
            "preview": self.preview.to_dict(),
            "workspace_revision": self.workspace.revision,
        }


def export_workspace_template(
    workspace: MeaningWorkspace,
    *,
    node_id: str,
    title: str | None = None,
    description: str = "",
    author: str = "",
    tags: tuple[str, ...] = (),
    created_at: str | None = None,
    include_archived: bool = False,
) -> dict[str, Any]:
    workspace = parse_workspace(workspace.to_dict())
    node_by_id = {node.id: node for node in workspace.nodes}
    root = node_by_id.get(node_id)
    if root is None:
        raise ValueError(f"unknown workspace node: {node_id}")
    if root.kind is NodeKind.HUMAN:
        raise ValueError("the human root cannot be exported as a reusable template")
    if root.archived and not include_archived:
        raise ValueError("archived root requires include_archived=True")

    scope = set(descendant_node_ids(workspace, node_id, include_archived=include_archived))
    selected_nodes = [
        node
        for node in workspace.nodes
        if node.id in scope and (include_archived or not node.archived)
    ]
    selected_node_ids = {node.id for node in selected_nodes}
    selected_questions = [
        question
        for question in workspace.questions
        if question.node_id in selected_node_ids and (include_archived or question.active)
    ]
    attribute_ids = {
        contribution.attribute_id
        for question in selected_questions
        for contribution in question.contributions
    }
    selected_attributes = [
        attribute
        for attribute in workspace.attributes
        if attribute.id in attribute_ids and (include_archived or not attribute.archived)
    ]

    nodes_document: list[dict[str, Any]] = []
    for node in selected_nodes:
        node_document = node.to_dict()
        if node.id == node_id:
            node_document["parent_id"] = None
        nodes_document.append(node_document)

    document: dict[str, Any] = {
        "schema_version": WORKSPACE_TEMPLATE_SCHEMA_VERSION,
        "template_id": _template_id(title or root.title, root.id),
        "title": (title or root.title).strip(),
        "description": description.strip(),
        "author": author.strip(),
        "tags": sorted({tag.strip() for tag in tags if tag.strip()}),
        "source_package_version": _package_version(),
        "created_at": created_at or utc_now(),
        "root_node_id": root.id,
        "nodes": nodes_document,
        "attributes": [attribute.to_dict() for attribute in selected_attributes],
        "questions": [question.to_dict() for question in selected_questions],
        "content_sha256": "",
    }
    document["content_sha256"] = _content_hash(document)
    return parse_workspace_template(document)


def parse_workspace_template(raw: dict[str, Any]) -> dict[str, Any]:
    validate_workspace_template_document(raw)
    expected_hash = _content_hash(raw)
    legacy_hash = _legacy_content_hash(raw)
    if raw["content_sha256"] not in {expected_hash, legacy_hash}:
        raise SchemaError("workspace_template.content_sha256 does not match canonical content")

    nodes = raw["nodes"]
    attributes = raw["attributes"]
    questions = raw["questions"]
    node_ids = [str(item["id"]) for item in nodes]
    attribute_ids = [str(item["id"]) for item in attributes]
    question_ids = [str(item["id"]) for item in questions]
    if len(node_ids) != len(set(node_ids)):
        raise SchemaError("workspace_template contains duplicate node ids")
    if len(attribute_ids) != len(set(attribute_ids)):
        raise SchemaError("workspace_template contains duplicate attribute ids")
    if len(question_ids) != len(set(question_ids)):
        raise SchemaError("workspace_template contains duplicate question ids")
    if raw["root_node_id"] not in set(node_ids):
        raise SchemaError("workspace_template.root_node_id is not present in nodes")

    root_count = sum(item["parent_id"] is None for item in nodes)
    if root_count != 1:
        raise SchemaError("workspace_template must contain exactly one root node")
    root = next(item for item in nodes if item["parent_id"] is None)
    if root["id"] != raw["root_node_id"]:
        raise SchemaError("workspace_template root node does not match root_node_id")

    node_id_set = set(node_ids)
    attribute_id_set = set(attribute_ids)
    for node_document in nodes:
        parent_id = node_document["parent_id"]
        if parent_id is not None and parent_id not in node_id_set:
            raise SchemaError(
                "workspace_template node "
                f"{node_document['id']} references parent outside the template"
            )
    for question in questions:
        if question["node_id"] not in node_id_set:
            raise SchemaError(
                f"workspace_template question {question['id']} references an unknown node"
            )
        for contribution in question["contributions"]:
            if contribution["attribute_id"] not in attribute_id_set:
                raise SchemaError(
                    f"workspace_template question {question['id']} references an unknown measure"
                )

    synthetic_human = WorkspaceNode(
        id="template_human",
        kind=NodeKind.HUMAN,
        title="Template validation root",
    ).to_dict()
    workspace_nodes: list[dict[str, Any]] = [synthetic_human]
    for node in nodes:
        copied = dict(node)
        if copied["id"] == raw["root_node_id"]:
            copied["parent_id"] = "template_human"
        workspace_nodes.append(copied)
    parse_workspace(
        {
            "schema_version": "1.0",
            "id": "template_validation",
            "title": "Template validation",
            "description": "Synthetic validation wrapper.",
            "human_id": "template_human",
            "revision": 1,
            "created_at": raw["created_at"],
            "updated_at": raw["created_at"],
            "nodes": workspace_nodes,
            "attributes": attributes,
            "questions": questions,
        }
    )
    return cast(dict[str, Any], json.loads(json.dumps(raw)))


def _attribute_equivalent(left: dict[str, Any], right: dict[str, Any]) -> bool:
    ignored = {"order"}
    return {key: value for key, value in left.items() if key not in ignored} == {
        key: value for key, value in right.items() if key not in ignored
    }


def _preview_fingerprint(payload: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest().upper()


def preview_template_import(
    workspace: MeaningWorkspace,
    template: dict[str, Any],
    *,
    parent_id: str,
) -> TemplateImportPreview:
    workspace = parse_workspace(workspace.to_dict())
    template = parse_workspace_template(template)
    node_by_id = {node.id: node for node in workspace.nodes}
    if parent_id not in node_by_id:
        raise ValueError(f"unknown destination parent: {parent_id}")
    if node_by_id[parent_id].archived:
        raise ValueError("cannot import beneath an archived destination")

    existing_node_ids = set(node_by_id)
    existing_question_ids = {question.id for question in workspace.questions}
    existing_attribute_documents = {
        attribute.id: attribute.to_dict() for attribute in workspace.attributes
    }
    existing_attribute_ids = set(existing_attribute_documents)

    node_map: dict[str, str] = {}
    for item in template["nodes"]:
        node_map[item["id"]] = _unique_id(item["id"], existing_node_ids)

    reused: list[str] = []
    attribute_map: dict[str, str] = {}
    new_attribute_count = 0
    for item in template["attributes"]:
        old_id = item["id"]
        current = existing_attribute_documents.get(old_id)
        if current is not None and _attribute_equivalent(current, item):
            attribute_map[old_id] = old_id
            reused.append(old_id)
            continue
        attribute_map[old_id] = _unique_id(old_id, existing_attribute_ids)
        new_attribute_count += 1

    question_map: dict[str, str] = {}
    for item in template["questions"]:
        question_map[item["id"]] = _unique_id(item["id"], existing_question_ids)

    warnings: list[str] = []
    incompatible_collisions = [
        item["id"]
        for item in template["attributes"]
        if item["id"] in existing_attribute_documents and item["id"] not in reused
    ]
    if incompatible_collisions:
        warnings.append(
            "Incompatible measure IDs will be remapped: "
            + ", ".join(sorted(incompatible_collisions))
        )

    base_payload = {
        "workspace_id": workspace.id,
        "workspace_revision": workspace.revision,
        "template_id": template["template_id"],
        "template_hash": template["content_sha256"],
        "parent_id": parent_id,
        "node_id_map": dict(sorted(node_map.items())),
        "attribute_id_map": dict(sorted(attribute_map.items())),
        "question_id_map": dict(sorted(question_map.items())),
    }
    fingerprint = _preview_fingerprint(base_payload)
    return TemplateImportPreview(
        workspace_id=workspace.id,
        workspace_revision=workspace.revision,
        template_id=template["template_id"],
        template_hash=template["content_sha256"],
        parent_id=parent_id,
        node_id_map=node_map,
        attribute_id_map=attribute_map,
        question_id_map=question_map,
        reused_attribute_ids=tuple(sorted(reused)),
        new_node_count=len(node_map),
        new_attribute_count=new_attribute_count,
        new_question_count=len(question_map),
        warnings=tuple(warnings),
        fingerprint=fingerprint,
    )


def apply_workspace_template(
    workspace: MeaningWorkspace,
    template: dict[str, Any],
    *,
    parent_id: str,
    expected_revision: int,
    preview_fingerprint: str,
) -> TemplateApplyResult:
    workspace = parse_workspace(workspace.to_dict())
    if workspace.revision != expected_revision:
        raise ValueError(
            f"workspace revision conflict: expected {expected_revision}, found {workspace.revision}"
        )
    template = parse_workspace_template(template)
    preview = preview_template_import(workspace, template, parent_id=parent_id)
    if preview.fingerprint != preview_fingerprint:
        raise ValueError("template import preview is stale or does not match this operation")

    existing_attribute_ids = {attribute.id for attribute in workspace.attributes}
    imported_attributes = []
    for document in template["attributes"]:
        old_id = document["id"]
        new_id = preview.attribute_id_map[old_id]
        if new_id in existing_attribute_ids:
            continue
        copied = dict(document)
        copied["id"] = new_id
        copied["archived"] = False
        imported_attributes.append(copied)

    root_old_id = template["root_node_id"]
    sibling_orders = [node.order for node in workspace.nodes if node.parent_id == parent_id]
    next_root_order = max(sibling_orders, default=0) + 10
    imported_nodes = []
    for document in template["nodes"]:
        copied = dict(document)
        old_id = document["id"]
        copied["id"] = preview.node_id_map[old_id]
        copied["parent_id"] = (
            parent_id if old_id == root_old_id else preview.node_id_map[str(document["parent_id"])]
        )
        if old_id == root_old_id:
            copied["order"] = next_root_order
        copied["archived"] = False
        imported_nodes.append(copied)

    imported_questions = []
    for document in template["questions"]:
        copied = json.loads(json.dumps(document))
        copied["id"] = preview.question_id_map[document["id"]]
        copied["node_id"] = preview.node_id_map[document["node_id"]]
        copied["active"] = True
        for contribution in copied["contributions"]:
            contribution["attribute_id"] = preview.attribute_id_map[contribution["attribute_id"]]
        imported_questions.append(copied)

    candidate_document = workspace.to_dict()
    candidate_document["nodes"] += imported_nodes
    candidate_document["attributes"] += imported_attributes
    candidate_document["questions"] += imported_questions
    candidate = parse_workspace(candidate_document)
    return TemplateApplyResult(
        workspace=candidate,
        preview=preview,
        root_node_id=preview.node_id_map[root_old_id],
    )


def clone_workspace_subtree(
    workspace: MeaningWorkspace,
    *,
    node_id: str,
    parent_id: str | None = None,
    title: str | None = None,
) -> TemplateApplyResult:
    workspace = parse_workspace(workspace.to_dict())
    node_by_id = {node.id: node for node in workspace.nodes}
    source = node_by_id.get(node_id)
    if source is None:
        raise ValueError(f"unknown workspace node: {node_id}")
    if source.kind is NodeKind.HUMAN:
        raise ValueError("the human root cannot be cloned")
    destination = parent_id or source.parent_id
    if destination is None:
        raise ValueError("clone destination is required")
    template = export_workspace_template(
        workspace,
        node_id=node_id,
        title=title or f"{source.title} copy",
        description="Definition-only clone generated inside one workspace.",
    )
    if title:
        for node in template["nodes"]:
            if node["id"] == template["root_node_id"]:
                node["title"] = title.strip()
        template["title"] = title.strip()
        template["content_sha256"] = _content_hash(template)
        template = parse_workspace_template(template)
    preview = preview_template_import(workspace, template, parent_id=destination)
    return apply_workspace_template(
        workspace,
        template,
        parent_id=destination,
        expected_revision=workspace.revision,
        preview_fingerprint=preview.fingerprint,
    )
