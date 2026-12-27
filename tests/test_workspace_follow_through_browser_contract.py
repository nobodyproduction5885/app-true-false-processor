from __future__ import annotations

import json
import shutil
import subprocess
from importlib.resources import files
from pathlib import Path

REQUIRED_FOLLOW_THROUGH_ELEMENT_IDS = {
    "follow-through-dashboard",
    "follow-through-summary",
    "follow-through-search",
    "follow-through-status-filter",
    "follow-through-type-filter",
    "follow-through-node-filter",
    "follow-through-list",
    "follow-through-selected-title",
    "follow-through-selected-status",
    "follow-through-selected-links",
    "follow-through-create-form",
    "follow-through-record-type",
    "follow-through-node-id",
    "follow-through-title",
    "follow-through-description",
    "follow-through-target-date",
    "follow-through-rationale",
    "follow-through-tags",
    "follow-through-create",
    "follow-through-update",
    "follow-through-activate",
    "follow-through-complete",
    "follow-through-abandon",
    "follow-through-observation",
    "follow-through-observe",
    "follow-through-event-timeline",
    "follow-through-baseline-snapshot",
    "follow-through-follow-up-snapshot",
    "follow-through-link-baseline",
    "follow-through-link-follow-up",
    "follow-through-longitudinal-summary",
    "follow-through-measure-timeline",
    "follow-through-project-matrix",
    "follow-through-noncausality",
    "follow-through-export-json",
    "follow-through-export-html",
    "follow-through-feedback",
}

REQUIRED_FOLLOW_THROUGH_CHECKS = {
    "follow-dashboard",
    "follow-list-filtering",
    "follow-create-from-insight",
    "follow-create-from-measure",
    "follow-create-from-evidence",
    "follow-record-create",
    "follow-record-update",
    "follow-record-activate",
    "follow-observation-add",
    "follow-event-timeline",
    "follow-async-latest-request-wins",
    "follow-baseline-link",
    "follow-follow-up-link",
    "follow-longitudinal-timeline",
    "follow-longitudinal-overlays",
    "follow-definition-change-refusal",
    "follow-project-matrix",
    "follow-project-matrix-semantic-equivalence",
    "follow-non-causality-notice",
    "follow-record-complete",
    "follow-record-abandon",
    "follow-search",
    "follow-json-export",
    "follow-html-export",
    "follow-backup-roundtrip",
    "follow-template-exclusion",
    "follow-pack-exclusion",
    "follow-no-automatic-action",
    "follow-refresh-persistence",
    "follow-restart-persistence",
    "follow-desktop-layout",
    "follow-mobile-layout",
    "follow-keyboard-focus",
    "follow-console-clean",
    "follow-no-external-requests",
}

REQUIRED_LONGITUDINAL_OVERLAY_TYPES = {
    "record_creation": "Record created",
    "activation": "Record activated",
    "observation": "Observation recorded",
    "completion": "Record completed",
    "abandonment": "Record abandoned",
    "baseline_snapshot": "Baseline snapshot",
    "follow_up_snapshot": "Follow-up snapshot",
}


def test_follow_through_browser_assets_and_controls_are_packaged() -> None:
    web = files("true_false_processor.web")
    index = web.joinpath("index.html").read_text(encoding="utf-8")
    script = web.joinpath("follow-through.js").read_text(encoding="utf-8")
    styles = web.joinpath("follow-through.css").read_text(encoding="utf-8")

    assert 'src="/follow-through.js"' in index
    assert 'href="/follow-through.css"' in index
    for element_id in REQUIRED_FOLLOW_THROUGH_ELEMENT_IDS:
        assert f'id="{element_id}"' in index
    assert "innerHTML" not in script
    assert "https://" not in script
    assert "http://" not in script
    assert "generate-plan" not in script
    assert "automatic action" not in script.casefold()
    assert "no action is created automatically" in index.casefold()
    assert "does not establish causation" in (index + script).casefold()
    assert "display: grid" in styles or "display:grid" in styles


def test_follow_through_sources_are_deliberate_and_deterministic() -> None:
    app = files("true_false_processor.web").joinpath("app.js").read_text(encoding="utf-8")

    assert "deterministicInsightReference" in app
    assert "insight:${kind}:${attribute}:${questions}" in app
    assert "function sha256Hex(value)" in app
    assert "reference.length <= 256" in app
    assert "sha256_${sha256Hex(reference)}" in app
    assert "follow-through:prefill" in app
    assert "Create follow-through from this insight" in app
    assert "Create follow-through from this measure" in app
    assert "Create follow-through from this evidence" in app
    assert "title: insight.title" not in app
    assert "description: insight.summary" not in app

    follow_script = (
        files("true_false_processor.web").joinpath("follow-through.js").read_text(encoding="utf-8")
    )
    assert "payload.baseline_snapshot_id" not in follow_script
    assert "pendingBaselineSnapshotId" in follow_script
    assert "use Link baseline to append the explicit snapshot-link event" in follow_script


