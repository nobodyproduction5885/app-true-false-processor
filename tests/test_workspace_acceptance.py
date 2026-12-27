from __future__ import annotations

import inspect
import json
import tomllib
from pathlib import Path

import pytest

from true_false_processor import workspace_acceptance
from true_false_processor.cli import build_parser
from true_false_processor.workspace_acceptance import (
    HUMAN_PROFILE_TITLE,
    REVIEW_ACCEPTANCE_CHECKS,
    RenderedAcceptanceReport,
    _click_exact_button_text,
    _close_runtime,
    _completed_studio_export_pair,
    _element_value_is,
    _failure_report_payload,
    _has_visible_focus_indicator,
    _open_closest_details,
    _open_descendant_details,
    _progress_changed,
    _select_has_option,
    _select_has_scoped_options,
    _select_option_values,
    _set_viewport_size,
    external_request_urls,
    extract_network_request_urls,
    extract_severe_console_errors,
)
from true_false_processor.workspace_defaults import default_workspace

ROOT = Path(__file__).parents[1]


def _performance_entry(url: str) -> dict[str, object]:
    return {
        "message": json.dumps(
            {
                "message": {
                    "method": "Network.requestWillBeSent",
                    "params": {"request": {"url": url}},
                }
            }
        )
    }


def test_acceptance_root_title_matches_the_default_workspace() -> None:
    workspace = default_workspace()
    root = next(node for node in workspace.nodes if node.id == workspace.human_id)

    assert root.title == HUMAN_PROFILE_TITLE


def test_network_log_extraction_is_deterministic_and_http_only() -> None:
    entries = [
        _performance_entry("http://127.0.0.1:8765/app.js"),
        _performance_entry("https://example.invalid/track"),
        _performance_entry("http://127.0.0.1:8765/app.js"),
        _performance_entry("data:image/svg+xml,ignored"),
        {"message": "not-json"},
    ]

    assert extract_network_request_urls(entries) == (
        "http://127.0.0.1:8765/app.js",
        "https://example.invalid/track",
    )


def test_external_request_filter_allows_only_declared_local_hosts() -> None:
    urls = (
        "http://127.0.0.1:8765/",
        "http://localhost:8765/styles.css",
        "http://127.0.0.1.example.invalid/track",
        "http://localhost.example.invalid/track",
        "http://127.0.0.1@evil.invalid/track",
        "https://example.invalid/track",
    )

    assert external_request_urls(
        urls,
        allowed_hosts={"127.0.0.1", "localhost"},
    ) == (
        "http://127.0.0.1.example.invalid/track",
        "http://127.0.0.1@evil.invalid/track",
        "http://localhost.example.invalid/track",
        "https://example.invalid/track",
    )


def test_severe_console_extraction_does_not_exempt_favicon_failures() -> None:
    entries = [
        {"level": "INFO", "message": "ignored"},
        {"level": "SEVERE", "message": "https://local.invalid/favicon.ico failed"},
        {"level": "SEVERE", "message": "Uncaught Error: broken"},
    ]

    assert extract_severe_console_errors(entries) == (
        "Uncaught Error: broken",
        "https://local.invalid/favicon.ico failed",
    )


def test_failure_report_retains_console_errors_and_external_urls(tmp_path: Path) -> None:
    payload = _failure_report_payload(
        error=RuntimeError("browser console contains severe errors"),
        checks=["desktop-layout"],
        artifacts=tmp_path,
        request_urls=("http://127.0.0.1:8765/", "https://example.invalid/track"),
        console_errors=("Uncaught Error: broken",),
        external_requests=("https://example.invalid/track",),
    )

    assert payload["request_urls"] == [
        "http://127.0.0.1:8765/",
        "https://example.invalid/track",
    ]
    assert payload["console_errors"] == ["Uncaught Error: broken"]
    assert payload["external_requests"] == ["https://example.invalid/track"]
    assert payload["exception_class"] == "RuntimeError"
    assert payload["error"] == "RuntimeError"
    assert payload["completed_check_count"] == 1


