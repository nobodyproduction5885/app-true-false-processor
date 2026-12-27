from __future__ import annotations

from importlib import import_module
from importlib.resources import files

REQUIRED_APP_MODE_IDS = {
    "app-mode-nav",
    "app-mode-answer",
    "app-mode-review",
    "app-mode-insights",
    "app-mode-follow-through",
    "app-mode-history",
    "app-mode-studio",
}

REQUIRED_STUDIO_IDS = {
    "studio-workspace",
    "studio-tree",
    "studio-selected-entity",
    "studio-draft-status",
    "studio-preview",
    "studio-preview-summary",
    "studio-preview-advanced",
    "studio-preview-advanced-content",
    "studio-preview-apply",
    "studio-preview-cancel",
    "studio-feedback",
    "studio-tab-structure",
    "studio-tab-measures",
    "studio-tab-questions",
    "studio-tab-quality",
    "studio-tab-setup",
    "studio-tab-reuse",
    "studio-node-form",
    "studio-node-kind",
    "studio-node-id",
    "studio-node-title",
    "studio-node-description",
    "studio-node-parent",
    "studio-node-order",
    "studio-node-create",
    "studio-node-preview",
    "studio-node-move-up",
    "studio-node-move-down",
    "studio-node-archive",
    "studio-node-restore",
    "studio-node-clone",
    "studio-measure-form",
    "studio-measure-id",
    "studio-measure-title",
    "studio-measure-description",
    "studio-measure-concept-id",
    "studio-measure-group",
    "studio-measure-order",
    "studio-measure-class",
    "studio-measure-scope",
    "studio-measure-low-label",
    "studio-measure-high-label",
    "studio-measure-create",
    "studio-measure-preview",
    "studio-question-form",
    "studio-question-id",
    "studio-question-node",
    "studio-question-text",
    "studio-question-description",
    "studio-question-tags",
    "studio-question-order",
    "studio-question-scope",
    "studio-question-temporal-class",
    "studio-question-cadence",
    "studio-question-true-label",
    "studio-question-false-label",
    "studio-question-contributions",
    "studio-contribution-add",
    "studio-question-create",
    "studio-question-preview",
    "studio-live-meaning-preview",
    "studio-bulk-toolbar",
    "studio-bulk-selected-count",
    "studio-bulk-target-node",
    "studio-bulk-move",
    "studio-bulk-archive",
    "studio-bulk-restore",
    "studio-bulk-tags",
    "studio-quality-summary",
    "studio-quality-results",
    "studio-setup-profile",
    "studio-setup-preview",
    "studio-setup-apply",
    "studio-reuse-selection",
    "studio-template-export",
    "studio-pack-export",
    "studio-local-template-file",
    "studio-local-pack-file",
}

REQUIRED_STUDIO_ACCEPTANCE_CHECKS = {
    "studio-navigation-context",
    "studio-minimal-setup",
    "studio-generated-node-id",
    "studio-generated-id-collision",
    "studio-generated-measure-id",
    "studio-generated-question-id",
    "studio-manual-id-disclosure",
    "studio-manual-id-validation",
    "studio-field-validation",
    "studio-validation-no-request",
    "studio-validation-byte-preservation",
    "studio-tab-isolation",
    "studio-tab-history",
    "studio-tab-mobile-isolation",
    "studio-existing-id-read-only",
    "studio-generated-id-persistence",
    "studio-create-domain",
    "studio-create-project",
    "studio-create-category",
    "studio-accessible-reorder",
    "studio-legal-reparent",
    "studio-create-measure",
    "studio-edit-full-measure",
    "studio-create-question",
    "studio-primary-secondary-contributions",
    "studio-reverse-scoring",
    "studio-temporal-cadence",
    "studio-live-draft-preview",
    "studio-draft-no-persist",
    "studio-preview-impact",
    "studio-existing-definition-impact",
    "studio-candidate-scope-impact",
    "studio-clone-measure-impact",
    "studio-apply",
    "studio-stale-preview",
    "studio-archive-restore",
    "studio-bulk-archive-reversible",
    "studio-bulk-restore-reversible",
    "studio-bulk-select",
    "studio-bulk-move",
    "studio-bulk-tags",
    "studio-quality-dashboard",
    "studio-duplicate-warning",
    "studio-near-duplicate-warning",
    "studio-template-compose",
    "studio-pack-compose",
    "studio-pack-provenance",
    "studio-pack-divergence",
    "studio-personal-history-exclusion",
    "studio-authored-question-scoring",
    "studio-review-compatibility",
    "studio-snapshot-compatibility",
    "studio-follow-through-compatibility",
    "studio-normal-user-end-to-end",
    "studio-progressive-disclosure",
    "studio-refresh-persistence",
    "studio-restart-persistence",
    "studio-desktop-layout",
    "studio-mobile-layout",
    "studio-keyboard-focus",
    "studio-console-clean",
    "studio-no-external-requests",
}


