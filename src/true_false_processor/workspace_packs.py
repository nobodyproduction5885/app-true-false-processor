from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from importlib.metadata import PackageNotFoundError, version
from importlib.resources import files
from typing import Any, Final, cast

from .models import utc_now
from .schema import SchemaError, validate_workspace_pack_document
from .workspace_models import (
    ContributionRole,
    DefinitionFingerprint,
    InstalledPackRecord,
    MeaningWorkspace,
    NodeKind,
    ReviewSessionStatus,
    WorkspaceNode,
    WorkspaceResponses,
)
from .workspace_templates import (
    TemplateApplyResult,
    apply_workspace_template,
    export_workspace_template,
    parse_workspace_template,
    preview_template_import,
)
from .workspace_validation import parse_workspace

WORKSPACE_PACK_SCHEMA_VERSION: Final = "1.0"
BUILTIN_PACK_VERSION: Final = "1.0.0"
BUILTIN_PACK_CREATED_AT: Final = "2026-08-10T00:00:00Z"
MAX_PACK_JSON_BYTES: Final = 2 * 1024 * 1024
MAX_PACK_COMPONENTS: Final = 16
_FORBIDDEN_KEYS: Final = frozenset(
    {
        "values",
        "events",
        "review_sessions",
        "scorecard",
        "snapshots",
        "backup",
        "password",
        "secret",
        "token",
        "credential",
        "private_key",
        "api_key",
        "local_path",
        "absolute_path",
    }
)
_NORMALIZE_TEXT = re.compile(r"[^a-z0-9]+")
_SAFE_ID = re.compile(r"[^a-z0-9_]+")
_PACK_RESOURCE_FILENAMES: Final = {
    "core_meaning_workspace": "core-meaning-workspace-v1.json",
    "personal_operating_profile": "personal-operating-profile-v1.json",
    "portfolio_fit": "portfolio-fit-v1.json",
    "project_health": "project-health-v1.json",
}


def _package_version() -> str:
    try:
        return version("true-false-processor")
    except PackageNotFoundError:
        return "0.6.0"


def _canonical_json(document: dict[str, Any]) -> str:
    """Render JSON with browser-stable numeric values for content-addressed packs."""

    def normalize(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: normalize(item) for key, item in value.items()}
        if isinstance(value, list):
            return [normalize(item) for item in value]
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return value

    return json.dumps(
        normalize(document), separators=(",", ":"), sort_keys=True, ensure_ascii=False
    )


def _content_hash(document: dict[str, Any]) -> str:
    payload = json.loads(json.dumps(document))
    payload.pop("content_sha256", None)
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest().upper()


def _normalized_prompt(value: str) -> str:
    return " ".join(part for part in _NORMALIZE_TEXT.sub(" ", value.casefold()).split() if part)


def _template_hash(document: dict[str, Any]) -> str:
    payload = json.loads(json.dumps(document))
    payload.pop("content_sha256", None)
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest().upper()


def _with_template_hash(document: dict[str, Any]) -> dict[str, Any]:
    copied = cast(dict[str, Any], json.loads(json.dumps(document)))
    copied["content_sha256"] = _template_hash(copied)
    return parse_workspace_template(copied)


def _forbidden_key_paths(value: Any, *, path: str = "pack") -> tuple[str, ...]:
    paths: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            key_text = str(key)
            current = f"{path}.{key_text}"
            if key_text.casefold() in _FORBIDDEN_KEYS:
                paths.append(current)
            paths.extend(_forbidden_key_paths(item, path=current))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            paths.extend(_forbidden_key_paths(item, path=f"{path}[{index}]"))
    return tuple(paths)


@dataclass(frozen=True)
class PackAuditFinding:
    code: str
    level: str
    subject_type: str
    subject_id: str
    message: str
    related_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "level": self.level,
            "subject_type": self.subject_type,
            "subject_id": self.subject_id,
            "message": self.message,
            "related_ids": list(self.related_ids),
        }


@dataclass(frozen=True)
class PackAuditReport:
    pack_id: str
    pack_version: str
    content_sha256: str
    node_count: int
    measure_count: int
    question_count: int
    primary_contribution_count: int
    secondary_contribution_count: int
    reverse_scored_question_count: int
    findings: tuple[PackAuditFinding, ...]

    @property
    def warning_count(self) -> int:
        return sum(item.level == "warning" for item in self.findings)

    @property
    def status(self) -> str:
        return "clean" if not self.findings else "warnings"

    def to_dict(self) -> dict[str, Any]:
        return {
            "pack_audit_version": "1.0",
            "pack_id": self.pack_id,
            "pack_version": self.pack_version,
            "content_sha256": self.content_sha256,
            "status": self.status,
            "node_count": self.node_count,
            "measure_count": self.measure_count,
            "question_count": self.question_count,
            "primary_contribution_count": self.primary_contribution_count,
            "secondary_contribution_count": self.secondary_contribution_count,
            "reverse_scored_question_count": self.reverse_scored_question_count,
            "warning_count": self.warning_count,
            "findings": [item.to_dict() for item in self.findings],
            "limitations": [
                "This audit checks structural authoring quality only.",
                "It does not establish psychometric validity, reliability, fairness, "
                "or population norms.",
            ],
        }


