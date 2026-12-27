from __future__ import annotations

from dataclasses import replace

from true_false_processor.workspace_defaults import default_workspace
from true_false_processor.workspace_models import DefinitionFingerprint, InstalledPackRecord
from true_false_processor.workspace_studio import StudioSeverity, audit_studio_workspace

CORE_EXPECTED_CODES = {
    "question-without-primary-contribution",
    "multiple-primary-contributions",
    "excessive-cross-loading",
    "excessive-total-influence",
    "identical-answer-contributions",
    "missing-contribution-rationale",
    "secondary-dominates-primary",
    "question-attribute-scope-mismatch",
    "attribute-class-scope-mismatch",
    "missing-review-cadence",
    "duplicate-question-text",
    "unused-attribute",
    "scoreless-node",
}


def test_studio_quality_surface_preserves_core_authoring_findings() -> None:
    source = default_workspace()
    question = source.questions[0]
    malformed = replace(
        source,
        questions=(
            replace(
                question,
                contributions=tuple(
                    replace(item, role=item.role, rationale="") for item in question.contributions
                ),
            ),
            *source.questions[1:],
        ),
    )

    report = audit_studio_workspace(malformed)
    codes = {item.code for item in report.diagnostics}

    assert "missing-contribution-rationale" in codes
    assert all(item.severity in set(StudioSeverity) for item in report.diagnostics)


def test_studio_quality_detects_near_duplicate_prompts_without_claiming_validity() -> None:
    workspace = default_workspace()
    first = workspace.questions[0]
    second = workspace.questions[1]
    near = replace(
        second,
        text=first.text.rstrip(".") + "?",
        node_id=first.node_id,
        subject_scope=first.subject_scope,
        contributions=first.contributions,
    )
    candidate = replace(
        workspace,
        questions=tuple(near if item.id == second.id else item for item in workspace.questions),
    )

    report = audit_studio_workspace(candidate)
    codes = {item.code for item in report.diagnostics}

    assert "near-duplicate-question-text" in codes
    document = report.to_dict()
    assert document["psychometric_validation"] is False
    assert document["scientific_validity"] is False
    assert document["population_norms"] is False


def test_studio_quality_surfaces_installed_pack_divergence() -> None:
    workspace = default_workspace()
    record = InstalledPackRecord(
        installation_id="install_studio_quality",
        pack_id="project_health",
        pack_version="1.0.0",
        content_sha256="A" * 64,
        installed_at="2026-08-14T00:00:00Z",
        component_ids=("project_health",),
        root_node_ids=("first_project",),
        source_kind="builtin",
        source_package_version="0.7.0",
        definition_sha256="B" * 64,
        definition_fingerprints=(
            DefinitionFingerprint(
                kind="question",
                id=workspace.questions[0].id,
                content_sha256="C" * 64,
            ),
        ),
    )
    candidate = replace(workspace, installed_packs=(record,))

    report = audit_studio_workspace(candidate)
    divergence = [item for item in report.diagnostics if item.code == "installed-pack-divergence"]

    assert divergence
    assert divergence[0].severity in {StudioSeverity.WARNING, StudioSeverity.INFO}
    assert record.pack_id in divergence[0].message


def test_studio_quality_does_not_hide_existing_core_codes() -> None:
    # The default workspace is intentionally high-quality, so not every warning is expected.
    # The implementation must nevertheless keep the canonical code vocabulary available.
    implementation = __import__(
        "true_false_processor.workspace_diagnostics", fromlist=["audit_workspace"]
    )
    source = __import__("inspect").getsource(implementation.audit_workspace)
    for code in CORE_EXPECTED_CODES:
        assert code in source