def test_studio_browser_assets_are_packaged_and_local() -> None:
    web = files("true_false_processor.web")
    studio_script = web.joinpath("studio.js")
    studio_styles = web.joinpath("studio.css")

    assert studio_script.is_file()
    assert studio_styles.is_file()

    script = studio_script.read_text(encoding="utf-8")
    styles = studio_styles.read_text(encoding="utf-8")

    assert "innerHTML" not in script
    assert "http://" not in script
    assert "https://" not in script
    assert "fetch(" in script
    assert "button.dataset.entityType = type" in script
    assert "button.dataset.entityId = value.id" in script
    assert "display: grid" in styles or "display:grid" in styles


def test_studio_mode_navigation_and_controls_are_first_class() -> None:
    index = files("true_false_processor.web").joinpath("index.html").read_text(encoding="utf-8")

    assert 'src="/studio.js"' in index
    assert 'href="/studio.css"' in index
    for element_id in REQUIRED_APP_MODE_IDS | REQUIRED_STUDIO_IDS:
        assert f'id="{element_id}"' in index

    assert "psychometric validity" in index.casefold()
    assert "unanswered" in index.casefold()
    assert "true" in index.casefold()
    assert "false" in index.casefold()


def test_studio_question_authoring_exposes_complete_contribution_contract() -> None:
    script = files("true_false_processor.web").joinpath("studio.js").read_text(encoding="utf-8")

    for token in (
        "true_points",
        "false_points",
        "primary",
        "secondary",
        "rationale",
        "true_explanation",
        "false_explanation",
        "temporal_class",
        "review_cadence_days",
        "subject_scope",
    ):
        assert token in script

    assert "automatic balance" not in script.casefold()
    assert "generate question" not in script.casefold()


def test_studio_draft_preview_apply_contract_is_explicit() -> None:
    script = files("true_false_processor.web").joinpath("studio.js").read_text(encoding="utf-8")
    index = files("true_false_processor.web").joinpath("index.html").read_text(encoding="utf-8")

    assert "expected_revision" in script
    assert "preview_fingerprint" in script
    assert "hypothetical" in script.casefold()
    assert "draft" in script.casefold()
    assert "preview" in script.casefold()
    assert "apply" in script.casefold()
    assert 'data-request-state="idle"' in index
    assert 'dataset.requestState = "pending"' in script
    assert 'dataset.requestState = "ready"' in script
    assert 'dataset.requestState = "error"' in script
    assert "validateStudioPreview(preview, operation)" in script
    assert "invalidatePendingPreview" in script


def test_studio_impact_uses_plain_summary_and_native_advanced_disclosure() -> None:
    web = files("true_false_processor.web")
    index = web.joinpath("index.html").read_text(encoding="utf-8")
    script = web.joinpath("studio.js").read_text(encoding="utf-8")

    assert '<details id="studio-preview-advanced"' in index
    assert "<summary>Advanced technical details</summary>" in index
    assert 'required("studio-preview-advanced").open = false' in script
    assert 'required("studio-preview-summary").replaceChildren' in script
    assert "currently answered question(s) affected" in script
    assert "historical answer event(s)" in script
    assert "installed-pack provenance record(s)" in script
    assert "Snapshot inventory fingerprint" in script
    assert "Structural blocker codes" in script


def test_studio_raw_template_export_uses_json_media_type() -> None:
    script = files("true_false_processor.web").joinpath("studio.js").read_text(encoding="utf-8")

    request_start = script.index("function jsonRequest(payload)")
    request_end = script.index("function setFeedback", request_start)
    request = script[request_start:request_end]
    export_start = script.index("async function exportTemplate()")
    export_end = script.index("async function exportPack()", export_start)
    export = script[export_start:export_end]

    assert 'headers: { "Content-Type": "application/json" }' in request
    assert 'fetch("/api/templates/export", jsonRequest(' in export


