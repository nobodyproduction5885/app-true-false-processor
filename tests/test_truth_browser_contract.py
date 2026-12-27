from __future__ import annotations

from pathlib import Path

from true_false_processor.truth_acceptance import TRUTH_ACCEPTANCE_CHECKS

ROOT = Path(__file__).resolve().parents[1]


def test_truth_browser_is_first_class_local_and_uses_safe_dom_construction() -> None:
    html = (ROOT / "src/true_false_processor/web/index.html").read_text(encoding="utf-8")
    script = (ROOT / "src/true_false_processor/web/truth.js").read_text(encoding="utf-8")
    style = (ROOT / "src/true_false_processor/web/truth.css").read_text(encoding="utf-8")
    assert 'id="app-mode-ledger"' in html
    assert "True means the authored proposition is established" in html
    assert "Unset / inherit" in html
    assert "innerHTML" not in script
    assert "https://" not in script
    assert "/api/truth/preview" in script and "/api/truth/apply" in script
    assert "@media (max-width: 700px)" in style


def test_truth_owner_confirmation_surfaces_reviewed_proposal_differences() -> None:
    html = (ROOT / "src/true_false_processor/web/index.html").read_text(encoding="utf-8")
    script = (ROOT / "src/true_false_processor/web/truth.js").read_text(encoding="utf-8")

    assert 'id="truth-owner-review"' in html
    assert "review_changes" in script
    assert "plain_language_impact" in script
    assert "truth-owner-review" in script
    assert "Statement" in script
    assert "Context" in script
    assert "Change control" in script
    assert "Affected scope" in script


def test_truth_rendered_acceptance_has_expanded_action_backed_checks() -> None:
    acceptance = (ROOT / "src/true_false_processor/truth_acceptance.py").read_text(encoding="utf-8")
    assert len(TRUTH_ACCEPTANCE_CHECKS) == 71
    assert len(set(TRUTH_ACCEPTANCE_CHECKS)) == 71
    assert "execute_async_script" not in acceptance
    assert "driver.find_element" in acceptance
    assert "truth_store.read_bytes() == before_rejections" in acceptance
    assert "truth-owner-submit" in acceptance
    assert "button:not(.secondary)" in acceptance
    for action in (
        "truth-scope-edit-action",
        "truth-definition-edit-action",
        "truth-external-combined-edit-action",
        "truth-withdrawal-false-action",
        "truth-withdrawal-reject-action",
        "truth-stale-proposal-action",
        "truth-working-copy-block-action",
        "truth-stale-operation-preview-action",
        "truth-stale-rejection-preserves-edit-action",
        "truth-exact-rejection-action",
        "truth-discard-rematerialization-action",
        "truth-scope-qualified-impact-action",
        "truth-local-repository-replacement-action",
        "truth-durable-stale-restart-action",
        "truth-repository-rebinding-action",
        "truth-linked-worktree-exclusion-action",
        "truth-plan-batch-review-action",
        "truth-plan-mobile-review-action",
        "truth-plan-cancel-wrong-phrase-action",
        "truth-plan-single-owner-commit-action",
        "truth-plan-atomic-projection-action",
        "truth-plan-restart-readback",
    ):
        assert action in TRUTH_ACCEPTANCE_CHECKS