def test_studio_export_pair_waits_for_both_finalized_downloads(tmp_path: Path) -> None:
    existing = tmp_path / "scorecard.json"
    existing.write_text("{}", encoding="utf-8")
    template_partial = tmp_path / "template_example.json.crdownload"
    template_partial.write_text("partial", encoding="utf-8")
    pack = tmp_path / "studio_export.pack.json"
    pack.write_text("{}", encoding="utf-8")

    assert _completed_studio_export_pair(tmp_path, {existing.resolve()}) is None

    template_partial.rename(tmp_path / "template_example.json")
    result = _completed_studio_export_pair(tmp_path, {existing.resolve()})

    assert result is not None
    assert result[0].name == "template_example.json"
    assert result[1].name == "studio_export.pack.json"


def test_studio_acceptance_uses_long_state_wait_after_archive_refresh() -> None:
    source = inspect.getsource(workspace_acceptance._run_studio_acceptance)

    assert "inactive = studio_request_wait.until(" in source
    assert 'intended_check="studio-bulk-restore-reversible"' in source
    assert "expected_stable_ids=[studio_question_id]" in source


def test_runtime_cleanup_stops_server_when_driver_quit_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cleanup_calls: list[tuple[object, object]] = []
    server = object()
    thread = object()

    class FailingDriver:
        def quit(self) -> None:
            raise RuntimeError("driver disconnected")

    def record_stop(candidate_server: object, candidate_thread: object) -> None:
        cleanup_calls.append((candidate_server, candidate_thread))

    monkeypatch.setattr(workspace_acceptance, "_stop_server", record_stop)

    with pytest.raises(RuntimeError, match="driver disconnected"):
        _close_runtime(
            FailingDriver(),  # type: ignore[arg-type]
            server,  # type: ignore[arg-type]
            thread,  # type: ignore[arg-type]
        )

    assert cleanup_calls == [(server, thread)]


def test_rendered_evidence_helper_opens_the_nearest_details() -> None:
    calls: list[tuple[str, tuple[object, ...]]] = []

    class ScriptDriver:
        def execute_script(self, script: str, *args: object) -> None:
            calls.append((script, args))

    _open_closest_details(ScriptDriver(), "evidence")  # type: ignore[arg-type]

    assert calls[0][1] == ("evidence",)
    assert "closest('details')" in calls[0][0]
    assert "details.open = true" in calls[0][0]


def test_rendered_evidence_helper_opens_nested_ledgers() -> None:
    calls: list[tuple[str, tuple[object, ...]]] = []

    class ScriptDriver:
        def execute_script(self, script: str, *args: object) -> None:
            calls.append((script, args))

    _open_descendant_details(ScriptDriver(), "evidence")  # type: ignore[arg-type]

    assert calls[0][1] == ("evidence",)
    assert "querySelectorAll('details')" in calls[0][0]
    assert "details.open = true" in calls[0][0]


def test_visible_focus_helper_checks_computed_indicator() -> None:
    calls: list[str] = []

    class ScriptDriver:
        def execute_script(self, script: str) -> bool:
            calls.append(script)
            return True

    assert _has_visible_focus_indicator(ScriptDriver())  # type: ignore[arg-type]
    assert "document.activeElement" in calls[0]
    assert "outlineWidth" in calls[0]
    assert "boxShadow" in calls[0]