def test_studio_local_pack_reuses_explicit_preview_bindings() -> None:
    index = files("true_false_processor.web").joinpath("index.html").read_text(encoding="utf-8")
    script = files("true_false_processor.web").joinpath("studio.js").read_text(encoding="utf-8")

    assert "Template/pack import parent" in index
    assert "function bindingsForLocalPack(pack)" in script
    assert 'component.target_role === "selected"' in script
    assert "binding.parent_id = parentId" in script
    assert "let localPackPreviewBindings = {}" in script
    assert "localPackPreviewBindings = bindings" in script
    assert "bindings: localPackPreviewBindings" in script
    assert 'setDraftStatus("Pack destination changed.' in script


def test_rendered_domain_acceptance_performs_real_preview_and_apply() -> None:
    acceptance = import_module("true_false_processor.workspace_acceptance")
    source = __import__("inspect").getsource(acceptance._run_studio_acceptance)

    assert 'field("studio-node-title", "Studio Acceptance Domain")' in source
    assert "Definition ID to create (generated automatically): studio_acceptance_domain." in source
    assert 'field("studio-node-id", "Invalid ID")' in source
    assert '_click_by_id(driver, "studio-node-create")' in source
    assert 'expected_operation_kind="create_node"' in source
    assert "bytes_before_preview=before_preview" in source
    assert '_click_by_id(driver, "studio-preview-apply")' in source
    assert "stale_console_errors" in source
    assert '"/api/studio/apply" in stale_console_errors[0]' in source
    assert '"409 (Conflict)" in stale_console_errors[0]' in source
    assert "def set_current(current: WebDriver)" in source
    assert "def select_current(current: WebDriver)" in source
    assert "except StaleElementReferenceException" in source


def test_rendered_impact_checks_are_action_backed_before_append() -> None:
    acceptance = import_module("true_false_processor.workspace_acceptance")
    source = __import__("inspect").getsource(acceptance._run_studio_acceptance)

    impact_append = source.index('checks.append("studio-preview-impact")')
    disclosure_append = source.index('checks.append("studio-progressive-disclosure")')
    divergence_append = source.index('checks.append("studio-pack-divergence")')
    assert source.index("window.__studioPendingApplyDisabled = false") < impact_append
    assert source.index("owned_bytes() == impact_bytes_before") < impact_append
    assert source.index("advanced_summary.send_keys(Keys.SPACE)") < disclosure_append
    assert source.index("advanced_summary.send_keys(Keys.ENTER)") < disclosure_append
    assert source.index('installed_status["status"] == "user-diverged"') < divergence_append
    assert source.index('== [f"question:{studio_pack_question_id}"]') < divergence_append


def test_rendered_existing_definition_and_reversibility_checks_are_action_backed() -> None:
    acceptance = import_module("true_false_processor.workspace_acceptance")
    source = __import__("inspect").getsource(acceptance._run_studio_acceptance)

    existing_append = source.index('checks.append("studio-existing-definition-impact")')
    archive_append = source.index('checks.append("studio-bulk-archive-reversible")')
    restore_append = source.index('checks.append("studio-bulk-restore-reversible")')
    assert source.index('_click_by_id(driver, "studio-question-preview")') < existing_append
    assert source.index("window.__studioLifecyclePendingApplyDisabled = false") < existing_append
    assert source.index("owned_bytes() == lifecycle_impact_bytes") < existing_append
    assert (
        source.index("expected_lifecycle_impact.snapshot_inventory_fingerprint") < existing_append
    )
    assert source.index('edited_pack_status["status"] == "user-diverged"') < existing_append
    assert source.index("destination change did not invalidate") < existing_append
    assert source.index('_click_by_id(driver, "studio-bulk-archive")') < archive_append
    assert (
        source.index("bulk archive preview did not state archive/restore reversibility")
        < archive_append
    )
    assert source.index('_click_by_id(driver, "studio-bulk-restore")') < restore_append
    assert (
        source.index("bulk restore preview did not state archive/restore reversibility")
        < restore_append
    )


def test_rendered_candidate_scope_check_is_action_backed() -> None:
    acceptance = import_module("true_false_processor.workspace_acceptance")
    source = __import__("inspect").getsource(acceptance._run_studio_acceptance)

    candidate_append = source.index('checks.append("studio-candidate-scope-impact")')
    assert source.index("pack_destination_snapshot") < candidate_append
    assert (
        source.index('choose("studio-question-node", pack_destination_node.id)') < candidate_append
    )
    assert source.index("expected_candidate_scopes") < candidate_append
    assert source.index("both areas and their ancestors") < candidate_append
    assert source.index("destination change did not invalidate") < candidate_append
    assert source.index("destination_scorecard") < candidate_append
    assert source.index("seeded_pack_snapshots") < candidate_append


