from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_visible_ledger_exposes_complete_maintenance_and_review_actions() -> None:
    html = (ROOT / "src/true_false_processor/web/index.html").read_text(encoding="utf-8")
    script = (ROOT / "src/true_false_processor/web/truth.js").read_text(encoding="utf-8")
    for control_id in (
        "truth-scope-maintenance-form",
        "truth-scope-archive",
        "truth-definition-maintenance-form",
        "truth-definition-archive",
        "truth-change-control",
        "truth-reaffirm",
        "truth-format-agent",
        "truth-owner-dialog",
        "truth-owner-input",
        "truth-owner-submit",
    ):
        assert f'id="{control_id}"' in html
    for action in (
        '"rescope"',
        'operation("archive_scope"',
        'operation("update_truth"',
        'operation("archive_truth"',
        'operation("change_control"',
        'operation("reaffirm"',
        'operation("revert"',
        "/api/truth/owner/challenge",
        "/api/truth/owner/confirm",
        "withdrawal_choice",
    ):
        assert action in script
    assert "owner_confirmed" not in script
    assert "innerHTML" not in script


def test_rendered_truth_checks_use_visible_controls_not_browser_fetch_injection() -> None:
    acceptance = (ROOT / "src/true_false_processor/truth_acceptance.py").read_text(encoding="utf-8")
    assert "execute_async_script" not in acceptance
    assert "execute_script" not in acceptance
    assert "_browser_json" not in acceptance
    assert "def _activate_visible" in acceptance
    assert "element.send_keys(Keys.SPACE)" in acceptance
    assert '_activate_visible(driver.find_element(By.ID, "truth-sync"))' in acceptance
    assert "preview_text = (" in acceptance
    assert '"Preview discard working change"' in acceptance
    assert '"Apply exact rematerialization"' in acceptance
    assert "_activate_visible(preview)" in acceptance
    assert "_activate_visible(apply)" in acceptance
    assert '_activate_visible(driver.find_element(By.ID, "truth-reaffirm"))' in acceptance
    assert '_activate_visible(driver.find_element(By.ID, "truth-owner-submit"))' in acceptance


def test_batch_plan_surface_reviews_every_step_through_one_apply_path() -> None:
    html = (ROOT / "src/true_false_processor/web/index.html").read_text(encoding="utf-8")
    script = (ROOT / "src/true_false_processor/web/truth.js").read_text(encoding="utf-8")
    for control in (
        "truth-plan-form",
        "truth-plan-import-form",
        "truth-plan-review",
        "truth-plan-apply",
    ):
        assert f'id="{control}"' in html
    assert '"/api/truth/plan/preview"' in script
    assert '"/api/truth/plan/apply"' in script
    assert "for (const change of preview.operation_changes)" in script
    assert "renderPlanReview(reviewRegion, review)" in script
    assert "dialog.oncancel" in script
    assert "localStorage" not in script and "sessionStorage" not in script