@dataclass(frozen=True)
class PackInstallPreview:
    workspace_id: str
    workspace_revision: int
    responses_revision: int
    pack_id: str
    pack_version: str
    pack_hash: str
    source_kind: str
    component_previews: tuple[dict[str, Any], ...]
    created_root_ids: tuple[str, ...]
    new_node_count: int
    new_measure_count: int
    new_question_count: int
    reused_measure_ids: tuple[str, ...]
    warnings: tuple[str, ...]
    backup_recommended: bool
    fingerprint: str
    no_op: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "pack_install_preview_version": "1.0",
            "workspace_id": self.workspace_id,
            "workspace_revision": self.workspace_revision,
            "responses_revision": self.responses_revision,
            "pack_id": self.pack_id,
            "pack_version": self.pack_version,
            "pack_hash": self.pack_hash,
            "source_kind": self.source_kind,
            "component_previews": list(self.component_previews),
            "created_root_ids": list(self.created_root_ids),
            "new_node_count": self.new_node_count,
            "new_measure_count": self.new_measure_count,
            "new_question_count": self.new_question_count,
            "reused_measure_ids": list(self.reused_measure_ids),
            "warnings": list(self.warnings),
            "backup_recommended": self.backup_recommended,
            "fingerprint": self.fingerprint,
            "no_op": self.no_op,
        }


@dataclass(frozen=True)
class PackProvenanceRecord(InstalledPackRecord):
    """Assessment-pack API name for one local installed-pack record."""


@dataclass(frozen=True)
class PackInstallResult:
    workspace: MeaningWorkspace
    preview: PackInstallPreview
    provenance: PackProvenanceRecord

    def to_dict(self) -> dict[str, Any]:
        return {
            "workspace_revision": self.workspace.revision,
            "preview": self.preview.to_dict(),
            "provenance": self.provenance.to_dict(),
        }


def _component_quality(components: list[dict[str, Any]]) -> dict[str, int | bool]:
    nodes = 0
    measures = 0
    questions = 0
    primary = 0
    secondary = 0
    reverse = 0
    for component in components:
        template = component["template"]
        nodes += len(template["nodes"])
        measures += len(template["attributes"])
        questions += len(template["questions"])
        for question in template["questions"]:
            question_primary = [
                item
                for item in question["contributions"]
                if item.get("role") == ContributionRole.PRIMARY.value
            ]
            primary += len(question_primary)
            secondary += sum(
                item.get("role") == ContributionRole.SECONDARY.value
                for item in question["contributions"]
            )
            if any(
                float(item["true_points"]) < float(item["false_points"])
                for item in question_primary
            ):
                reverse += 1
    return {
        "structural_only": True,
        "node_count": nodes,
        "measure_count": measures,
        "question_count": questions,
        "primary_contribution_count": primary,
        "secondary_contribution_count": secondary,
        "reverse_scored_question_count": reverse,
        "warning_count": 0,
    }