def test_rendered_clone_measure_check_is_action_backed() -> None:
    acceptance = import_module("true_false_processor.workspace_acceptance")
    source = __import__("inspect").getsource(acceptance._run_studio_acceptance)

    clone_append = source.index('checks.append("studio-clone-measure-impact")')
    assert source.index("expected_clone_measure_ids") < clone_append
    assert source.index('_click_by_id(driver, "studio-node-clone")') < clone_append
    assert source.index("__studioClonePendingApplyDisabled") < clone_append
    assert source.index("clone_advanced_text") < clone_append
    assert source.index("cloned_question_ids") < clone_append
    assert source.index("clone_scorecard") < clone_append


def test_rendered_scoring_targets_exact_authored_question_ids() -> None:
    acceptance = import_module("true_false_processor.workspace_acceptance")
    acceptance_source = __import__("inspect").getsource(acceptance._run_studio_acceptance)
    app = files("true_false_processor.web").joinpath("app.js").read_text(encoding="utf-8")

    assert "ui.questionText.dataset.questionId = question.id" in app
    assert "wait_for_question(studio_question_id)" in acceptance_source
    assert "wait_for_question(studio_question_copy_id)" in acceptance_source
    assert '_click_by_id(driver, "previous-question")' in acceptance_source
    assert "created_snapshot_id" in acceptance_source
    assert 'By.CSS_SELECTOR, "#snapshot-select option"' in acceptance_source


def test_rendered_reuse_waits_for_the_visible_studio_tab() -> None:
    acceptance = import_module("true_false_processor.workspace_acceptance")
    source = __import__("inspect").getsource(acceptance._run_studio_acceptance)

    reuse = source[source.index("# Reuse exports are definition-only") :]
    reuse = reuse[: reuse.index("checks.extend(")]
    assert "document.getElementById('app-mode-studio').click()" in reuse
    assert "document.getElementById('studio-reuse-selection').replaceChildren()" in reuse
    assert "current.find_elements(" in reuse
    assert "def activate_reuse_tab(current: WebDriver)" in reuse
    assert "tab.click()" in reuse
    assert "#studio-reuse-selection input[data-node-id]" in reuse
    assert "!panel.hidden" in reuse
    assert "getAttribute('aria-selected')" in reuse
    assert "\"[data-studio-tab-panel='reuse']\"" in reuse
    assert "def select_reuse_root(current: WebDriver)" in reuse
    assert 'execute_script("arguments[0].click();", root_checkbox)' in reuse
    assert "root_checkbox.is_selected()" in reuse
    assert "studio_request_wait.until(activate_reuse_tab)" in reuse
    assert "document.getElementById('studio-local-pack-file')" in source
    assert "template_revision = store.load()[0].revision" in source
    assert "pack_revision = store.load()[0].revision" in source
    assert "path.stat().st_mtime_ns" in source
    assert "backup_before.get(path.resolve())" in source


def test_restart_persistence_checks_activate_their_rendered_modes() -> None:
    acceptance = import_module("true_false_processor.workspace_acceptance")
    source = __import__("inspect").getsource(acceptance.run_rendered_acceptance)
    restart = source[source.index('studio_desktop_path = artifacts / "studio-desktop.png"') :]
    restart = restart[: restart.index("_set_viewport_size(driver, width=390")]

    history = restart.index('_click_by_id(driver, "app-mode-history")')
    pack = restart.index('checks.append("pack-restart-persistence")')
    follow_mode = restart.index('_click_by_id(driver, "app-mode-follow-through")')
    follow = restart.index('checks.append("follow-restart-persistence")')
    studio_mode = restart.index('_click_by_id(driver, "app-mode-studio")')
    studio = restart.index('checks.extend(("studio-restart-persistence"')
    assert history < pack < follow_mode < follow < studio_mode < studio
    assert "button[data-entity-type='question'][data-entity-id='" in restart


def test_studio_acceptance_matrix_is_executable() -> None:
    acceptance = import_module("true_false_processor.workspace_acceptance")
    checks = getattr(acceptance, "STUDIO_ACCEPTANCE_CHECKS", ())

    assert REQUIRED_STUDIO_ACCEPTANCE_CHECKS <= set(checks)


def test_studio_does_not_remove_existing_major_browser_capabilities() -> None:
    index = files("true_false_processor.web").joinpath("index.html").read_text(encoding="utf-8")

    for existing_id in (
        "hierarchy",
        "question-card",
        "review-dashboard",
        "response-history",
        "lifecycle-panel",
        "pack-library",
        "follow-through-dashboard",
    ):
        assert f'id="{existing_id}"' in index
