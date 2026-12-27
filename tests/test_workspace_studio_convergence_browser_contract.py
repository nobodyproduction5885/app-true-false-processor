from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).parents[1]


def _opening_tag(document: str, element_id: str) -> str:
    match = re.search(rf"<input\b[^>]*\bid=\"{re.escape(element_id)}\"[^>]*>", document)
    assert match is not None, element_id
    return match.group(0)


def test_hidden_studio_tab_panels_are_removed_from_author_layout() -> None:
    css = (ROOT / "src/true_false_processor/web/studio.css").read_text(encoding="utf-8")

    assert re.search(
        r"\[data-studio-tab-panel\]\[hidden\]\s*\{[^}]*display:\s*none\s*!important",
        css,
        flags=re.DOTALL,
    )


def test_new_definition_ids_are_advanced_optional_controls() -> None:
    html = (ROOT / "src/true_false_processor/web/index.html").read_text(encoding="utf-8")

    for element_id in ("studio-node-id", "studio-measure-id", "studio-question-id"):
        tag = _opening_tag(html, element_id)
        assert " required" not in tag
        assert re.search(
            rf"<details\b[^>]*\bdata-studio-advanced-id[^>]*>.*?"
            rf"\bid=\"{re.escape(element_id)}\".*?</details>",
            html,
            flags=re.DOTALL,
        )


def test_studio_forms_expose_accessible_field_error_targets() -> None:
    html = (ROOT / "src/true_false_processor/web/index.html").read_text(encoding="utf-8")

    for error_id in (
        "studio-node-errors",
        "studio-measure-errors",
        "studio-question-errors",
    ):
        assert f'id="{error_id}"' in html
        assert re.search(
            rf"<[^>]+\bid=\"{error_id}\"[^>]+\brole=\"alert\"",
            html,
        )


def test_studio_browser_has_field_level_validation_and_focus_recovery() -> None:
    javascript = (ROOT / "src/true_false_processor/web/studio.js").read_text(encoding="utf-8")

    assert "aria-invalid" in javascript
    assert "studio-node-errors" in javascript
    assert "studio-measure-errors" in javascript
    assert "studio-question-errors" in javascript
    assert ".focus()" in javascript


def test_studio_tabs_have_semantic_panels_history_and_inactive_control_exclusion() -> None:
    html = (ROOT / "src/true_false_processor/web/index.html").read_text(encoding="utf-8")
    javascript = (ROOT / "src/true_false_processor/web/studio.js").read_text(encoding="utf-8")

    for tab, panel in {
        "structure": "studio-node-form",
        "measures": "studio-measure-form",
        "questions": "studio-question-form",
        "quality": "studio-quality-panel",
        "setup": "studio-setup-panel",
        "reuse": "studio-reuse-panel",
    }.items():
        assert re.search(
            rf'id="studio-tab-{tab}"[^>]+aria-controls="{panel}"',
            html,
        )
        assert re.search(
            rf'id="{panel}"[^>]+role="tabpanel"[^>]+aria-labelledby="studio-tab-{tab}"',
            html,
        )
    assert "studioTabDisabled" in javascript
    assert "control.disabled = true" in javascript
    assert "panel.inert = !active" in javascript
    assert "new MutationObserver" in javascript
    assert "guardInactiveTabPanel(panel)" in javascript
    assert "ArrowRight" in javascript
    assert "popstate" in javascript
    assert 'parameters.set("studio_tab", name)' in javascript


def test_client_validation_precedes_create_preview_requests() -> None:
    javascript = (ROOT / "src/true_false_processor/web/studio.js").read_text(encoding="utf-8")

    for definition in ("Node", "Measure", "Question"):
        start = javascript.index(f"async function preview{definition}")
        validation = javascript.index(f"validate{definition}Form()", start)
        request = javascript.index("previewStudio", start)
        assert validation < request
    assert "invalidatePendingPreview" in javascript
    assert 'required("studio-preview-apply").disabled = true' in javascript
    assert "studioDiagnostic" in javascript