def test_review_session_links_render_and_send_plural_with_legacy_fallback() -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required for the browser link regression"
    script_path = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "true_false_processor"
        / "web"
        / "follow-through.js"
    )
    javascript = r"""
const {
  followThroughReviewSessionIds,
  followThroughReviewSessionPayload,
} = require(process.argv[1]);
const plural = followThroughReviewSessionIds({
  linked_review_session_ids: ["review_one", "review_two", "review_one"],
  linked_review_session_id: "ignored_legacy",
});
const legacy = followThroughReviewSessionIds({linked_review_session_id: "review_legacy"});
process.stdout.write(JSON.stringify({
  plural,
  labels: plural.map((id) => `Review: ${id}`),
  createPayload: followThroughReviewSessionPayload(plural),
  updatePayload: followThroughReviewSessionPayload(plural),
  legacy,
}));
"""
    result = subprocess.run(  # noqa: S603
        [node, "-e", javascript, str(script_path)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "plural": ["review_one", "review_two"],
        "labels": ["Review: review_one", "Review: review_two"],
        "createPayload": {"linked_review_session_ids": ["review_one", "review_two"]},
        "updatePayload": {"linked_review_session_ids": ["review_one", "review_two"]},
        "legacy": ["review_legacy"],
    }

    script = script_path.read_text(encoding="utf-8")
    assert "followThroughReviewSessionIds(record)" in script
    assert "followThroughReviewSessionPayload(sourceDraft.reviewSessionIds)" in script


def test_longitudinal_overlays_render_all_supported_temporal_annotations() -> None:
    web = files("true_false_processor.web")
    script = web.joinpath("follow-through.js").read_text(encoding="utf-8")
    styles = web.joinpath("follow-through.css").read_text(encoding="utf-8")

    assert "const LONGITUDINAL_OVERLAY_TYPES = Object.freeze" in script
    for overlay_type, label in REQUIRED_LONGITUDINAL_OVERLAY_TYPES.items():
        assert f'{overlay_type}: "{label}"' in script
    assert "Array.isArray(series.overlays)" in script
    assert "renderLongitudinalOverlay" in script
    assert "annotation.dataset.overlayType = overlay.overlay_type" in script
    assert "follow-through-temporal-stream" in script
    assert "does not establish causation or effectiveness" in script
    assert ".follow-through-overlay" in styles
    assert "textContent = overlay.note" not in script


def test_longitudinal_selector_autoselects_the_first_linked_measure() -> None:
    script = (
        files("true_false_processor.web").joinpath("follow-through.js").read_text(encoding="utf-8")
    )
    populate_start = script.index("function populateLongitudinalAttributes()")
    populate_end = script.index("function renderLongitudinalPoint", populate_start)
    populate = script[populate_start:populate_end]

    assert "if (current &&" in populate
    assert "ui.longitudinalAttribute.selectedIndex = 1" in populate


def test_overlay_rendering_does_not_autofill_human_authored_fields() -> None:
    script = (
        files("true_false_processor.web").joinpath("follow-through.js").read_text(encoding="utf-8")
    )

    prefill_start = script.index("async function prefillFromSource(detail)")
    prefill_end = script.index("function exportSelected", prefill_start)
    prefill = script[prefill_start:prefill_end]

    assert "clearHumanFields();" in prefill
    for field in ("title", "description", "rationale"):
        assert f"ui.{field}.value =" not in prefill
        assert f"ui.{field}.value = overlay" not in script


def test_source_prefill_refreshes_revision_before_enabling_creation() -> None:
    index = files("true_false_processor.web").joinpath("index.html").read_text(encoding="utf-8")
    script = (
        files("true_false_processor.web").joinpath("follow-through.js").read_text(encoding="utf-8")
    )

    prefill_start = script.index("async function prefillFromSource(detail)")
    prefill_end = script.index("function exportSelected", prefill_start)
    prefill = script[prefill_start:prefill_end]

    assert 'data-revision-state="idle"' in index
    assert 'ui.sourceLinks.dataset.revisionState = "pending"' in prefill
    assert 'loadRecords("", { selectAfterLoad: false })' in prefill
    assert 'ui.sourceLinks.dataset.revisionState = "ready"' in prefill
    assert 'ui.sourceLinks.dataset.revisionState = "error"' in prefill
    assert prefill.index("ui.create.disabled = true") < prefill.index("await loadRecords")
    assert prefill.index('ui.sourceLinks.dataset.revisionState = "ready"') < prefill.index(
        "ui.create.disabled = false"
    )
    assert 'ui.sourceLinks.dataset.revisionState === "pending"' in script
    assert 'ui.sourceLinks.dataset.revisionState === "error"' in script


def test_follow_through_acceptance_matrix_is_executable() -> None:
    from true_false_processor.workspace_acceptance import FOLLOW_THROUGH_ACCEPTANCE_CHECKS

    assert REQUIRED_FOLLOW_THROUGH_CHECKS <= set(FOLLOW_THROUGH_ACCEPTANCE_CHECKS)


def test_follow_through_acceptance_waits_for_the_rendered_measure_chip() -> None:
    root = Path(__file__).resolve().parents[1]
    acceptance = (root / "src" / "true_false_processor" / "workspace_acceptance.py").read_text(
        encoding="utf-8"
    )

    measure_step = acceptance[acceptance.index("measure_buttons[0].click()") :]
    measure_step = measure_step[: measure_step.index('checks.append("follow-create-from-measure")')]
    assert '"Measure:"' in measure_step
    assert "attribute_id in current.find_element" not in measure_step


def test_studio_follow_through_acceptance_waits_for_current_revision() -> None:
    root = Path(__file__).resolve().parents[1]
    acceptance = (root / "src" / "true_false_processor" / "workspace_acceptance.py").read_text(
        encoding="utf-8"
    )

    follow_step = acceptance[
        acceptance.index("button.follow-through-source-button[data-question-id=") :
    ]
    follow_step = follow_step[
        : follow_step.index('checks.append("studio-follow-through-compatibility")')
    ]
    assert '"data-revision-state"' in follow_step
    assert '== "ready"' in follow_step
    assert 'find_element(By.ID, "follow-through-create").is_enabled()' in follow_step
    assert "studio_request_wait.until(" in follow_step


def test_follow_through_acceptance_samples_overlays_atomically() -> None:
    root = Path(__file__).resolve().parents[1]
    acceptance = (root / "src" / "true_false_processor" / "workspace_acceptance.py").read_text(
        encoding="utf-8"
    )
    overlay_step = acceptance[acceptance.index("def overlay_snapshot_ready(") :]
    overlay_step = overlay_step[
        : overlay_step.index('checks.append("follow-non-causality-notice")')
    ]

    assert "wait.until(overlay_snapshot_ready)" in overlay_step
    assert 'pointCount: timeline.querySelectorAll(".follow-through-point").length' in acceptance
    assert 'timeline.querySelectorAll("[data-overlay-type]")' in overlay_step
    assert "overlay_boundaries = driver.find_elements" not in overlay_step


def test_follow_through_acceptance_synchronizes_refresh_and_snapshot_controls() -> None:
    root = Path(__file__).resolve().parents[1]
    acceptance = (root / "src" / "true_false_processor" / "workspace_acceptance.py").read_text(
        encoding="utf-8"
    )

    assert "def _select_option_value(" in acceptance
    assert "select.dispatchEvent(new Event('change', { bubbles: true }))" in acceptance
    follow_step = acceptance[acceptance.index("driver.refresh()") :]
    follow_step = follow_step[: follow_step.index('checks.append("follow-follow-up-link")')]
    assert (
        'find_element(By.ID, "follow-through-selected-title").text == updated_title' in follow_step
    )
    assert "_select_option_value(" in follow_step


def test_async_renderers_are_latest_request_wins() -> None:
    script = (
        files("true_false_processor.web").joinpath("follow-through.js").read_text(encoding="utf-8")
    )

    for generation in (
        "recordsRequestGeneration",
        "selectionRequestGeneration",
        "workspaceContextRequestGeneration",
        "longitudinalRequestGeneration",
        "matrixRequestGeneration",
        "snapshotRequestGeneration",
    ):
        assert f"let {generation} = 0" in script
        assert f"++{generation}" in script or f"{generation} += 1" in script
        assert f"requestGeneration !== {generation}" in script
    assert "projectAttributeId() !== attributeId" in script
    assert "selectedRecord.id !== recordId" in script
    assert "ui.longitudinalAttribute.value !== attributeId" in script
    assert "nextWorkspaceState = await api" in script
    assert "workspaceState = nextWorkspaceState" in script
    assert "function invalidateSelectionRequests()" in script
    assert script.count("invalidateSelectionRequests();") >= 3
    assert "if (requestGeneration === snapshotRequestGeneration) throw error" in script
    assert "if (requestGeneration === matrixRequestGeneration) throw error" in script
    assert "if (requestGeneration === longitudinalRequestGeneration) throw error" in script
    assert "if (isProjectAttribute(ui.measureFilter.value))" in script
    assert "let intentGeneration = 0" in script
    assert "function beginMutation()" in script
    assert "function finishMutation(result, requestIntent)" in script
    assert "class FollowThroughRevisionLedger" in script
    assert "this.selectedRecordRevision = committedRevision" in script
    assert script.count("revisions.clearSelected();") == 2
    assert script.count("selectedMutationIdentity(revisions, recordId)") == 5
    assert "loadDetail: (targetId) => api(`/api/follow-through/record?" in script
    selection = script[script.index("async function selectRecord") :]
    selection = selection[: selection.index("function createPayload")]
    assert "/api/follow-through/timeline" not in selection
    assert selection.index("if (!prepared") < selection.index("revisions.commitSelected")


def test_project_matrix_renders_explicit_missing_cell_explanation() -> None:
    script = (
        files("true_false_processor.web").joinpath("follow-through.js").read_text(encoding="utf-8")
    )
    renderer = script[script.index("function renderMatrix") :]
    renderer = renderer[: renderer.index("async function waitForNewSnapshot")]

    assert "for (const cell of row.cells || [])" in renderer
    assert 'cell.incompatibility_reason || "No"' in renderer


def test_project_matrix_rendering_exposes_atomic_identity_and_metric_metadata() -> None:
    script = (
        files("true_false_processor.web").joinpath("follow-through.js").read_text(encoding="utf-8")
    )
    renderer = script[script.index("function renderMatrix") :]
    renderer = renderer[: renderer.index("async function waitForNewSnapshot")]

    for metadata in (
        "workspaceRevision",
        "responsesRevision",
        "attributeId",
        "nodeId",
        "comparable",
        "definitionSha256",
        "score",
        "completeness",
        "freshness",
        "incompatibilityReason",
    ):
        assert f"dataset.{metadata}" in renderer


def test_project_matrix_snapshot_wait_rejects_stale_revisions_atomically() -> None:
    from true_false_processor.workspace_acceptance import _project_matrix_snapshot_ready

    snapshot = {
        "workspaceRevision": "2",
        "responsesRevision": "5",
        "caption": "Project measures remain source-preserving scoped values.",
        "headers": [],
        "hasFooter": False,
        "rows": [
            {
                "attributeId": "project_clarity",
                "nodeId": node_id,
                "comparable": "true",
                "incompatibilityReason": "",
            }
            for node_id in ("first_project", "first_project_2")
        ],
    }

    class MatrixDriver:
        def __init__(self) -> None:
            self.calls = 0

        def execute_script(self, script: str) -> dict[str, object]:
            self.calls += 1
            assert 'querySelector("#follow-through-project-matrix")' in script
            assert 'querySelectorAll("tbody tr")' in script
            return snapshot

    stale_driver = MatrixDriver()
    assert (
        _project_matrix_snapshot_ready(  # type: ignore[arg-type]
            stale_driver,
            workspace_revision=3,
            responses_revision=5,
            attribute_id="project_clarity",
            node_ids=("first_project", "first_project_2"),
            comparable=True,
        )
        is False
    )
    assert stale_driver.calls == 1

    current_driver = MatrixDriver()
    ready = _project_matrix_snapshot_ready(  # type: ignore[arg-type]
        current_driver,
        workspace_revision=2,
        responses_revision=5,
        attribute_id="project_clarity",
        node_ids=("first_project", "first_project_2"),
        comparable=True,
    )
    assert isinstance(ready, dict)
    assert current_driver.calls == 1


def test_semantic_matrix_acceptance_uses_a_real_clone_and_revision_keyed_dom_probe() -> None:
    root = Path(__file__).resolve().parents[1]
    acceptance = (root / "src" / "true_false_processor" / "workspace_acceptance.py").read_text(
        encoding="utf-8"
    )
    fixture = acceptance[acceptance.index("def _run_project_matrix_semantic_acceptance(") :]
    fixture = fixture[: fixture.index("def _run_lifecycle_acceptance(")]

    assert 'node_id="first_project"' in fixture
    assert 'title="Semantic Twin Project"' in fixture
    assert "clone.preview.question_id_map" in fixture
    assert "set(source_question_ids).isdisjoint(clone_question_ids)" in fixture
    assert "_project_matrix_snapshot_ready" in fixture
    assert "workspace_revision=positive_workspace.revision" in fixture
    assert "responses_revision=positive_responses.revision" in fixture
    assert "workspace_revision=incompatible_workspace.revision" in fixture
    assert '"The measure definition differs across projects."' in fixture
    assert 'checks.append("follow-project-matrix-semantic-equivalence")' in fixture


def test_failed_newer_selection_keeps_visible_form_cas_revision() -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required for the executable browser revision regression"
    script_path = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "true_false_processor"
        / "web"
        / "follow-through.js"
    )
    javascript = r"""
const {
  FollowThroughRevisionLedger,
  prepareFollowThroughSelection,
  selectedMutationIdentity,
} = require(process.argv[1]);

function deferred() {
  let resolve;
  const promise = new Promise((next) => { resolve = next; });
  return { promise, resolve };
}

(async () => {
  const revisionN = 7;
  const revisionNPlusOne = 8;
  const revisions = new FollowThroughRevisionLedger(revisionN);
  revisions.commitSelected(revisionN);
  const visibleRecord = { id: "record_a", title: "Visible A at N" };

  // A list refresh may learn N+1 without replacing the form that is still visibly bound to N.
  revisions.observeGlobal(revisionNPlusOne);
  const detail = deferred();
  const context = deferred();
  const pendingSelection = prepareFollowThroughSelection({
    recordId: visibleRecord.id,
    loadDetail: () => detail.promise,
    loadContext: () => context.promise,
    isCurrent: () => true,
  });
  detail.resolve({
    follow_through_revision: revisionNPlusOne,
    record: { id: "record_a", node_id: "changed_node", title: "Changed A at N+1" },
    events: [{ event_id: "event_n_plus_one" }],
  });
  await new Promise((resolve) => setImmediate(resolve));
  context.resolve(false);
  const prepared = await pendingSelection;
  if (prepared) {
    revisions.commitSelected(prepared.followThroughRevision);
  }

  const capturedUpdate = {
    ...selectedMutationIdentity(revisions, visibleRecord.id),
    changes: { title: visibleRecord.title },
  };
  process.stdout.write(JSON.stringify({
    prepared,
    globalRevision: revisions.globalRevision,
    selectedRecordRevision: revisions.selectedRecordRevision,
    capturedUpdate,
  }));
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
"""
    result = subprocess.run(  # noqa: S603
        [node, "-e", javascript, str(script_path)],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    captured = json.loads(result.stdout)
    assert captured == {
        "prepared": None,
        "globalRevision": 8,
        "selectedRecordRevision": 7,
        "capturedUpdate": {
            "expected_revision": 7,
            "record_id": "record_a",
            "changes": {"title": "Visible A at N"},
        },
    }


def test_rendered_acceptance_exercises_deferred_response_races() -> None:
    root = Path(__file__).resolve().parents[1]
    acceptance = (root / "src" / "true_false_processor" / "workspace_acceptance.py").read_text(
        encoding="utf-8"
    )

    assert "INTENTIONAL_STALE_MUTATION_REJECTION" in acceptance
    assert "INTENTIONAL_CONTEXT_FAILURE" in acceptance
    assert 'id: "synthetic_context_record"' in acceptance
    assert "capturedUpdateId" in acceptance
    assert "Page.addScriptToEvaluateOnNewDocument" in acceptance
    assert "window.__tfpStartupRaceResult" in acceptance
    assert 'checks.append("follow-async-latest-request-wins")' in acceptance


def test_release_verifier_requires_follow_through_assets_and_contracts() -> None:
    root = Path(__file__).resolve().parents[1]
    verifier = (root / "scripts" / "verify_release_candidate.py").read_text(encoding="utf-8")
    for required in (
        "true_false_processor/workspace_follow_through.py",
        "true_false_processor/workspace_follow_through_store.py",
        "true_false_processor/workspace_follow_through_http.py",
        "true_false_processor/schemas/workspace-follow-through-v1.schema.json",
        "true_false_processor/web/follow-through.js",
        "true_false_processor/web/follow-through.css",
        "docs/FOLLOW_THROUGH_AND_LONGITUDINAL.md",
        "PROJECT_RULESET.md",
    ):
        assert required in verifier


def test_existing_browser_capabilities_remain_present() -> None:
    index = files("true_false_processor.web").joinpath("index.html").read_text(encoding="utf-8")

    for existing_id in (
        "hierarchy",
        "question-card",
        "review-dashboard",
        "response-history",
        "lifecycle-panel",
        "pack-library",
    ):
        assert f'id="{existing_id}"' in index