def test_async_button_click_reacquires_after_a_stale_render() -> None:
    from selenium.common.exceptions import StaleElementReferenceException

    clicked: list[str] = []

    class StaleButton:
        @property
        def text(self) -> str:
            raise StaleElementReferenceException("rerendered")

    class ReadyButton:
        text = "node: First Meaningful Project"

        def is_displayed(self) -> bool:
            return True

        def is_enabled(self) -> bool:
            return True

        def click(self) -> None:
            clicked.append(self.text)

    class SearchDriver:
        def __init__(self) -> None:
            self.calls = 0

        def find_elements(self, by: str, selector: str) -> list[object]:
            self.calls += 1
            assert by == "css selector"
            assert selector == "#search-results button"
            return [StaleButton()] if self.calls == 1 else [ReadyButton()]

    driver = SearchDriver()
    _click_exact_button_text(  # type: ignore[arg-type]
        driver,
        selector="#search-results button",
        text="node: First Meaningful Project",
        timeout=1,
    )

    assert driver.calls == 2
    assert clicked == ["node: First Meaningful Project"]


def test_viewport_helper_uses_exact_edge_device_metrics() -> None:
    cdp_calls: list[tuple[str, dict[str, object]]] = []

    class ViewportDriver:
        def execute_cdp_cmd(self, command: str, parameters: dict[str, object]) -> None:
            cdp_calls.append((command, parameters))

        def execute_script(self, script: str) -> list[int]:
            assert "window.innerWidth" in script
            assert "window.innerHeight" in script
            return [390, 844]

    _set_viewport_size(ViewportDriver(), width=390, height=844)  # type: ignore[arg-type]

    assert cdp_calls == [
        (
            "Emulation.setDeviceMetricsOverride",
            {"width": 390, "height": 844, "deviceScaleFactor": 1, "mobile": False},
        )
    ]


def test_review_acceptance_contract_has_required_named_checks() -> None:
    assert REVIEW_ACCEPTANCE_CHECKS == (
        "review-dashboard",
        "review-session-start",
        "review-session-progress",
        "answer-changed",
        "answer-reaffirmed",
        "answer-cleared",
        "response-history",
        "review-session-complete",
        "review-session-abandon",
        "review-persistence",
        "review-restart-persistence",
        "review-freshness",
        "review-due-evidence",
    )


def test_packaged_app_declares_a_non_network_favicon() -> None:
    html = (ROOT / "src/true_false_processor/web/index.html").read_text(encoding="utf-8")

    assert '<link rel="icon" href="data:,">' in html


def test_question_history_refresh_completes_before_question_form_reset() -> None:
    javascript = (ROOT / "src/true_false_processor/web/app.js").read_text(encoding="utf-8")

    refresh_start = javascript.index("async function refreshQuestionHistory()")
    refresh_end = javascript.index("\n}\n", refresh_start)
    refresh_body = javascript[refresh_start:refresh_end]
    assert "await loadQuestionHistory()" in refresh_body

    handler_start = javascript.index('document.querySelector("#question-form").addEventListener')
    handler_end = javascript.index("\n});", handler_start)
    handler_body = javascript[handler_start:handler_end]
    assert handler_body.index("await loadState(selectedNodeId)") < handler_body.index(
        "event.target.reset()"
    )


def test_select_option_wait_uses_one_atomic_dom_probe() -> None:
    calls: list[tuple[str, tuple[object, ...]]] = []

    class ScriptDriver:
        def execute_script(self, script: str, *args: object) -> bool:
            calls.append((script, args))
            return True

    assert _select_has_option(  # type: ignore[arg-type]
        ScriptDriver(),
        select_id="question-attribute",
        option_text="Acceptance Confidence",
    )
    assert calls[0][1] == ("question-attribute", "Acceptance Confidence")
    assert "Array.from(select.options).some" in calls[0][0]


def test_select_option_values_use_one_atomic_dom_read() -> None:
    calls: list[tuple[str, tuple[object, ...]]] = []

    class ScriptDriver:
        def execute_script(self, script: str, *args: object) -> list[str]:
            calls.append((script, args))
            return ["personal_agency_capacity", "acceptance_confidence"]

    assert _select_option_values(  # type: ignore[arg-type]
        ScriptDriver(),
        select_id="question-attribute",
    ) == ("personal_agency_capacity", "acceptance_confidence")
    assert calls[0][1] == ("question-attribute",)
    assert "Array.from(select.options" in calls[0][0]