def build_assessment_pack(
    *,
    pack_id: str,
    pack_version: str,
    title: str,
    purpose: str,
    limitations: tuple[str, ...],
    components: tuple[dict[str, Any], ...],
    description: str = "",
    author: str = "Nobodyworld",
    tags: tuple[str, ...] = (),
    minimum_package_version: str = "0.6.0",
    source_package_version: str | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    normalized_components = [
        cast(dict[str, Any], json.loads(json.dumps(item))) for item in components
    ]
    document: dict[str, Any] = {
        "schema_version": WORKSPACE_PACK_SCHEMA_VERSION,
        "pack_id": pack_id,
        "pack_version": pack_version,
        "title": title.strip(),
        "description": description.strip(),
        "purpose": purpose.strip(),
        "limitations": sorted({item.strip() for item in limitations if item.strip()}),
        "author": author.strip(),
        "tags": sorted({item.strip() for item in tags if item.strip()}),
        "minimum_package_version": minimum_package_version,
        "source_package_version": source_package_version or _package_version(),
        "created_at": created_at or utc_now(),
        "components": normalized_components,
        "quality": _component_quality(normalized_components),
        "content_sha256": "",
    }
    document["content_sha256"] = _content_hash(document)
    parsed = parse_assessment_pack(document)
    audit = audit_assessment_pack(parsed)
    parsed["quality"]["warning_count"] = audit.warning_count
    parsed["content_sha256"] = _content_hash(parsed)
    return parse_assessment_pack(parsed)


def parse_assessment_pack(raw: dict[str, Any]) -> dict[str, Any]:
    encoded = _canonical_json(raw).encode("utf-8")
    if len(encoded) > MAX_PACK_JSON_BYTES:
        raise SchemaError(f"workspace_pack exceeds {MAX_PACK_JSON_BYTES} encoded bytes")
    validate_workspace_pack_document(raw)
    if len(raw["components"]) > MAX_PACK_COMPONENTS:
        raise SchemaError(f"workspace_pack supports at most {MAX_PACK_COMPONENTS} components")
    expected_hash = _content_hash(raw)
    if raw["content_sha256"] != expected_hash:
        raise SchemaError("workspace_pack.content_sha256 does not match canonical content")
    forbidden = _forbidden_key_paths(raw)
    if forbidden:
        raise SchemaError(
            "workspace_pack contains forbidden personal or path fields: " + ", ".join(forbidden)
        )

    component_ids: set[str] = set()
    node_ids: set[str] = set()
    measure_ids: set[str] = set()
    question_ids: set[str] = set()
    total_nodes = 0
    total_measures = 0
    total_questions = 0
    primary_count = 0
    secondary_count = 0
    reverse_count = 0
    for component in raw["components"]:
        component_id = str(component["component_id"])
        if component_id in component_ids:
            raise SchemaError(f"workspace_pack contains duplicate component id: {component_id}")
        component_ids.add(component_id)
        template = parse_workspace_template(cast(dict[str, Any], component["template"]))
        archived_nodes = [str(item["id"]) for item in template["nodes"] if item["archived"]]
        archived_measures = [
            str(item["id"]) for item in template["attributes"] if item.get("archived", False)
        ]
        inactive_questions = [
            str(item["id"]) for item in template["questions"] if not item.get("active", True)
        ]
        if archived_nodes or archived_measures or inactive_questions:
            raise SchemaError(
                "workspace_pack components must not include archived or inactive dependencies: "
                + ", ".join(sorted(archived_nodes + archived_measures + inactive_questions))
            )
        for item in template["nodes"]:
            node_id = str(item["id"])
            if node_id in node_ids:
                raise SchemaError(f"workspace_pack contains duplicate node id: {node_id}")
            node_ids.add(node_id)
        for item in template["attributes"]:
            measure_id = str(item["id"])
            if measure_id in measure_ids:
                raise SchemaError(f"workspace_pack contains duplicate measure id: {measure_id}")
            measure_ids.add(measure_id)
        for item in template["questions"]:
            question_id = str(item["id"])
            if question_id in question_ids:
                raise SchemaError(f"workspace_pack contains duplicate question id: {question_id}")
            question_ids.add(question_id)
            primary = [
                contribution
                for contribution in item["contributions"]
                if contribution.get("role") == ContributionRole.PRIMARY.value
            ]
            secondary = [
                contribution
                for contribution in item["contributions"]
                if contribution.get("role") == ContributionRole.SECONDARY.value
            ]
            primary_count += len(primary)
            secondary_count += len(secondary)
            if any(
                float(contribution["true_points"]) < float(contribution["false_points"])
                for contribution in primary
            ):
                reverse_count += 1
        component["template"] = template
        total_nodes += len(template["nodes"])
        total_measures += len(template["attributes"])
        total_questions += len(template["questions"])

    quality = raw["quality"]
    if int(quality["node_count"]) != total_nodes:
        raise SchemaError("workspace_pack quality node_count does not match components")
    if int(quality["measure_count"]) != total_measures:
        raise SchemaError("workspace_pack quality measure_count does not match components")
    if int(quality["question_count"]) != total_questions:
        raise SchemaError("workspace_pack quality question_count does not match components")
    if int(quality["primary_contribution_count"]) != primary_count:
        raise SchemaError(
            "workspace_pack quality primary_contribution_count does not match components"
        )
    if int(quality["secondary_contribution_count"]) != secondary_count:
        raise SchemaError(
            "workspace_pack quality secondary_contribution_count does not match components"
        )
    if int(quality["reverse_scored_question_count"]) != reverse_count:
        raise SchemaError(
            "workspace_pack quality reverse_scored_question_count does not match components"
        )
    return cast(dict[str, Any], json.loads(json.dumps(raw)))


def audit_assessment_pack(pack: dict[str, Any]) -> PackAuditReport:
    pack = parse_assessment_pack(pack)
    findings: list[PackAuditFinding] = []
    prompts: dict[str, list[str]] = {}
    primary_count = 0
    secondary_count = 0
    reverse_count = 0
    node_count = 0
    measure_count = 0
    question_count = 0

    for component in pack["components"]:
        component_id = str(component["component_id"])
        template = component["template"]
        node_count += len(template["nodes"])
        measure_count += len(template["attributes"])
        question_count += len(template["questions"])
        measure_ids = {str(item["id"]) for item in template["attributes"]}
        referenced: set[str] = set()
        for question in template["questions"]:
            question_id = str(question["id"])
            normalized = _normalized_prompt(str(question["text"]))
            prompts.setdefault(normalized, []).append(question_id)
            contributions = question["contributions"]
            primary = [item for item in contributions if item.get("role") == "primary"]
            secondary = [item for item in contributions if item.get("role") == "secondary"]
            primary_count += len(primary)
            secondary_count += len(secondary)
            referenced.update(str(item["attribute_id"]) for item in contributions)
            if not primary:
                findings.append(
                    PackAuditFinding(
                        code="question-without-primary",
                        level="warning",
                        subject_type="question",
                        subject_id=question_id,
                        message=(
                            "Scored questions should normally identify exactly one primary measure."
                        ),
                    )
                )
            if len(primary) > 1:
                findings.append(
                    PackAuditFinding(
                        code="multiple-primary-contributions",
                        level="warning",
                        subject_type="question",
                        subject_id=question_id,
                        message="The question has more than one primary contribution.",
                        related_ids=tuple(sorted(str(item["attribute_id"]) for item in primary)),
                    )
                )
            if len(contributions) > 2:
                findings.append(
                    PackAuditFinding(
                        code="excessive-cross-loading",
                        level="warning",
                        subject_type="question",
                        subject_id=question_id,
                        message="The question contributes to more than two scoped measures.",
                    )
                )
            if any(not str(item.get("rationale", "")).strip() for item in contributions):
                findings.append(
                    PackAuditFinding(
                        code="missing-contribution-rationale",
                        level="warning",
                        subject_type="question",
                        subject_id=question_id,
                        message="Every contribution should explain why it exists.",
                    )
                )
            primary_magnitude = max(
                (abs(float(item["true_points"]) - float(item["false_points"])) for item in primary),
                default=0.0,
            )
            secondary_magnitude = max(
                (
                    abs(float(item["true_points"]) - float(item["false_points"]))
                    for item in secondary
                ),
                default=0.0,
            )
            if secondary_magnitude > primary_magnitude:
                findings.append(
                    PackAuditFinding(
                        code="secondary-dominates-primary",
                        level="warning",
                        subject_type="question",
                        subject_id=question_id,
                        message="Secondary influence exceeds primary influence.",
                    )
                )
            if any(float(item["true_points"]) < float(item["false_points"]) for item in primary):
                reverse_count += 1
        for unused in sorted(measure_ids - referenced):
            findings.append(
                PackAuditFinding(
                    code="unused-measure",
                    level="warning",
                    subject_type="measure",
                    subject_id=unused,
                    message=(
                        f"Component {component_id} includes a measure with no question "
                        "contribution."
                    ),
                )
            )

    for normalized, ids in sorted(prompts.items()):
        if normalized and len(ids) > 1:
            findings.append(
                PackAuditFinding(
                    code="duplicate-question-text",
                    level="warning",
                    subject_type="pack",
                    subject_id=str(pack["pack_id"]),
                    message="Multiple questions have the same normalized prompt text.",
                    related_ids=tuple(sorted(ids)),
                )
            )

    normalized_prompts = sorted(
        (value, tuple(sorted(ids))) for value, ids in prompts.items() if value
    )
    for index, (left, left_ids) in enumerate(normalized_prompts):
        for right, right_ids in normalized_prompts[index + 1 :]:
            if SequenceMatcher(a=left, b=right, autojunk=False).ratio() < 0.92:
                continue
            findings.append(
                PackAuditFinding(
                    code="near-duplicate-question-text",
                    level="warning",
                    subject_type="pack",
                    subject_id=str(pack["pack_id"]),
                    message=(
                        "Normalized question prompts are very similar. This is a deterministic "
                        "authoring warning, not scientific similarity analysis."
                    ),
                    related_ids=tuple(sorted(left_ids + right_ids)),
                )
            )

    findings.sort(
        key=lambda item: (
            item.level,
            item.code,
            item.subject_type,
            item.subject_id,
            item.related_ids,
        )
    )
    return PackAuditReport(
        pack_id=str(pack["pack_id"]),
        pack_version=str(pack["pack_version"]),
        content_sha256=str(pack["content_sha256"]),
        node_count=node_count,
        measure_count=measure_count,
        question_count=question_count,
        primary_contribution_count=primary_count,
        secondary_contribution_count=secondary_count,
        reverse_scored_question_count=reverse_count,
        findings=tuple(findings),
    )


def _component(
    *,
    component_id: str,
    title: str,
    target_role: str,
    root_order: int,
    template: dict[str, Any],
    parameterized: bool = False,
) -> dict[str, Any]:
    return {
        "component_id": component_id,
        "title": title,
        "target_role": target_role,
        "root_order": root_order,
        "parameterized": parameterized,
        "template": template,
    }


def _builtin_components_from_seed(workspace: MeaningWorkspace) -> tuple[dict[str, Any], ...]:
    """Build the four canonical resources from the isolated v0.5 definition seed.

    Runtime code deliberately does not call this helper. It reads committed package
    resources instead, while the repository generator calls this helper with the
    canonical seed from ``workspace_defaults``.
    """
    personal = export_workspace_template(
        workspace,
        node_id="personal_profile",
        title="Personal Operating Profile",
        description="Personal dispositions and operating capacities.",
        created_at=BUILTIN_PACK_CREATED_AT,
    )
    portfolio = export_workspace_template(
        workspace,
        node_id="portfolio_review",
        title="Portfolio Fit",
        description="Fit between active projects and available commitments.",
        created_at=BUILTIN_PACK_CREATED_AT,
    )
    project = export_workspace_template(
        workspace,
        node_id="first_project",
        title="Project Health",
        description=("Purpose, clarity, readiness, momentum, sustainability, risk, and structure."),
        created_at=BUILTIN_PACK_CREATED_AT,
    )
    return (
        _component(
            component_id="personal_operating_profile",
            title="Personal Operating Profile",
            target_role="human",
            root_order=10,
            template=personal,
        ),
        _component(
            component_id="portfolio_fit",
            title="Portfolio Fit",
            target_role="projects",
            root_order=5,
            template=portfolio,
        ),
        _component(
            component_id="project_health",
            title="Project Health",
            target_role="projects",
            root_order=10,
            template=project,
            parameterized=True,
        ),
    )


def build_builtin_pack_documents(seed_workspace: MeaningWorkspace) -> tuple[dict[str, Any], ...]:
    """Derive deterministic built-in pack documents from a canonical workspace seed."""

    components = _builtin_components_from_seed(seed_workspace)
    limitations = (
        "This pack provides transparent self-report structure, not diagnosis or objective truth.",
        "Scores depend on the configured questions, explicit points, completeness, "
        "and current answers.",
        "Structural quality checks are not psychometric validation.",
    )
    personal, portfolio, project = components
    packs = (
        build_assessment_pack(
            pack_id="personal_operating_profile",
            pack_version=BUILTIN_PACK_VERSION,
            title="Personal Operating Profile",
            description=(
                "Six explicitly scoped personal disposition and operating-capacity measures."
            ),
            purpose="Support low-stakes reflection on current personal tendencies and capacities.",
            limitations=limitations,
            components=(personal,),
            tags=("person", "reflection", "operating-capacity"),
            created_at=BUILTIN_PACK_CREATED_AT,
        ),
        build_assessment_pack(
            pack_id="project_health",
            pack_version=BUILTIN_PACK_VERSION,
            title="Project Health",
            description="A parameterized project-health hierarchy and question set.",
            purpose=(
                "Support transparent review of one project's purpose, clarity, readiness, "
                "momentum, sustainability, risk, and structure."
            ),
            limitations=limitations,
            components=(project,),
            tags=("project", "readiness", "momentum"),
            created_at=BUILTIN_PACK_CREATED_AT,
        ),
        build_assessment_pack(
            pack_id="portfolio_fit",
            pack_version=BUILTIN_PACK_VERSION,
            title="Portfolio Fit",
            description="Portfolio commitment, capacity, and attention-fit measures.",
            purpose="Support low-stakes review of the current active-project portfolio.",
            limitations=limitations,
            components=(portfolio,),
            tags=("portfolio", "capacity", "commitments"),
            created_at=BUILTIN_PACK_CREATED_AT,
        ),
        build_assessment_pack(
            pack_id="core_meaning_workspace",
            pack_version=BUILTIN_PACK_VERSION,
            title="Core Meaning Workspace",
            description="The complete standard workspace composition from the three core packs.",
            purpose=(
                "Reproduce the existing trusted standard workspace through transparent "
                "modular definitions."
            ),
            limitations=limitations,
            components=components,
            tags=("core", "person", "project", "portfolio"),
            created_at=BUILTIN_PACK_CREATED_AT,
        ),
    )
    return tuple(sorted(packs, key=lambda item: str(item["pack_id"])))


def builtin_pack_documents() -> tuple[dict[str, Any], ...]:
    """Load packaged built-ins rather than constructing definitions at runtime."""

    resources = files("true_false_processor.packs")
    documents: list[dict[str, Any]] = []
    for pack_id, filename in sorted(_PACK_RESOURCE_FILENAMES.items()):
        try:
            raw = json.loads(resources.joinpath(filename).read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise RuntimeError(f"missing packaged built-in assessment pack: {filename}") from exc
        if not isinstance(raw, dict):
            raise RuntimeError(f"packaged built-in assessment pack must be an object: {filename}")
        parsed = parse_assessment_pack(cast(dict[str, Any], raw))
        if parsed["pack_id"] != pack_id:
            raise RuntimeError(f"built-in pack resource has the wrong pack id: {filename}")
        documents.append(parsed)
    return tuple(documents)


def builtin_pack_catalog() -> tuple[dict[str, Any], ...]:
    return tuple(
        {
            "pack_id": pack["pack_id"],
            "pack_version": pack["pack_version"],
            "title": pack["title"],
            "description": pack["description"],
            "purpose": pack["purpose"],
            "limitations": list(pack["limitations"]),
            "tags": list(pack["tags"]),
            "content_sha256": pack["content_sha256"],
            "component_count": len(pack["components"]),
            "node_count": pack["quality"]["node_count"],
            "measure_count": pack["quality"]["measure_count"],
            "question_count": pack["quality"]["question_count"],
            "warning_count": pack["quality"]["warning_count"],
        }
        for pack in builtin_pack_documents()
    )


def builtin_pack(pack_id: str) -> dict[str, Any]:
    for pack in builtin_pack_documents():
        if pack["pack_id"] == pack_id:
            return cast(dict[str, Any], json.loads(json.dumps(pack)))
    raise ValueError(f"unknown built-in assessment pack: {pack_id}")


def minimal_workspace(*, created_at: str | None = None) -> MeaningWorkspace:
    moment = created_at or utc_now()
    workspace = MeaningWorkspace(
        id="meaning-workspace",
        title="My Meaning Workspace",
        description="A minimal local workspace ready for transparent assessment-pack installation.",
        human_id="human",
        revision=1,
        created_at=moment,
        updated_at=moment,
        nodes=(
            WorkspaceNode(
                id="human",
                kind=NodeKind.HUMAN,
                title="My Human Profile",
                description=(
                    "The root view groups related scoped measures without averaging "
                    "incompatible personal, project, and portfolio scores."
                ),
                order=0,
            ),
            WorkspaceNode(
                id="projects",
                kind=NodeKind.DOMAIN,
                title="Projects",
                parent_id="human",
                description="Project-health scorecards kept distinct from personal capacity.",
                order=20,
            ),
        ),
        attributes=(),
        questions=(),
    )
    return parse_workspace(workspace.to_dict())


def _resolve_parent(workspace: MeaningWorkspace, role: str, binding: dict[str, Any]) -> str:
    explicit = binding.get("parent_id")
    if explicit is not None:
        parent_id = str(explicit)
    elif role == "human":
        parent_id = workspace.human_id
    elif role == "projects":
        parent_id = "projects"
    elif role == "selected":
        raise ValueError("selected pack component requires an explicit parent_id binding")
    else:
        raise ValueError(f"unsupported pack target role: {role}")
    node_by_id = {node.id: node for node in workspace.nodes}
    node = node_by_id.get(parent_id)
    if node is None:
        raise ValueError(f"unknown pack component destination: {parent_id}")
    if node.archived:
        raise ValueError(f"pack component destination is archived: {parent_id}")
    return parent_id


def _bound_template(component: dict[str, Any], binding: dict[str, Any]) -> dict[str, Any]:
    template = cast(dict[str, Any], json.loads(json.dumps(component["template"])))
    root_id = str(template["root_node_id"])
    root_title = binding.get("root_title")
    if root_title is not None:
        title = str(root_title).strip()
        if not title:
            raise ValueError("pack component root_title must not be empty")
        for node in template["nodes"]:
            if node["id"] == root_id:
                node["title"] = title
        template["title"] = title
        template = _with_template_hash(template)
    return parse_workspace_template(template)


def _adjust_root_order(
    workspace: MeaningWorkspace,
    *,
    root_node_id: str,
    root_order: int,
) -> MeaningWorkspace:
    nodes = tuple(
        replace(node, order=root_order) if node.id == root_node_id else node
        for node in workspace.nodes
    )
    return parse_workspace(replace(workspace, nodes=nodes).to_dict())


def _pack_preview_fingerprint(payload: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest().upper()


def _definition_hash(value: Any) -> str:
    rendered = json.dumps(value, separators=(",", ":"), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(rendered.encode("utf-8")).hexdigest().upper()


def _descendant_ids(workspace: MeaningWorkspace, root_node_id: str) -> set[str]:
    children: dict[str, list[str]] = {}
    for node in workspace.nodes:
        if node.parent_id is not None:
            children.setdefault(node.parent_id, []).append(node.id)
    found = {root_node_id}
    pending = [root_node_id]
    while pending:
        parent_id = pending.pop()
        for child_id in children.get(parent_id, []):
            if child_id not in found:
                found.add(child_id)
                pending.append(child_id)
    return found


def _definition_fingerprints(
    workspace: MeaningWorkspace,
    root_node_ids: tuple[str, ...],
) -> tuple[DefinitionFingerprint, ...]:
    node_ids: set[str] = set()
    for root_node_id in root_node_ids:
        node_ids.update(_descendant_ids(workspace, root_node_id))
    nodes = [node for node in workspace.nodes if node.id in node_ids]
    questions = [question for question in workspace.questions if question.node_id in node_ids]
    measure_ids = {
        contribution.attribute_id
        for question in questions
        for contribution in question.contributions
    }
    measures = [measure for measure in workspace.attributes if measure.id in measure_ids]
    fingerprints = [
        DefinitionFingerprint("node", node.id, _definition_hash(node.to_dict())) for node in nodes
    ]
    fingerprints.extend(
        DefinitionFingerprint("measure", measure.id, _definition_hash(measure.to_dict()))
        for measure in measures
    )
    fingerprints.extend(
        DefinitionFingerprint("question", question.id, _definition_hash(question.to_dict()))
        for question in questions
    )
    return tuple(sorted(fingerprints, key=lambda item: (item.kind, item.id)))


def _definition_set_hash(fingerprints: tuple[DefinitionFingerprint, ...]) -> str:
    return _definition_hash([item.to_dict() for item in fingerprints])


def _component_definition_hashes(
    workspace: MeaningWorkspace,
    pack: dict[str, Any],
    roots: tuple[str, ...],
) -> tuple[tuple[str, str], ...]:
    return tuple(
        (
            str(component["component_id"]),
            _definition_set_hash(_definition_fingerprints(workspace, (root_node_id,))),
        )
        for component, root_node_id in zip(pack["components"], roots, strict=True)
    )


def _installation_id(pack_id: str, roots: tuple[str, ...]) -> str:
    base = _SAFE_ID.sub("_", "_".join((pack_id, *roots)).casefold()).strip("_")
    if len(base) <= 64:
        return base
    suffix = _definition_hash({"pack_id": pack_id, "roots": list(roots)})[:12].casefold()
    return f"{base[: 64 - len(suffix) - 1].rstrip('_')}_{suffix}"


def _existing_exact_install(
    workspace: MeaningWorkspace,
    pack: dict[str, Any],
    bindings: dict[str, dict[str, Any]],
) -> PackProvenanceRecord | None:
    parameterized = [
        str(component["component_id"])
        for component in pack["components"]
        if bool(component["parameterized"])
    ]
    candidates = [
        record
        for record in workspace.installed_packs
        if record.pack_id == pack["pack_id"]
        and record.content_sha256 == pack["content_sha256"]
        and record.component_ids == tuple(str(item["component_id"]) for item in pack["components"])
    ]
    if not candidates:
        return None
    if not parameterized:
        return PackProvenanceRecord(**candidates[0].__dict__)
    node_by_id = {node.id: node for node in workspace.nodes}
    requested_titles = {
        component_id: str(bindings.get(component_id, {}).get("root_title", "")).strip()
        for component_id in parameterized
    }
    if not all(requested_titles.values()):
        return None
    for record in candidates:
        titles = {
            node_by_id[root_id].title for root_id in record.root_node_ids if root_id in node_by_id
        }
        if all(title in titles for title in requested_titles.values()):
            return PackProvenanceRecord(**record.__dict__)
    return None


def installed_definition_report(
    workspace: MeaningWorkspace,
    record: dict[str, Any] | InstalledPackRecord,
) -> dict[str, Any]:
    """Compare a persisted definition-only provenance record with live definitions."""

    document = record.to_dict() if isinstance(record, InstalledPackRecord) else record
    roots = tuple(str(item) for item in document.get("root_node_ids", []))
    if not roots:
        return {"status": "malformed", "changed_definition_ids": []}
    try:
        current = _definition_fingerprints(workspace, roots)
    except (KeyError, ValueError):
        return {"status": "user-diverged", "changed_definition_ids": list(roots)}
    expected = {
        (str(item["kind"]), str(item["id"])): str(item["content_sha256"])
        for item in document.get("definition_fingerprints", [])
        if isinstance(item, dict)
    }
    actual = {(item.kind, item.id): item.content_sha256 for item in current}
    changed = sorted(
        f"{kind}:{definition_id}"
        for kind, definition_id in set(expected) | set(actual)
        if expected.get((kind, definition_id)) != actual.get((kind, definition_id))
    )
    expected_hash = str(document.get("definition_sha256", ""))
    actual_hash = _definition_set_hash(current)
    if changed or expected_hash != actual_hash:
        return {"status": "user-diverged", "changed_definition_ids": changed}
    return {"status": "current", "changed_definition_ids": []}


def installed_definition_status(
    workspace: MeaningWorkspace,
    record: dict[str, Any] | InstalledPackRecord,
) -> str:
    return str(installed_definition_report(workspace, record)["status"])


def preview_pack_install(
    workspace: MeaningWorkspace,
    responses: WorkspaceResponses,
    pack: dict[str, Any],
    *,
    bindings: dict[str, dict[str, Any]] | None = None,
    source_kind: str = "local",
) -> PackInstallPreview:
    workspace = parse_workspace(workspace.to_dict())
    pack = parse_assessment_pack(pack)
    if source_kind not in {"builtin", "local"}:
        raise ValueError("pack source_kind must be builtin or local")
    resolved_bindings = bindings or {}
    existing = _existing_exact_install(workspace, pack, resolved_bindings)
    if existing is not None:
        fingerprint_payload = {
            "workspace_id": workspace.id,
            "workspace_revision": workspace.revision,
            "responses_revision": responses.revision,
            "pack_id": pack["pack_id"],
            "pack_version": pack["pack_version"],
            "pack_hash": pack["content_sha256"],
            "source_kind": source_kind,
            "bindings": resolved_bindings,
            "existing_installation_id": existing.installation_id,
        }
        return PackInstallPreview(
            workspace_id=workspace.id,
            workspace_revision=workspace.revision,
            responses_revision=responses.revision,
            pack_id=str(pack["pack_id"]),
            pack_version=str(pack["pack_version"]),
            pack_hash=str(pack["content_sha256"]),
            source_kind=source_kind,
            component_previews=(),
            created_root_ids=existing.root_node_ids,
            new_node_count=0,
            new_measure_count=0,
            new_question_count=0,
            reused_measure_ids=(),
            warnings=("This exact assessment pack installation is already current.",),
            backup_recommended=False,
            fingerprint=_pack_preview_fingerprint(fingerprint_payload),
            no_op=True,
        )
    candidate = workspace
    component_previews: list[dict[str, Any]] = []
    roots: list[str] = []
    reused: set[str] = set()
    warnings: list[str] = []
    new_nodes = 0
    new_measures = 0
    new_questions = 0

    active_sessions = [
        session.id
        for session in responses.review_sessions
        if session.status is ReviewSessionStatus.ACTIVE
    ]
    if active_sessions:
        warnings.append(
            "An active review session exists. New definitions do not rewrite its captured queue."
        )

    for component in pack["components"]:
        component_id = str(component["component_id"])
        binding = dict(resolved_bindings.get(component_id, {}))
        parent_id = _resolve_parent(candidate, str(component["target_role"]), binding)
        template = _bound_template(component, binding)
        preview = preview_template_import(candidate, template, parent_id=parent_id)
        applied: TemplateApplyResult = apply_workspace_template(
            candidate,
            template,
            parent_id=parent_id,
            expected_revision=candidate.revision,
            preview_fingerprint=preview.fingerprint,
        )
        candidate = _adjust_root_order(
            applied.workspace,
            root_node_id=applied.root_node_id,
            root_order=int(component["root_order"]),
        )
        roots.append(applied.root_node_id)
        reused.update(preview.reused_attribute_ids)
        warnings.extend(preview.warnings)
        new_nodes += preview.new_node_count
        new_measures += preview.new_attribute_count
        new_questions += preview.new_question_count
        component_previews.append(
            {
                "component_id": component_id,
                "title": component["title"],
                "parent_id": parent_id,
                "root_node_id": applied.root_node_id,
                "root_order": int(component["root_order"]),
                "parameterized": bool(component["parameterized"]),
                "template_id": preview.template_id,
                "template_hash": preview.template_hash,
                "node_id_map": dict(sorted(preview.node_id_map.items())),
                "attribute_id_map": dict(sorted(preview.attribute_id_map.items())),
                "question_id_map": dict(sorted(preview.question_id_map.items())),
                "reused_attribute_ids": list(preview.reused_attribute_ids),
                "warnings": list(preview.warnings),
            }
        )

    fingerprint_payload = {
        "workspace_id": workspace.id,
        "workspace_revision": workspace.revision,
        "responses_revision": responses.revision,
        "pack_id": pack["pack_id"],
        "pack_version": pack["pack_version"],
        "pack_hash": pack["content_sha256"],
        "source_kind": source_kind,
        "bindings": resolved_bindings,
        "component_previews": component_previews,
        "active_session_ids": active_sessions,
    }
    return PackInstallPreview(
        workspace_id=workspace.id,
        workspace_revision=workspace.revision,
        responses_revision=responses.revision,
        pack_id=str(pack["pack_id"]),
        pack_version=str(pack["pack_version"]),
        pack_hash=str(pack["content_sha256"]),
        source_kind=source_kind,
        component_previews=tuple(component_previews),
        created_root_ids=tuple(roots),
        new_node_count=new_nodes,
        new_measure_count=new_measures,
        new_question_count=new_questions,
        reused_measure_ids=tuple(sorted(reused)),
        warnings=tuple(sorted(set(warnings))),
        backup_recommended=bool(workspace.questions or responses.values or responses.events),
        fingerprint=_pack_preview_fingerprint(fingerprint_payload),
    )


def apply_pack_install(
    workspace: MeaningWorkspace,
    responses: WorkspaceResponses,
    pack: dict[str, Any],
    *,
    expected_workspace_revision: int,
    expected_responses_revision: int,
    preview_fingerprint: str,
    bindings: dict[str, dict[str, Any]] | None = None,
    source_kind: str = "local",
    installed_at: str | None = None,
) -> PackInstallResult:
    workspace = parse_workspace(workspace.to_dict())
    if workspace.revision != expected_workspace_revision:
        raise ValueError(
            f"workspace revision conflict: expected {expected_workspace_revision}, "
            f"found {workspace.revision}"
        )
    if responses.revision != expected_responses_revision:
        raise ValueError(
            f"responses revision conflict: expected {expected_responses_revision}, "
            f"found {responses.revision}"
        )
    pack = parse_assessment_pack(pack)
    preview = preview_pack_install(
        workspace,
        responses,
        pack,
        bindings=bindings,
        source_kind=source_kind,
    )
    if preview.fingerprint != preview_fingerprint:
        raise ValueError("assessment pack preview is stale or does not match this installation")

    if preview.no_op:
        existing = _existing_exact_install(workspace, pack, bindings or {})
        if existing is None:
            raise ValueError("assessment pack no-op state no longer matches this workspace")
        return PackInstallResult(workspace=workspace, preview=preview, provenance=existing)

    candidate = workspace
    resolved_bindings = bindings or {}
    for component in pack["components"]:
        component_id = str(component["component_id"])
        binding = dict(resolved_bindings.get(component_id, {}))
        parent_id = _resolve_parent(candidate, str(component["target_role"]), binding)
        template = _bound_template(component, binding)
        component_preview = preview_template_import(candidate, template, parent_id=parent_id)
        applied = apply_workspace_template(
            candidate,
            template,
            parent_id=parent_id,
            expected_revision=candidate.revision,
            preview_fingerprint=component_preview.fingerprint,
        )
        candidate = _adjust_root_order(
            applied.workspace,
            root_node_id=applied.root_node_id,
            root_order=int(component["root_order"]),
        )

    fingerprints = _definition_fingerprints(candidate, preview.created_root_ids)
    provenance = PackProvenanceRecord(
        installation_id=_installation_id(str(pack["pack_id"]), preview.created_root_ids),
        pack_id=str(pack["pack_id"]),
        pack_version=str(pack["pack_version"]),
        content_sha256=str(pack["content_sha256"]),
        installed_at=installed_at or utc_now(),
        component_ids=tuple(str(item["component_id"]) for item in pack["components"]),
        root_node_ids=preview.created_root_ids,
        source_kind=source_kind,
        source_package_version=str(pack["source_package_version"]),
        definition_sha256=_definition_set_hash(fingerprints),
        component_definition_hashes=_component_definition_hashes(
            candidate,
            pack,
            preview.created_root_ids,
        ),
        definition_fingerprints=fingerprints,
    )
    installed_packs = tuple(
        sorted(
            (*candidate.installed_packs, provenance),
            key=lambda item: (item.installation_id, item.pack_id),
        )
    )
    candidate = parse_workspace(replace(candidate, installed_packs=installed_packs).to_dict())
    return PackInstallResult(workspace=candidate, preview=preview, provenance=provenance)


def export_workspace_pack(
    workspace: MeaningWorkspace,
    *,
    node_ids: tuple[str, ...],
    pack_id: str,
    pack_version: str,
    title: str,
    purpose: str,
    limitations: tuple[str, ...],
    description: str = "",
    author: str = "",
    tags: tuple[str, ...] = (),
    created_at: str | None = None,
) -> dict[str, Any]:
    workspace = parse_workspace(workspace.to_dict())
    if not node_ids:
        raise ValueError("pack export requires at least one hierarchy subtree")
    node_by_id = {node.id: node for node in workspace.nodes}
    components: list[dict[str, Any]] = []
    for index, node_id in enumerate(node_ids, start=1):
        node = node_by_id.get(node_id)
        if node is None:
            raise ValueError(f"unknown workspace node: {node_id}")
        if node.kind is NodeKind.HUMAN:
            raise ValueError("the human root cannot be exported inside an assessment pack")
        template = export_workspace_template(
            workspace,
            node_id=node_id,
            title=node.title,
            description=node.description,
            author=author,
            tags=tags,
            created_at=created_at,
        )
        components.append(
            _component(
                component_id=f"component_{index}_{node_id}"[:64],
                title=node.title,
                target_role="selected",
                root_order=node.order,
                template=template,
            )
        )
    return build_assessment_pack(
        pack_id=pack_id,
        pack_version=pack_version,
        title=title,
        description=description,
        purpose=purpose,
        limitations=limitations,
        author=author,
        tags=tags,
        components=tuple(components),
        created_at=created_at,
    )