def test_scoped_option_wait_requires_target_and_excludes_cross_scope() -> None:
    class ScriptDriver:
        values = ["acceptance_confidence"]

        def execute_script(self, _script: str, *_args: object) -> list[str]:
            return self.values

    driver = ScriptDriver()
    assert _select_has_scoped_options(  # type: ignore[arg-type]
        driver,
        select_id="question-attribute",
        required_value="acceptance_confidence",
        excluded_value="personal_agency_capacity",
    )
    driver.values.append("personal_agency_capacity")
    assert not _select_has_scoped_options(  # type: ignore[arg-type]
        driver,
        select_id="question-attribute",
        required_value="acceptance_confidence",
        excluded_value="personal_agency_capacity",
    )


def test_progress_wait_detects_the_new_rendered_value() -> None:
    class TextElement:
        text = "1 of 1 answered"

    class ElementDriver:
        def find_element(self, by: str, value: str) -> TextElement:
            assert (by, value) == ("id", "progress")
            return TextElement()

    assert _progress_changed(  # type: ignore[arg-type]
        ElementDriver(),
        previous="0 of 1 answered",
    )


def test_form_reset_wait_uses_one_atomic_dom_probe() -> None:
    calls: list[tuple[str, tuple[object, ...]]] = []

    class ScriptDriver:
        def execute_script(self, script: str, *args: object) -> bool:
            calls.append((script, args))
            return True

    assert _element_value_is(  # type: ignore[arg-type]
        ScriptDriver(),
        element_id="custom-question-text",
        value="",
    )
    assert calls[0][1] == ("custom-question-text", "")
    assert "element.value === arguments[1]" in calls[0][0]


def test_rendered_acceptance_report_is_json_ready() -> None:
    report = RenderedAcceptanceReport(
        status="pass",
        browser_name="MicrosoftEdge",
        browser_version="150.0",
        headless=True,
        checks=("desktop-layout", "mobile-layout"),
        screenshots=("desktop.png", "mobile.png"),
        downloads=("scorecard.json", "scorecard.html"),
        request_urls=("http://127.0.0.1:8765/",),
        console_errors=(),
        external_requests=(),
        artifacts_directory="acceptance-artifacts",
    )

    document = report.to_dict()
    assert document["status"] == "pass"
    assert document["browser"] == {
        "name": "MicrosoftEdge",
        "version": "150.0",
        "headless": True,
    }
    assert document["request_urls"] == ["http://127.0.0.1:8765/"]
    assert document["console_errors"] == []
    assert document["external_requests"] == []


def test_workspace_accept_cli_arguments_are_explicit() -> None:
    args = build_parser().parse_args(
        [
            "workspace",
            "accept",
            "acceptance-workspace",
            "--artifacts",
            "acceptance-artifacts",
            "--headed",
            "--browser-binary",
            "msedge.exe",
            "--driver-path",
            "msedgedriver.exe",
        ]
    )

    assert args.command == "workspace"
    assert args.workspace_command == "accept"
    assert args.directory == "acceptance-workspace"
    assert args.artifacts == "acceptance-artifacts"
    assert args.headed is True
    assert args.browser_binary == "msedge.exe"
    assert args.driver_path == "msedgedriver.exe"


def test_acceptance_dependency_is_optional_and_included_for_development() -> None:
    document = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = document["project"]
    optional = project["optional-dependencies"]

    assert project["dependencies"] == [
        "jsonschema>=4.23,<5",
        "PyYAML>=6.0.2,<7",
        "rfc3339-validator>=0.1.4,<1",
    ]
    assert optional["acceptance"] == ["selenium>=4.46,<5"]
    assert "selenium>=4.46,<5" in optional["dev"]
