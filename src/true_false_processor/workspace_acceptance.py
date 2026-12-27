from __future__ import annotations

import json
import shutil
import threading
from dataclasses import dataclass
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import urlsplit

from .io_utils import atomic_write_text
from .truth_acceptance import (
    TRUTH_ACCEPTANCE_CHECKS,
    initialize_disposable_truth_repository,
    run_truth_browser_acceptance,
    verify_truth_restart,
)
from .truth_bindings import TruthBindingStore
from .truth_store import TruthLedgerStore
from .workspace_backup import inspect_workspace_backup, restore_workspace_backup
from .workspace_follow_through import (
    NON_CAUSALITY_NOTICE,
    FollowThroughRecordType,
    deterministic_insight_reference,
)
from .workspace_follow_through_store import (
    FollowThroughStore,
    WorkspaceFollowThroughService,
)
from .workspace_lifecycle import LifecycleOperation, LifecycleOperationKind
from .workspace_lifecycle_service import WorkspaceLifecycleService
from .workspace_pack_service import WorkspacePackService
from .workspace_server import create_workspace_server
from .workspace_service import WorkspaceService
from .workspace_snapshots import save_workspace_snapshot
from .workspace_store import WorkspaceStore
from .workspace_studio import StudioOperation, StudioOperationKind
from .workspace_studio_service import WorkspaceStudioService

HUMAN_PROFILE_TITLE = "My Human Profile"
REVIEW_ACCEPTANCE_CHECKS = (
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
LIFECYCLE_ACCEPTANCE_CHECKS = (
    "lifecycle-search",
    "lifecycle-search-filters",
    "lifecycle-node-edit-preview",
    "lifecycle-node-edit-apply",
    "lifecycle-stale-preview",
    "lifecycle-archive",
    "lifecycle-restore",
    "lifecycle-active-session-block",
    "lifecycle-clone",
    "lifecycle-measure-edit",
    "lifecycle-measure-archive",
    "lifecycle-measure-restore",
    "lifecycle-question-edit",
    "lifecycle-question-archive",
    "lifecycle-question-restore",
    "template-export",
    "template-import-file",
    "template-import-preview",
    "template-import-apply",
    "backup-download",
    "backup-download-inspection",
    "no-hard-delete-control",
    "lifecycle-refresh-persistence",
    "lifecycle-restart-persistence",
)
LIFECYCLE_ASSETS = ("lifecycle.js", "lifecycle.css")
PACK_ACCEPTANCE_CHECKS = (
    "pack-catalog",
    "pack-detail",
    "pack-quality-dashboard",
    "pack-structural-disclaimer",
    "pack-minimal-setup",
    "pack-standard-equivalence",
    "pack-install-preview",
    "pack-install-apply",
    "pack-install-provenance",
    "pack-install-no-history-copy",
    "pack-stale-preview",
    "pack-divergence-status",
    "pack-local-file-inspection",
    "pack-local-file-rejection",
    "pack-builder-selection",
    "pack-builder-audit",
    "pack-builder-export",
    "pack-refresh-persistence",
    "pack-restart-persistence",
    "pack-no-remote-catalog",
)
FOLLOW_THROUGH_ACCEPTANCE_CHECKS = (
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
)
STUDIO_ACCEPTANCE_CHECKS = (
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
)

if TYPE_CHECKING:
    from selenium.webdriver.edge.webdriver import WebDriver
    from selenium.webdriver.remote.webelement import WebElement


class RenderedAcceptanceError(ValueError):
    """Raised when the rendered Microsoft Edge acceptance gate fails."""


@dataclass(frozen=True)
class RenderedAcceptanceReport:
    status: str
    browser_name: str
    browser_version: str
    headless: bool
    checks: tuple[str, ...]
    screenshots: tuple[str, ...]
    downloads: tuple[str, ...]
    request_urls: tuple[str, ...]
    console_errors: tuple[str, ...]
    external_requests: tuple[str, ...]
    artifacts_directory: str

    def to_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "browser": {
                "name": self.browser_name,
                "version": self.browser_version,
                "headless": self.headless,
            },
            "checks": list(self.checks),
            "screenshots": list(self.screenshots),
            "downloads": list(self.downloads),
            "request_urls": list(self.request_urls),
            "console_errors": list(self.console_errors),
            "external_requests": list(self.external_requests),
            "artifacts_directory": self.artifacts_directory,
        }


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RenderedAcceptanceError(message)


def extract_network_request_urls(entries: list[dict[str, Any]]) -> tuple[str, ...]:
    """Return deterministic HTTP(S) request URLs from Chromium performance logs."""

    urls: set[str] = set()
    for entry in entries:
        raw_message = entry.get("message")
        if not isinstance(raw_message, str):
            continue
        try:
            envelope = json.loads(raw_message)
        except json.JSONDecodeError:
            continue
        message = envelope.get("message")
        if not isinstance(message, dict) or message.get("method") != "Network.requestWillBeSent":
            continue
        params = message.get("params")
        if not isinstance(params, dict):
            continue
        request = params.get("request")
        if not isinstance(request, dict):
            continue
        url = request.get("url")
        if isinstance(url, str) and urlsplit(url).scheme in {"http", "https"}:
            urls.add(url)
    return tuple(sorted(urls))


def extract_severe_console_errors(entries: list[dict[str, Any]]) -> tuple[str, ...]:
    """Return deterministic severe browser console messages."""

    return tuple(
        sorted(
            str(entry.get("message", ""))
            for entry in entries
            if str(entry.get("level", "")).upper() == "SEVERE"
        )
    )


def external_request_urls(
    urls: tuple[str, ...],
    *,
    allowed_hosts: set[str],
) -> tuple[str, ...]:
    """Return requests whose host is outside the accepted local server hosts."""

    allowed = {host.casefold() for host in allowed_hosts}
    return tuple(
        sorted(url for url in urls if (urlsplit(url).hostname or "").casefold() not in allowed)
    )


def _write_report(path: Path, payload: dict[str, object]) -> None:
    atomic_write_text(path, json.dumps(payload, indent=2, sort_keys=True) + "\n")


def _failure_report_payload(
    *,
    error: Exception,
    checks: list[str],
    artifacts: Path,
    request_urls: tuple[str, ...],
    console_errors: tuple[str, ...],
    external_requests: tuple[str, ...],
    diagnostic_context: dict[str, object] | None = None,
) -> dict[str, object]:
    safe_message = (
        str(error).splitlines()[0][:240]
        if isinstance(error, RenderedAcceptanceError) and str(error).strip()
        else error.__class__.__name__
    )
    payload: dict[str, object] = {
        "status": "fail",
        "error": safe_message,
        "exception_class": error.__class__.__name__,
        "checks_completed": list(checks),
        "completed_check_count": len(checks),
        "request_urls": list(request_urls),
        "console_errors": list(console_errors),
        "external_requests": list(external_requests),
        "artifacts_directory": str(artifacts),
    }
    if diagnostic_context:
        payload["diagnostics"] = diagnostic_context
    return payload


def _wait_for_download(directory: Path, suffix: str, *, timeout: float = 15.0) -> Path:
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        candidates = sorted(
            path
            for path in directory.iterdir()
            if path.is_file() and path.suffix.casefold() == suffix.casefold()
        )
        if candidates and not list(directory.glob("*.crdownload")):
            return candidates[-1]
        sleep(0.1)
    raise RenderedAcceptanceError(f"browser download did not complete for {suffix}")


def _completed_studio_export_pair(
    directory: Path,
    existing_downloads: set[Path],
) -> tuple[Path, Path] | None:
    """Return the finalized template/pack pair, never partial Chromium downloads."""

    candidates = tuple(
        path
        for path in directory.iterdir()
        if path.is_file()
        and path.resolve() not in existing_downloads
        and not path.name.casefold().endswith(".crdownload")
    )
    template = next((path for path in candidates if path.name.startswith("template_")), None)
    pack = next((path for path in candidates if path.name.endswith(".pack.json")), None)
    if template is None or pack is None:
        return None
    return template, pack


def _start_server(
    store: WorkspaceStore,
    *,
    truth_store: TruthLedgerStore | None = None,
    truth_binding_store: TruthBindingStore | None = None,
) -> tuple[ThreadingHTTPServer, threading.Thread, str]:
    server = create_workspace_server(
        store,
        host="127.0.0.1",
        port=0,
        truth_store=truth_store,
        truth_binding_store=truth_binding_store,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host = cast(str, server.server_address[0])
    port = server.server_address[1]
    return server, thread, f"http://{host}:{port}/"


def _stop_server(server: ThreadingHTTPServer, thread: threading.Thread) -> None:
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def _quiesce_browser_for_restart(driver: WebDriver) -> None:
    """Detach the live app page before intentionally retiring its local server."""

    driver.get("about:blank")
    _require(
        driver.execute_script("return document.readyState") == "complete",
        "browser did not quiesce before the deliberate local-server restart",
    )


def _close_runtime(
    driver: WebDriver | None,
    server: ThreadingHTTPServer | None,
    server_thread: threading.Thread | None,
) -> None:
    try:
        if driver is not None:
            driver.quit()
    finally:
        if server is not None and server_thread is not None:
            _stop_server(server, server_thread)


def _wait_for_workspace(driver: WebDriver, *, timeout: float = 15.0) -> None:
    from selenium.webdriver.support.ui import WebDriverWait

    WebDriverWait(driver, timeout).until(
        lambda current: bool(
            str(
                current.execute_script(
                    "return document.querySelector('#workspace-title').textContent;"
                )
            ).strip()
        )
    )
    WebDriverWait(driver, timeout).until(
        lambda current: (
            "of"
            in str(
                current.execute_script("return document.querySelector('#progress').textContent;")
            )
        )
    )


def _navigate_to_restarted_workspace(
    driver: WebDriver,
    url: str,
    *,
    attempts: int = 3,
) -> None:
    """Reload a deliberate restart only for a verified local socket-buffer transient."""

    for attempt in range(attempts):
        driver.get(url)
        try:
            _wait_for_workspace(driver)
            return
        except Exception:
            browser_entries = driver.get_log("browser")  # type: ignore[no-untyped-call]
            console_errors = extract_severe_console_errors(browser_entries)
            retryable = bool(console_errors) and all(
                "127.0.0.1" in message and "ERR_NO_BUFFER_SPACE" in message
                for message in console_errors
            )
            if not retryable or attempt + 1 == attempts:
                raise


def _progress_changed(driver: WebDriver, *, previous: str) -> bool:
    from selenium.webdriver.common.by import By

    return driver.find_element(By.ID, "progress").text != previous


def _select_has_option(driver: WebDriver, *, select_id: str, option_text: str) -> bool:
    return bool(
        driver.execute_script(
            "const select = document.getElementById(arguments[0]);"
            "return Boolean(select && Array.from(select.options).some("
            "option => option.text === arguments[1]));",
            select_id,
            option_text,
        )
    )


def _select_option_values(driver: WebDriver, *, select_id: str) -> tuple[str, ...]:
    values = driver.execute_script(
        "const select = document.getElementById(arguments[0]);"
        "return select ? Array.from(select.options, option => option.value) : [];",
        select_id,
    )
    if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
        return ()
    return tuple(values)


def _select_option_value(driver: WebDriver, *, select_id: str, value: str) -> bool:
    return bool(
        driver.execute_script(
            "const select = document.getElementById(arguments[0]);"
            "if (!select || !Array.from(select.options).some("
            "option => option.value === arguments[1])) return false;"
            "select.value = arguments[1];"
            "select.dispatchEvent(new Event('change', { bubbles: true }));"
            "return select.value === arguments[1];",
            select_id,
            value,
        )
    )


def _select_has_scoped_options(
    driver: WebDriver,
    *,
    select_id: str,
    required_value: str,
    excluded_value: str,
) -> bool:
    values = _select_option_values(driver, select_id=select_id)
    return required_value in values and excluded_value not in values


def _element_value_is(driver: WebDriver, *, element_id: str, value: str) -> bool:
    return bool(
        driver.execute_script(
            "const element = document.getElementById(arguments[0]);"
            "return Boolean(element && element.value === arguments[1]);",
            element_id,
            value,
        )
    )


def _assert_no_horizontal_overflow(driver: WebDriver, label: str) -> None:
    overflow = driver.execute_script(
        "return document.documentElement.scrollWidth - window.innerWidth;"
    )
    _require(
        isinstance(overflow, (int, float)) and overflow <= 1,
        f"{label} overflows by {overflow}px",
    )


def _set_viewport_size(driver: WebDriver, *, width: int, height: int) -> None:
    driver.execute_cdp_cmd(
        "Emulation.setDeviceMetricsOverride",
        {
            "width": width,
            "height": height,
            "deviceScaleFactor": 1,
            "mobile": False,
        },
    )
    actual = driver.execute_script("return [window.innerWidth, window.innerHeight];")
    _require(
        actual == [width, height],
        f"Edge viewport is {actual}, expected {[width, height]}",
    )


def _has_visible_focus_indicator(driver: WebDriver) -> bool:
    return bool(
        driver.execute_script(
            "const element = document.activeElement;"
            "if (!element) return false;"
            "const style = window.getComputedStyle(element);"
            "const outlineVisible = style.outlineStyle !== 'none' "
            "&& Number.parseFloat(style.outlineWidth) > 0;"
            "const shadowVisible = style.boxShadow && style.boxShadow !== 'none';"
            "return outlineVisible || shadowVisible;"
        )
    )


def _open_closest_details(driver: WebDriver, element_id: str) -> None:
    driver.execute_script(
        "const element = document.getElementById(arguments[0]);"
        "const details = element && element.closest('details');"
        "if (details) details.open = true;",
        element_id,
    )


def _open_descendant_details(driver: WebDriver, element_id: str) -> None:
    driver.execute_script(
        "const element = document.getElementById(arguments[0]);"
        "if (element) {"
        "element.querySelectorAll('details').forEach(details => { details.open = true; });"
        "}",
        element_id,
    )


def _open_form(driver: WebDriver, form_id: str) -> None:
    _open_closest_details(driver, form_id)


def _submit_form(driver: WebDriver, form_id: str) -> None:
    from selenium.webdriver.common.by import By

    _open_form(driver, form_id)
    driver.find_element(By.CSS_SELECTOR, f"#{form_id} button[type='submit']").click()


def _click_by_id(driver: WebDriver, element_id: str) -> None:
    from selenium.common.exceptions import (
        ElementClickInterceptedException,
        ElementNotInteractableException,
        StaleElementReferenceException,
    )
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait

    retryable = (
        ElementClickInterceptedException,
        ElementNotInteractableException,
        StaleElementReferenceException,
    )

    def click_current(current: WebDriver) -> bool:
        try:
            element = current.find_element(By.ID, element_id)
            current.execute_script(
                "arguments[0].scrollIntoView({block: 'center', inline: 'nearest'});",
                element,
            )
            element.click()
            return True
        except retryable:
            return False

    WebDriverWait(
        driver,
        15,
        poll_frequency=0.1,
        ignored_exceptions=retryable,
    ).until(click_current)


def _tree_button(driver: WebDriver, title: str) -> WebElement:
    from selenium.webdriver.common.by import By

    for button in driver.find_elements(By.CSS_SELECTOR, ".tree-node"):
        spans = button.find_elements(By.TAG_NAME, "span")
        if spans and spans[0].text.strip() == title:
            return button
    raise RenderedAcceptanceError(f"hierarchy node not rendered: {title}")


def _click_tree_button(driver: WebDriver, title: str, *, timeout: float = 15) -> None:
    from selenium.common.exceptions import (
        ElementClickInterceptedException,
        ElementNotInteractableException,
        StaleElementReferenceException,
    )
    from selenium.webdriver.support.ui import WebDriverWait

    def click_current(current: WebDriver) -> bool:
        try:
            button = _tree_button(current, title)
            current.execute_script(
                "arguments[0].scrollIntoView({block: 'center', inline: 'nearest'});",
                button,
            )
            button.click()
            return True
        except (
            ElementClickInterceptedException,
            ElementNotInteractableException,
            StaleElementReferenceException,
        ):
            return False

    WebDriverWait(
        driver,
        timeout,
        poll_frequency=0.1,
        ignored_exceptions=(StaleElementReferenceException,),
    ).until(click_current)


def _click_exact_button_text(
    driver: WebDriver,
    *,
    selector: str,
    text: str,
    timeout: float = 15,
) -> None:
    """Click a freshly resolved async-rendered button with exact visible text."""

    from selenium.common.exceptions import StaleElementReferenceException
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait

    def click_current(current: WebDriver) -> bool:
        try:
            for button in current.find_elements(By.CSS_SELECTOR, selector):
                if button.text == text and button.is_displayed() and button.is_enabled():
                    button.click()
                    return True
        except StaleElementReferenceException:
            return False
        return False

    WebDriverWait(
        driver,
        timeout,
        poll_frequency=0.1,
        ignored_exceptions=(StaleElementReferenceException,),
    ).until(click_current)


def _rendered_project_matrix_snapshot(driver: WebDriver) -> dict[str, Any] | None:
    """Read one complete rendered matrix state without mixing asynchronous DOM generations."""

    return cast(
        dict[str, Any] | None,
        driver.execute_script(
            """
            const container = document.querySelector("#follow-through-project-matrix");
            const table = container ? container.querySelector("table") : null;
            if (!container || !table) return null;
            const text = (element) => element ? (element.textContent || "").trim() : "";
            return {
              workspaceRevision: container.dataset.workspaceRevision || "",
              responsesRevision: container.dataset.responsesRevision || "",
              caption: text(table.querySelector("caption")),
              headers: [...table.querySelectorAll("thead th")].map(text),
              hasFooter: Boolean(table.querySelector("tfoot")),
              rows: [...table.querySelectorAll("tbody tr")].map((row) => {
                const cells = [...row.querySelectorAll("td")];
                return {
                  attributeId: row.dataset.attributeId || "",
                  nodeId: row.dataset.nodeId || "",
                  comparable: row.dataset.comparable || "",
                  definitionSha256: row.dataset.definitionSha256 || "",
                  rawScore: row.dataset.score || "",
                  rawCompleteness: row.dataset.completeness || "",
                  rawFreshness: row.dataset.freshness || "",
                  incompatibilityReason: row.dataset.incompatibilityReason || "",
                  measure: text(cells[0]),
                  project: text(cells[1]),
                  score: text(cells[2]),
                  completeness: text(cells[3]),
                  freshness: text(cells[4]),
                  comparableText: text(cells[8]),
                };
              }),
            };
            """
        ),
    )


def _project_matrix_snapshot_ready(
    driver: WebDriver,
    *,
    workspace_revision: int,
    responses_revision: int,
    attribute_id: str,
    node_ids: tuple[str, ...],
    comparable: bool,
    incompatibility_reason: str | None = None,
) -> dict[str, Any] | bool:
    snapshot = _rendered_project_matrix_snapshot(driver)
    if snapshot is None:
        return False
    rendered_workspace_revision = snapshot.get("workspaceRevision")
    rendered_responses_revision = snapshot.get("responsesRevision")
    if rendered_workspace_revision != str(workspace_revision) or rendered_responses_revision != str(
        responses_revision
    ):
        return False
    raw_rows = snapshot.get("rows")
    if not isinstance(raw_rows, list):
        return False
    rows = [
        cast(dict[str, Any], row)
        for row in raw_rows
        if isinstance(row, dict) and row.get("attributeId") == attribute_id
    ]
    expected_node_ids = set(node_ids)
    if len(rows) != len(expected_node_ids) or len(raw_rows) != len(expected_node_ids):
        return False
    if {str(row.get("nodeId", "")) for row in rows} != expected_node_ids:
        return False
    expected_comparable = "true" if comparable else "false"
    if any(row.get("comparable") != expected_comparable for row in rows):
        return False
    expected_reason = incompatibility_reason or ""
    if any(row.get("incompatibilityReason") != expected_reason for row in rows):
        return False
    ready = dict(snapshot)
    ready["selectedRows"] = rows
    return ready


def _run_project_matrix_semantic_acceptance(
    driver: WebDriver,
    *,
    primary_url: str,
    selected_record_title: str,
    checks: list[str],
) -> None:
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait

    wait = WebDriverWait(driver, 15)
    matrix_server: ThreadingHTTPServer | None = None
    matrix_thread: threading.Thread | None = None
    with TemporaryDirectory(prefix="tfp-matrix-acceptance-") as fixture_directory:
        fixture_store = WorkspaceStore(Path(fixture_directory) / "workspace")
        fixture_store.initialize(title="Rendered Matrix Semantic Acceptance Workspace")
        lifecycle_service = WorkspaceLifecycleService(fixture_store)
        workspace, _responses = fixture_store.load()
        clone = lifecycle_service.clone(
            node_id="first_project",
            parent_id="projects",
            title="Semantic Twin Project",
            expected_revision=workspace.revision,
        )
        source_question_ids = (
            "first_project_q_clarity_next",
            "first_project_q_clarity_success",
        )
        _require(
            clone.root_node_id != "first_project",
            "semantic matrix clone did not retain a distinct project source ID",
        )
        _require(
            all(
                source_id in clone.preview.question_id_map
                and clone.preview.question_id_map[source_id] != source_id
                for source_id in source_question_ids
            ),
            "semantic matrix clone did not remap Project Clarity question IDs",
        )
        clone_question_ids = tuple(
            clone.preview.question_id_map[source_id] for source_id in source_question_ids
        )
        _require(
            set(source_question_ids).isdisjoint(clone_question_ids)
            and len(set(clone_question_ids)) == len(source_question_ids),
            "semantic matrix fixture did not preserve distinct question identities",
        )

        response_service = WorkspaceService(fixture_store)
        for question_id, value, reviewed_at in (
            (source_question_ids[0], "true", "2099-01-01T00:00:00Z"),
            (source_question_ids[1], "true", "2099-01-02T00:00:00Z"),
            (clone_question_ids[0], "false", "2000-01-01T00:00:00Z"),
        ):
            _workspace, responses = fixture_store.load()
            response_service.set_response(
                question_id=question_id,
                value=value,
                expected_revision=responses.revision,
                reviewed_at=reviewed_at,
            )

        positive_workspace, positive_responses = fixture_store.load()
        expected_node_ids = ("first_project", clone.root_node_id)
        matrix_server, matrix_thread, matrix_url = _start_server(fixture_store)
        try:
            driver.get(matrix_url)
            _wait_for_workspace(driver)
            _click_by_id(driver, "app-mode-follow-through")
            wait.until(
                lambda current: _select_option_value(
                    current,
                    select_id="follow-through-measure-filter",
                    value="project_clarity",
                )
            )
            driver.find_element(By.ID, "follow-through-refresh-matrix").click()
            positive_snapshot = cast(
                dict[str, Any],
                wait.until(
                    partial(
                        _project_matrix_snapshot_ready,
                        workspace_revision=positive_workspace.revision,
                        responses_revision=positive_responses.revision,
                        attribute_id="project_clarity",
                        node_ids=expected_node_ids,
                        comparable=True,
                    )
                ),
            )
            positive_rows = cast(list[dict[str, Any]], positive_snapshot["selectedRows"])
            rows_by_node = {str(row["nodeId"]): row for row in positive_rows}
            _require(
                {str(row["project"]) for row in positive_rows}
                == {"First Meaningful Project", "Semantic Twin Project"}
                and all(row["measure"] == "Project Clarity" for row in positive_rows),
                "rendered semantic matrix omitted one real project title or measure title",
            )
            _require(
                len({str(row["definitionSha256"]) for row in positive_rows}) == 1
                and all(row["definitionSha256"] for row in positive_rows),
                "rendered semantic matrix did not mark remapped definitions equivalent",
            )
            expected_raw_metrics = {
                "first_project": ("100", "50", "100"),
                clone.root_node_id: ("0", "25", "0"),
            }
            expected_visible_metrics = {
                "first_project": ("100.0", "50.0%", "100.0%"),
                clone.root_node_id: ("0.0", "25.0%", "0.0%"),
            }
            for node_id in expected_node_ids:
                row = rows_by_node[node_id]
                _require(
                    (
                        row["rawScore"],
                        row["rawCompleteness"],
                        row["rawFreshness"],
                    )
                    == expected_raw_metrics[node_id]
                    and (row["score"], row["completeness"], row["freshness"])
                    == expected_visible_metrics[node_id]
                    and row["comparableText"] == "Yes",
                    f"rendered Project Clarity metrics are not source-specific for {node_id}",
                )
            _require(
                len(
                    {
                        (
                            row["rawScore"],
                            row["rawCompleteness"],
                            row["rawFreshness"],
                        )
                        for row in positive_rows
                    }
                )
                == 2,
                "rendered matrix collapsed separate project score, completeness, or freshness",
            )
            _require(
                positive_snapshot["caption"]
                == (
                    "Project measures remain source-preserving scoped values. "
                    "The matrix does not average projects or create a personal score."
                )
                and positive_snapshot["headers"]
                == [
                    "Measure",
                    "Project",
                    "Score",
                    "Complete",
                    "Freshness",
                    "Due",
                    "Unanswered",
                    "Evidence",
                    "Comparable",
                ]
                and positive_snapshot["hasFooter"] is False,
                "rendered matrix omitted its separate-source boundary or added a combined score",
            )

            changed_question_id = clone_question_ids[0]
            changed_workspace, _responses = fixture_store.load()
            changed_question = next(
                question
                for question in changed_workspace.questions
                if question.id == changed_question_id
            )
            definition_change = LifecycleOperation(
                kind=LifecycleOperationKind.UPDATE_QUESTION,
                target_id=changed_question_id,
                changes={"text": f"{changed_question.text} Material semantic difference."},
                options={},
            )
            definition_preview = lifecycle_service.preview(definition_change)
            lifecycle_service.apply(
                definition_change,
                expected_revision=changed_workspace.revision,
                preview_fingerprint=definition_preview.fingerprint,
            )
            incompatible_workspace, incompatible_responses = fixture_store.load()
            driver.find_element(By.ID, "follow-through-refresh-matrix").click()
            incompatibility_reason = "The measure definition differs across projects."
            incompatible_snapshot = cast(
                dict[str, Any],
                wait.until(
                    partial(
                        _project_matrix_snapshot_ready,
                        workspace_revision=incompatible_workspace.revision,
                        responses_revision=incompatible_responses.revision,
                        attribute_id="project_clarity",
                        node_ids=expected_node_ids,
                        comparable=False,
                        incompatibility_reason=incompatibility_reason,
                    )
                ),
            )
            incompatible_rows = cast(list[dict[str, Any]], incompatible_snapshot["selectedRows"])
            definition_hashes = {str(row["definitionSha256"]) for row in incompatible_rows}
            warning_is_explicit = all(
                row["comparableText"] == incompatibility_reason for row in incompatible_rows
            )
            incompatible_metrics = {
                str(row["nodeId"]): (
                    row["rawScore"],
                    row["rawCompleteness"],
                    row["rawFreshness"],
                )
                for row in incompatible_rows
            }
            _require(
                len(definition_hashes) == 2
                and warning_is_explicit
                and incompatible_metrics == expected_raw_metrics,
                "rendered matrix did not replace comparable values with the definition warning",
            )
            checks.append("follow-project-matrix-semantic-equivalence")
        finally:
            if matrix_server is not None and matrix_thread is not None:
                try:
                    _quiesce_browser_for_restart(driver)
                finally:
                    _stop_server(matrix_server, matrix_thread)
                    driver.get(primary_url)
                    _wait_for_workspace(driver)
                    _click_by_id(driver, "app-mode-follow-through")
                    selected_record = cast(
                        "WebElement",
                        wait.until(
                            lambda current: next(
                                (
                                    element
                                    for element in current.find_elements(
                                        By.CSS_SELECTOR,
                                        "#follow-through-list [data-record-id]",
                                    )
                                    if selected_record_title in element.text
                                ),
                                False,
                            )
                        ),
                    )
                    selected_record.click()
                    wait.until(
                        lambda current: (
                            current.find_element(By.ID, "follow-through-selected-title").text
                            == selected_record_title
                        )
                    )


def _run_lifecycle_acceptance(
    driver: WebDriver,
    store: WorkspaceStore,
    downloads: Path,
    checks: list[str],
) -> str:
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import Select, WebDriverWait

    lifecycle_service = WorkspaceLifecycleService(store)
    source = driver.page_source
    for asset in LIFECYCLE_ASSETS:
        _require(asset in source, f"packaged lifecycle asset is not linked: {asset}")

    def operation(
        kind: LifecycleOperationKind,
        target_id: str,
        changes: dict[str, Any] | None = None,
    ) -> LifecycleOperation:
        return LifecycleOperation(
            kind=kind,
            target_id=target_id,
            changes=dict(changes or {}),
            options={},
        )

    def apply(
        kind: LifecycleOperationKind, target_id: str, changes: dict[str, Any] | None = None
    ) -> None:
        workspace, _responses = store.load()
        resolved = operation(kind, target_id, changes)
        preview = lifecycle_service.preview(resolved)
        lifecycle_service.apply(
            resolved,
            expected_revision=workspace.revision,
            preview_fingerprint=preview.fingerprint,
        )

    entity_type = driver.find_element(By.ID, "search-entity-type")
    driver.execute_script("arguments[0].value = 'node';", entity_type)
    search = driver.find_element(By.ID, "workspace-search")
    search.clear()
    search.send_keys("First Meaningful Project")
    WebDriverWait(driver, 15).until(
        lambda current: (
            "node: First Meaningful Project" in current.find_element(By.ID, "search-results").text
        )
    )
    checks.extend(("lifecycle-search", "lifecycle-search-filters"))
    _click_exact_button_text(
        driver,
        selector="#search-results button",
        text="node: First Meaningful Project",
    )

    renamed_title = "Lifecycle Acceptance Project"
    title = driver.find_element(By.ID, "selected-node-title")
    title.clear()
    title.send_keys(renamed_title)
    driver.find_element(By.ID, "preview-node-edit").click()
    WebDriverWait(driver, 15).until(
        lambda current: current.find_element(By.ID, "apply-lifecycle-preview").is_enabled()
    )
    _require(
        "Affected nodes" in driver.find_element(By.ID, "lifecycle-preview").text,
        "node lifecycle preview omitted affected definitions",
    )
    checks.append("lifecycle-node-edit-preview")
    driver.find_element(By.ID, "apply-lifecycle-preview").click()
    WebDriverWait(driver, 15).until(
        lambda current: (
            "applied and persisted"
            in current.find_element(By.ID, "lifecycle-feedback").text.casefold()
        )
    )
    workspace, responses = store.load()
    _require(
        next(node for node in workspace.nodes if node.id == "first_project").title == renamed_title,
        "previewed node edit did not persist",
    )
    checks.append("lifecycle-node-edit-apply")

    stale_operation = operation(
        LifecycleOperationKind.UPDATE_NODE,
        "first_project",
        {"description": "This stale preview must never apply."},
    )
    stale_preview = lifecycle_service.preview(stale_operation)
    WorkspaceService(store).set_response(
        question_id="personal_explore",
        value="true",
        expected_revision=responses.revision,
        reviewed_at="2026-08-09T01:00:00Z",
    )
    try:
        lifecycle_service.apply(
            stale_operation,
            expected_revision=workspace.revision,
            preview_fingerprint=stale_preview.fingerprint,
        )
    except ValueError as exc:
        _require("stale" in str(exc).casefold(), "stale lifecycle preview lacked a useful error")
    else:
        raise RenderedAcceptanceError("stale lifecycle preview unexpectedly applied")
    checks.append("lifecycle-stale-preview")

    apply(LifecycleOperationKind.ARCHIVE_NODE, "first_project_clarity")
    _require(
        next(node for node in store.load()[0].nodes if node.id == "first_project_clarity").archived,
        "node archive did not persist",
    )
    checks.append("lifecycle-archive")
    apply(LifecycleOperationKind.RESTORE_NODE, "first_project_clarity")
    checks.append("lifecycle-restore")

    workspace, responses = store.load()
    session = WorkspaceService(store).start_review(
        node_id="first_project_clarity",
        mode="all",
        expected_revision=responses.revision,
        as_of="2026-08-09T01:05:00Z",
    )
    blocked = operation(LifecycleOperationKind.ARCHIVE_NODE, "first_project_clarity")
    blocked_preview = lifecycle_service.preview(blocked)
    try:
        lifecycle_service.apply(
            blocked,
            expected_revision=workspace.revision,
            preview_fingerprint=blocked_preview.fingerprint,
        )
    except ValueError as exc:
        _require(
            "active review session" in str(exc).casefold(),
            "active review session archive block lacked a useful error",
        )
    else:
        raise RenderedAcceptanceError("active review session did not block node archive")
    _workspace, active_responses = store.load()
    WorkspaceService(store).abandon_review(
        session_id=session.id,
        expected_revision=active_responses.revision,
        completed_at="2026-08-09T01:06:00Z",
    )
    checks.append("lifecycle-active-session-block")

    workspace, _responses = store.load()
    clone = lifecycle_service.clone(
        node_id="first_project_clarity",
        parent_id="first_project",
        title="Cloned Clarity",
        expected_revision=workspace.revision,
    )
    _require(clone.root_node_id != "first_project_clarity", "clone did not allocate new IDs")
    checks.append("lifecycle-clone")

    apply(
        LifecycleOperationKind.UPDATE_MEASURE,
        "project_clarity",
        {"description": "Rendered lifecycle acceptance measure."},
    )
    checks.append("lifecycle-measure-edit")
    workspace, _responses = store.load()
    measure_questions = [
        question.id
        for question in workspace.questions
        if question.active
        and any(item.attribute_id == "project_clarity" for item in question.contributions)
    ]
    for question_id in measure_questions:
        apply(LifecycleOperationKind.ARCHIVE_QUESTION, question_id)
    apply(LifecycleOperationKind.ARCHIVE_MEASURE, "project_clarity")
    _require(
        next(item for item in store.load()[0].attributes if item.id == "project_clarity").archived,
        "measure archive did not persist",
    )
    checks.append("lifecycle-measure-archive")
    apply(LifecycleOperationKind.RESTORE_MEASURE, "project_clarity")
    checks.append("lifecycle-measure-restore")
    for question_id in measure_questions:
        apply(LifecycleOperationKind.RESTORE_QUESTION, question_id)

    apply(
        LifecycleOperationKind.UPDATE_QUESTION,
        "personal_explore",
        {"description": "Rendered lifecycle acceptance question."},
    )
    checks.append("lifecycle-question-edit")
    apply(LifecycleOperationKind.ARCHIVE_QUESTION, "personal_explore")
    checks.append("lifecycle-question-archive")
    apply(LifecycleOperationKind.RESTORE_QUESTION, "personal_explore")
    checks.append("lifecycle-question-restore")

    driver.refresh()
    _wait_for_workspace(driver)
    entity_type = driver.find_element(By.ID, "search-entity-type")
    driver.execute_script("arguments[0].value = 'node';", entity_type)
    search = driver.find_element(By.ID, "workspace-search")
    search.clear()
    search.send_keys(renamed_title)
    WebDriverWait(driver, 15).until(
        lambda current: renamed_title in current.find_element(By.ID, "search-results").text
    )
    _click_exact_button_text(
        driver,
        selector="#search-results button",
        text=f"node: {renamed_title}",
    )
    checks.append("lifecycle-refresh-persistence")

    before_json = set(downloads.glob("*.json"))
    _click_by_id(driver, "template-export")
    WebDriverWait(driver, 15).until(
        lambda _current: bool(set(downloads.glob("*.json")) - before_json)
    )
    template_path = sorted(set(downloads.glob("*.json")) - before_json)[-1]
    template_document = json.loads(template_path.read_text(encoding="utf-8"))
    _require("values" not in template_document, "browser template copied response values")
    template_serialized = json.dumps(template_document, sort_keys=True).casefold()
    _require(
        "follow-through" not in template_serialized and "follow_through" not in template_serialized,
        "browser template copied follow-through records or events",
    )
    checks.append("template-export")
    checks.append("follow-template-exclusion")

    driver.find_element(By.ID, "template-import-file").send_keys(str(template_path))
    WebDriverWait(driver, 15).until(
        lambda current: current.find_element(By.ID, "template-import-preview").is_enabled()
    )
    checks.append("template-import-file")
    Select(driver.find_element(By.ID, "template-import-parent")).select_by_value("projects")
    driver.find_element(By.ID, "template-import-preview").click()
    WebDriverWait(driver, 15).until(
        lambda current: current.find_element(By.ID, "template-import-apply").is_enabled()
    )
    _require(
        "ID mapping" in driver.find_element(By.ID, "template-preview-output").text,
        "template preview omitted ID mappings",
    )
    checks.append("template-import-preview")
    driver.find_element(By.ID, "template-import-apply").click()
    WebDriverWait(driver, 15).until(
        lambda current: (
            "imported with mapped ids"
            in current.find_element(By.ID, "lifecycle-feedback").text.casefold()
        )
    )
    checks.append("template-import-apply")

    before_zip = set(downloads.glob("*.zip"))
    backup_button = driver.find_element(By.ID, "backup-download")
    driver.execute_script(
        "arguments[0].scrollIntoView({block: 'center', inline: 'nearest'});",
        backup_button,
    )
    backup_button.click()
    WebDriverWait(driver, 15).until(
        lambda _current: bool(set(downloads.glob("*.zip")) - before_zip)
    )
    backup_path = sorted(set(downloads.glob("*.zip")) - before_zip)[-1]
    inspection = inspect_workspace_backup(backup_path)
    _require(inspection.manifest["workspace_id"] == store.load()[0].id, "backup identity mismatch")
    _require(
        inspection.follow_through_revision == FollowThroughStore(store).load().revision,
        "browser backup did not preserve the follow-through revision",
    )
    restore_directory = downloads.parent / "follow-through-backup-restore"
    if restore_directory.exists():
        shutil.rmtree(restore_directory)
    restored_store = restore_workspace_backup(backup_path, restore_directory)
    source_follow_through = FollowThroughStore(store).load()
    restored_follow_through = FollowThroughStore(restored_store).load()
    _require(
        restored_follow_through.to_dict() == source_follow_through.to_dict(),
        "browser backup follow-through round trip changed records or events",
    )
    checks.extend(("backup-download", "backup-download-inspection"))
    checks.append("follow-backup-roundtrip")

    normalized_source = driver.page_source.casefold()
    _require("hard delete" not in normalized_source, "ordinary lifecycle UI exposes hard deletion")
    _require(
        not driver.find_elements(By.ID, "restore-backup"), "browser restore control is present"
    )
    checks.append("no-hard-delete-control")
    return renamed_title


def _run_pack_acceptance(
    driver: WebDriver,
    store: WorkspaceStore,
    downloads: Path,
    checks: list[str],
    *,
    artifacts: Path,
) -> None:
    """Exercise the local pack flow through the rendered application."""

    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait

    from .workspace_defaults import default_workspace
    from .workspace_pack_service import WorkspacePackService
    from .workspace_packs import builtin_pack, parse_assessment_pack

    profile_root = artifacts / "pack-profile-workspaces"
    run_index = 1
    while (profile_root / f"run-{run_index}").exists():
        run_index += 1
    profile_directory = profile_root / f"run-{run_index}"
    minimal_store = WorkspaceStore(profile_directory / "minimal")
    standard_store = WorkspaceStore(profile_directory / "standard")
    minimal_store.initialize(profile="minimal")
    standard_store.initialize(profile="standard")
    minimal_workspace, minimal_responses = minimal_store.load()
    standard_workspace, standard_responses = standard_store.load()
    established = default_workspace()

    _require(
        [node.id for node in minimal_workspace.nodes] == ["human", "projects"],
        "minimal setup did not create only the human and projects roots",
    )
    _require(
        not minimal_workspace.attributes
        and not minimal_workspace.questions
        and not minimal_responses.values
        and not minimal_responses.events,
        "minimal setup unexpectedly copied definitions or response history",
    )
    checks.append("pack-minimal-setup")
    _require(
        [node.to_dict() for node in standard_workspace.nodes]
        == [node.to_dict() for node in established.nodes]
        and [item.to_dict() for item in standard_workspace.attributes]
        == [item.to_dict() for item in established.attributes]
        and [item.to_dict() for item in standard_workspace.questions]
        == [item.to_dict() for item in established.questions]
        and not standard_responses.values,
        "standard setup no longer matches the established default definitions",
    )
    _require(
        bool(standard_workspace.installed_packs)
        and standard_workspace.installed_packs[0].pack_id == "core_meaning_workspace",
        "standard setup did not retain core-pack provenance",
    )
    checks.append("pack-standard-equivalence")

    WebDriverWait(driver, 15).until(
        lambda current: (
            len(current.find_elements(By.CSS_SELECTOR, "#pack-catalog button[data-pack-id]")) >= 4
        )
    )
    catalog = driver.find_element(By.ID, "pack-catalog")
    _require(
        "Core Meaning Workspace" in catalog.text and "Project Health" in catalog.text,
        "local pack catalog did not render packaged packs",
    )
    checks.append("pack-catalog")
    _require(
        "psychometric validity" in driver.find_element(By.ID, "pack-library").text.casefold(),
        "pack UI omitted the structural-only limitation",
    )
    checks.append("pack-structural-disclaimer")
    _require(
        driver.execute_async_script(
            "const done = arguments[0];"
            "fetch('/api/packs').then(response => response.json()).then("
            "payload => done(payload.remote_catalog)).catch(error => done(String(error)));"
        )
        is False,
        "pack catalog reported a remote source",
    )
    checks.append("pack-no-remote-catalog")

    driver.find_element(
        By.CSS_SELECTOR,
        "#pack-catalog button[data-pack-id='project_health']",
    ).click()
    WebDriverWait(driver, 15).until(
        lambda current: current.find_element(By.ID, "pack-selected-title").text == "Project Health"
    )
    _require(
        bool(driver.find_element(By.ID, "pack-selected-purpose").text.strip())
        and "questions" in driver.find_element(By.ID, "pack-selected-counts").text,
        "selected pack omitted its definition-only detail",
    )
    checks.append("pack-detail")
    WebDriverWait(driver, 15).until(
        lambda current: (
            bool(current.find_element(By.ID, "pack-quality-summary").text.strip())
            and bool(current.find_element(By.ID, "pack-quality-findings").text.strip())
        )
    )
    _require(
        "Structural only" in driver.find_element(By.ID, "pack-quality-summary").text,
        "pack quality dashboard did not identify its structural boundary",
    )
    checks.append("pack-quality-dashboard")

    project_title = driver.find_element(By.ID, "pack-project-title")
    project_title.clear()
    project_title.send_keys("Rendered Pack Project")
    driver.find_element(By.ID, "pack-preview-install").click()
    WebDriverWait(driver, 15).until(
        lambda current: (
            current.find_element(By.ID, "pack-apply-install").is_enabled()
            and bool(
                current.find_element(By.ID, "pack-install-preview").get_attribute(
                    "data-preview-fingerprint"
                )
            )
        )
    )
    preview_fingerprint = driver.find_element(By.ID, "pack-install-preview").get_attribute(
        "data-preview-fingerprint"
    )
    _require(
        "nodes" in driver.find_element(By.ID, "pack-install-preview").text,
        "pack install preview omitted definition changes",
    )
    checks.append("pack-install-preview")

    workspace, responses = store.load()
    pack_service = WorkspacePackService(store)
    stale_preview = pack_service.preview_install(
        builtin_pack("project_health"),
        bindings={"project_health": {"root_title": "Rendered Pack Project"}},
        source_kind="builtin",
    )
    unanswered = next(
        question for question in workspace.questions if question.id not in responses.values
    )
    WorkspaceService(store).set_response(
        question_id=unanswered.id,
        value="true",
        expected_revision=responses.revision,
        reviewed_at="2026-08-10T03:00:00Z",
    )
    try:
        pack_service.install(
            builtin_pack("project_health"),
            expected_workspace_revision=workspace.revision,
            expected_responses_revision=responses.revision,
            preview_fingerprint=stale_preview.fingerprint,
            bindings={"project_health": {"root_title": "Rendered Pack Project"}},
            source_kind="builtin",
        )
    except ValueError as exc:
        _require(
            "responses revision conflict" in str(exc).casefold(),
            "stale pack preview did not report its response revision conflict",
        )
    else:
        raise RenderedAcceptanceError("stale pack preview unexpectedly installed")
    checks.append("pack-stale-preview")

    expected_responses = store.load()[1]
    expected_values = dict(expected_responses.values)
    expected_events = tuple(event.to_dict() for event in expected_responses.events)
    expected_sessions = tuple(session.to_dict() for session in expected_responses.review_sessions)
    driver.find_element(By.ID, "pack-preview-install").click()
    WebDriverWait(driver, 15).until(
        lambda current: (
            current.find_element(By.ID, "pack-install-preview").get_attribute(
                "data-preview-fingerprint"
            )
            != preview_fingerprint
        )
    )
    driver.find_element(By.ID, "pack-apply-install").click()
    WebDriverWait(driver, 15).until(
        lambda current: (
            "installed locally" in current.find_element(By.ID, "pack-feedback").text.casefold()
        )
    )
    WebDriverWait(driver, 15).until(
        lambda current: (
            "project_health" in current.find_element(By.ID, "installed-pack-status").text
        )
    )
    installed_workspace, installed_responses = store.load()
    records = [
        record
        for record in installed_workspace.installed_packs
        if record.pack_id == "project_health"
    ]
    _require(
        len(records) == 1, "browser pack install did not persist exactly one provenance record"
    )
    _require(
        records[0].content_sha256 == builtin_pack("project_health")["content_sha256"],
        "browser pack provenance did not retain the packaged content hash",
    )
    _require(
        dict(installed_responses.values) == expected_values
        and tuple(event.to_dict() for event in installed_responses.events) == expected_events
        and tuple(session.to_dict() for session in installed_responses.review_sessions)
        == expected_sessions,
        "pack installation copied or rewrote response history",
    )
    checks.extend(("pack-install-apply", "pack-install-provenance", "pack-install-no-history-copy"))

    project_root_id = records[0].root_node_ids[0]
    lifecycle_service = WorkspaceLifecycleService(store)
    operation = LifecycleOperation(
        kind=LifecycleOperationKind.UPDATE_NODE,
        target_id=project_root_id,
        changes={"description": "Locally edited after installed-pack provenance."},
        options={},
    )
    divergence_preview = lifecycle_service.preview(operation)
    lifecycle_service.apply(
        operation,
        expected_revision=installed_workspace.revision,
        preview_fingerprint=divergence_preview.fingerprint,
    )
    before_diff = store.workspace_path.read_bytes()
    difference = pack_service.diff(builtin_pack("project_health"))
    _require(
        difference["status"] == "installed-user-diverged"
        and difference["automatic_update_authorized"] is False
        and store.workspace_path.read_bytes() == before_diff,
        "pack divergence status allowed an automatic definition update",
    )
    driver.refresh()
    _wait_for_workspace(driver)
    WebDriverWait(driver, 15).until(
        lambda current: (
            "user-diverged" in current.find_element(By.ID, "installed-pack-status").text.casefold()
        )
    )
    checks.extend(("pack-divergence-status", "pack-refresh-persistence"))

    builder_checkbox = driver.find_element(
        By.CSS_SELECTOR,
        "#pack-builder-nodes input[data-node-id='first_project']",
    )
    if not builder_checkbox.is_selected():
        driver.execute_script(
            "arguments[0].scrollIntoView({block: 'center', inline: 'nearest'});",
            builder_checkbox,
        )
        builder_checkbox.click()
    _require(
        builder_checkbox.is_selected(), "pack builder did not retain the selected definition root"
    )
    checks.append("pack-builder-selection")
    driver.find_element(By.ID, "pack-builder-audit").click()
    WebDriverWait(driver, 15).until(
        lambda current: (
            "structural warnings" in current.find_element(By.ID, "pack-feedback").text.casefold()
        )
    )
    checks.append("pack-builder-audit")
    before_exports = set(downloads.glob("*.json"))
    driver.find_element(By.ID, "pack-builder-export").click()
    WebDriverWait(driver, 15).until(
        lambda _current: bool(set(downloads.glob("*.json")) - before_exports)
    )
    exported_path = sorted(set(downloads.glob("*.json")) - before_exports)[-1]
    exported_pack = json.loads(exported_path.read_text(encoding="utf-8"))
    _require(isinstance(exported_pack, dict), "pack builder did not download a JSON object")
    parse_assessment_pack(cast(dict[str, Any], exported_pack))
    serialized_export = json.dumps(exported_pack, sort_keys=True)
    _require(
        all(
            forbidden not in serialized_export
            for forbidden in (
                '"values"',
                '"events"',
                '"review_sessions"',
                '"snapshots"',
                '"scorecard"',
            )
        ),
        "pack builder export included personal response history",
    )
    _require(
        "follow-through" not in serialized_export.casefold()
        and "follow_through" not in serialized_export.casefold(),
        "pack builder export included follow-through records or events",
    )
    checks.append("pack-builder-export")
    checks.append("follow-pack-exclusion")

    driver.find_element(By.ID, "pack-local-file").send_keys(str(exported_path))
    WebDriverWait(driver, 15).until(
        lambda current: (
            "Local pack accepted" in current.find_element(By.ID, "pack-local-inspection").text
        )
    )
    checks.append("pack-local-file-inspection")
    invalid_path = downloads / "invalid-pack.json"
    atomic_write_text(invalid_path, "not valid JSON\n")
    driver.find_element(By.ID, "pack-local-file").send_keys(str(invalid_path))
    WebDriverWait(driver, 15).until(
        lambda current: (
            "Local pack rejected" in current.find_element(By.ID, "pack-local-inspection").text
        )
    )
    checks.append("pack-local-file-rejection")


def _run_follow_through_acceptance(
    driver: WebDriver,
    store: WorkspaceStore,
    downloads: Path,
    checks: list[str],
) -> tuple[str, str]:
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import Select, WebDriverWait

    wait = WebDriverWait(driver, 15)

    observed_overlay_types: set[str] = set()
    dashboard = driver.find_element(By.ID, "follow-through-dashboard")
    _require(dashboard.is_displayed(), "follow-through dashboard did not render")
    wait.until(
        lambda current: (
            "No follow-through records yet"
            in current.find_element(By.ID, "follow-through-list").text
        )
    )
    _require(
        all(
            driver.find_element(By.ID, f"follow-through-count-{status}").text == "0"
            for status in ("planned", "active", "completed", "abandoned")
        ),
        "empty follow-through dashboard counts are not zero",
    )
    _require(
        not FollowThroughStore(store).load().records,
        "answering or scoring created a follow-through record automatically",
    )
    _require(
        "no action is created automatically" in dashboard.text.casefold(),
        "follow-through dashboard omits the no-automatic-action boundary",
    )
    _assert_no_horizontal_overflow(driver, "follow-through desktop layout")
    checks.extend(("follow-dashboard", "follow-no-automatic-action", "follow-desktop-layout"))

    _click_by_id(driver, "app-mode-insights")
    insight_buttons = driver.find_elements(
        By.CSS_SELECTOR, "#insights [data-source-kind='insight']"
    )
    _require(
        bool(insight_buttons),
        "meaning insights do not expose deliberate follow-through linking",
    )
    insight_reference = insight_buttons[0].get_attribute("data-insight-id") or ""
    _require(
        insight_reference.startswith("insight:") and insight_reference.count(":") == 3,
        "insight source lacks a deterministic reference",
    )
    long_insight = {
        "kind": "constraint",
        "attribute_ids": [attribute.id for attribute in store.load()[0].attributes[:1]],
        "evidence_ids": [f"question_{index:03d}_{'x' * 50}" for index in range(16)],
    }
    browser_long_reference = driver.execute_script(
        "return deterministicInsightReference(arguments[0]);",
        long_insight,
    )
    _require(
        browser_long_reference == deterministic_insight_reference(long_insight)
        and isinstance(browser_long_reference, str)
        and len(browser_long_reference) <= 256
        and ":sha256_" in browser_long_reference,
        "browser and Python insight references diverge for large valid evidence sets",
    )
    insight_buttons[0].click()
    _click_by_id(driver, "app-mode-follow-through")
    wait.until(
        lambda current: (
            "Insight:" in current.find_element(By.ID, "follow-through-source-links").text
        )
    )
    _require(
        driver.find_element(By.ID, "follow-through-title").get_attribute("value") == ""
        and driver.find_element(By.ID, "follow-through-description").get_attribute("value") == ""
        and driver.find_element(By.ID, "follow-through-rationale").get_attribute("value") == "",
        "insight linking authored title, description, or rationale automatically",
    )
    checks.append("follow-create-from-insight")
    driver.find_element(By.ID, "follow-through-clear-draft").click()

    _click_by_id(driver, "app-mode-answer")
    evidence_buttons = driver.find_elements(
        By.CSS_SELECTOR, "#attribute-bars [data-source-kind='evidence']"
    )
    _require(
        bool(evidence_buttons),
        "evidence rows do not expose deliberate follow-through linking",
    )
    evidence_question_id = evidence_buttons[0].get_attribute("data-question-id") or ""
    evidence_buttons[0].click()
    _click_by_id(driver, "app-mode-follow-through")
    wait.until(
        lambda current: (
            evidence_question_id
            and evidence_question_id
            in current.find_element(By.ID, "follow-through-source-links").text
        )
    )
    _require(
        driver.find_element(By.ID, "follow-through-title").get_attribute("value") == ""
        and driver.find_element(By.ID, "follow-through-rationale").get_attribute("value") == "",
        "evidence linking authored a title or rationale automatically",
    )
    checks.append("follow-create-from-evidence")
    driver.find_element(By.ID, "follow-through-clear-draft").click()

    _click_by_id(driver, "app-mode-answer")
    measure_buttons = driver.find_elements(
        By.CSS_SELECTOR, "#attribute-bars [data-source-kind='measure']"
    )
    _require(
        bool(measure_buttons),
        "measure cards do not expose deliberate follow-through linking",
    )
    attribute_id = measure_buttons[0].get_attribute("data-attribute-id") or ""
    _require(bool(attribute_id), "measure source button lacks a measure ID")
    measure_buttons[0].click()
    _click_by_id(driver, "app-mode-follow-through")
    wait.until(
        lambda current: (
            "Measure:" in current.find_element(By.ID, "follow-through-source-links").text
        )
    )
    _require(
        driver.find_element(By.ID, "follow-through-title").get_attribute("value") == ""
        and driver.find_element(By.ID, "follow-through-description").get_attribute("value") == ""
        and driver.find_element(By.ID, "follow-through-rationale").get_attribute("value") == "",
        "measure linking authored title, description, or rationale automatically",
    )
    checks.append("follow-create-from-measure")

    race_result = cast(
        dict[str, Any],
        driver.execute_async_script(
            """
            const done = arguments[arguments.length - 1];
            const originalFetch = window.fetch;
            const title = document.querySelector("#follow-through-title");
            const confirm = document.querySelector("#follow-through-confirm-create");
            const create = document.querySelector("#follow-through-create");
            const clear = document.querySelector("#follow-through-clear-draft");
            const feedback = document.querySelector("#follow-through-feedback");
            const initialTitle = title.value;
            const initialConfirmed = confirm.checked;
            let release;
            let intercepted = false;
            window.fetch = (input, options = {}) => {
              const path = String(input);
              if (!intercepted && path === "/api/follow-through/create") {
                intercepted = true;
                return new Promise((resolve, reject) => { release = { resolve, reject }; });
              }
              return originalFetch(input, options);
            };
            title.value = "Deferred stale mutation";
            confirm.checked = true;
            create.click();
            window.setTimeout(() => {
              clear.click();
              const feedbackAfterClear = feedback.textContent || "";
              release.reject(new Error("INTENTIONAL_STALE_MUTATION_REJECTION"));
              window.setTimeout(() => {
                const result = {
                  intercepted,
                  title: title.value,
                  selected: document.querySelector("#follow-through-selected-title").textContent,
                  feedback: feedback.textContent || "",
                  feedbackAfterClear,
                };
                title.value = initialTitle;
                confirm.checked = initialConfirmed;
                window.fetch = originalFetch;
                done(result);
              }, 150);
            }, 50);
            """
        ),
    )
    _require(
        race_result.get("intercepted") is True
        and race_result.get("title") == ""
        and race_result.get("selected") == "Select a record"
        and race_result.get("feedback") == race_result.get("feedbackAfterClear")
        and "INTENTIONAL_STALE_MUTATION_REJECTION" not in str(race_result.get("feedback")),
        "a stale mutation rejection overrode newer clear-draft intent",
    )

    _click_by_id(driver, "app-mode-answer")
    measure_buttons = driver.find_elements(
        By.CSS_SELECTOR, "#attribute-bars [data-source-kind='measure']"
    )
    measure_buttons[0].click()
    _click_by_id(driver, "app-mode-follow-through")
    wait.until(
        lambda current: (
            "Measure:" in current.find_element(By.ID, "follow-through-source-links").text
        )
    )

    record_title = "Rendered evidence follow-through"
    driver.find_element(By.ID, "follow-through-title").send_keys(record_title)
    driver.find_element(By.ID, "follow-through-description").send_keys(
        "A human-authored acceptance record linked only after a deliberate click."
    )
    driver.find_element(By.ID, "follow-through-rationale").send_keys(
        "Exercise local follow-through without claiming effectiveness."
    )
    driver.find_element(By.ID, "follow-through-tags").send_keys("acceptance, local")
    driver.find_element(By.ID, "follow-through-confirm-create").click()
    driver.find_element(By.ID, "follow-through-create").click()
    wait.until(
        lambda current: (
            current.find_element(By.ID, "follow-through-selected-title").text == record_title
        )
    )
    active_record_button = driver.find_element(
        By.CSS_SELECTOR, "#follow-through-list [aria-current='true']"
    )
    record_id = active_record_button.get_attribute("data-record-id") or ""
    _require(bool(record_id), "created follow-through record lacks a stable ID")
    created_document = FollowThroughStore(store).load()
    created_record = next(item for item in created_document.records if item.id == record_id)
    _require(
        created_record.linked_attribute_ids == (attribute_id,)
        and created_record.title == record_title
        and created_record.status.value == "planned",
        "deliberate browser creation did not persist its human-authored record and measure link",
    )
    checks.append("follow-record-create")

    updated_title = f"{record_title} updated"
    title_input = driver.find_element(By.ID, "follow-through-title")
    title_input.clear()
    title_input.send_keys(updated_title)
    driver.find_element(By.ID, "follow-through-update").click()
    wait.until(
        lambda current: (
            current.find_element(By.ID, "follow-through-selected-title").text == updated_title
        )
    )
    _require(
        next(
            item for item in FollowThroughStore(store).load().records if item.id == record_id
        ).title
        == updated_title,
        "browser follow-through update did not persist",
    )
    checks.append("follow-record-update")

    driver.find_element(By.ID, "follow-through-activate").click()
    wait.until(
        lambda current: (
            "Active" in current.find_element(By.ID, "follow-through-selected-status").text
        )
    )
    checks.append("follow-record-activate")

    observation_text = "A human noticed a dependency while carrying out the record."
    driver.find_element(By.ID, "follow-through-observation").send_keys(observation_text)
    driver.find_element(By.ID, "follow-through-observe").click()
    wait.until(
        lambda current: (
            observation_text in current.find_element(By.ID, "follow-through-event-timeline").text
        )
    )
    timeline_text = driver.find_element(By.ID, "follow-through-event-timeline").text
    _require(
        "Created" in timeline_text
        and "Updated" in timeline_text
        and "Activated" in timeline_text
        and "Observation Added" in timeline_text,
        "append-only follow-through timeline omits lifecycle events",
    )
    checks.extend(("follow-observation-add", "follow-event-timeline"))

    startup_race_source = f"""
    (() => {{
      const originalFetch = window.fetch;
      let releaseStartup = null;
      let held = false;
      window.fetch = (input, options = {{}}) => {{
        const path = String(input);
        if (!held && path === "/api/follow-through") {{
          held = true;
          return originalFetch(input, options).then(
            (response) => new Promise((resolve) => {{
              releaseStartup = () => resolve(response);
            }}),
          );
        }}
        return originalFetch(input, options);
      }};
      const trigger = () => {{
        if (!releaseStartup) {{
          window.setTimeout(trigger, 10);
          return;
        }}
        document.dispatchEvent(new CustomEvent("follow-through:prefill", {{
          detail: {{
            nodeId: {json.dumps(created_record.node_id)},
            attributeId: {json.dumps(attribute_id)},
            sourceKind: "startup race",
          }},
        }}));
        releaseStartup();
        window.setTimeout(() => {{
          window.__tfpStartupRaceResult = {{
            selected: document.querySelector("#follow-through-selected-title").textContent,
            source: document.querySelector("#follow-through-source-links").textContent,
            feedback: document.querySelector("#follow-through-feedback").textContent,
          }};
        }}, 1000);
      }};
      window.setTimeout(trigger, 0);
    }})();
    """
    startup_script = driver.execute_cdp_cmd(
        "Page.addScriptToEvaluateOnNewDocument",
        {"source": startup_race_source},
    )
    try:
        driver.refresh()
        startup_race = cast(
            dict[str, Any],
            wait.until(
                lambda current: current.execute_script(
                    "return window.__tfpStartupRaceResult || false;"
                )
            ),
        )
    except Exception as exc:
        raise RenderedAcceptanceError("follow-through startup-race probe did not complete") from exc
    driver.execute_cdp_cmd(
        "Page.removeScriptToEvaluateOnNewDocument",
        {"identifier": startup_script["identifier"]},
    )
    _require(
        startup_race.get("selected") == "Select a record"
        and "Source: Startup Race" in str(startup_race.get("source")),
        "a stale startup response overrode newer source-prefill intent",
    )
    try:
        driver.refresh()
        _wait_for_workspace(driver)
    except Exception as exc:
        raise RenderedAcceptanceError(
            "follow-through refresh after startup-race probe did not become ready"
        ) from exc
    refreshed_record = cast(
        "WebElement",
        wait.until(
            lambda current: next(
                (
                    element
                    for element in current.find_elements(
                        By.CSS_SELECTOR, "#follow-through-list [data-record-id]"
                    )
                    if element.get_attribute("data-record-id") == record_id
                ),
                False,
            )
        ),
    )
    refreshed_record.click()
    wait.until(
        lambda current: (
            updated_title in current.find_element(By.ID, "follow-through-selected-title").text
        )
    )

    try:
        failed_context_result = cast(
            dict[str, Any],
            driver.execute_async_script(
                """
            const done = arguments[arguments.length - 1];
            const originalFetch = window.fetch;
            const originalConsoleError = console.error;
            console.error = () => {};
            let failed = false;
            let detailRewritten = false;
            let capturedUpdateId = "";
            let recordId = "";
            let caughtError = "";
            const deadline = Date.now() + 5000;
            let finished = false;
            const finish = (timedOut = false) => {
              if (finished) return;
              finished = true;
              const current = document.querySelector(
                "#follow-through-list [aria-current='true']"
              );
              window.fetch = originalFetch;
              console.error = originalConsoleError;
              done({
                failed,
                detailRewritten,
                capturedUpdateId,
                caughtError,
                timedOut,
                recordId,
                currentId: current ? current.dataset.recordId : "",
                title: document.querySelector("#follow-through-selected-title").textContent,
                formTitle: document.querySelector("#follow-through-title").value,
              });
            };
            window.setTimeout(() => finish(true), 7000);
            const awaitUpdateCapture = () => {
              if (capturedUpdateId) {
                window.setTimeout(finish, 200);
              } else if (Date.now() >= deadline) {
                finish(true);
              } else {
                window.setTimeout(awaitUpdateCapture, 10);
              }
            };
            const awaitFailedContext = () => {
              if (detailRewritten && failed) {
                document.querySelector("#follow-through-update").click();
                awaitUpdateCapture();
              } else if (Date.now() >= deadline) {
                finish(true);
              } else {
                window.setTimeout(awaitFailedContext, 10);
              }
            };
            try {
              const selected = document.querySelector(
                "#follow-through-list [aria-current='true']"
              );
              if (!selected) throw new Error("NO_SELECTED_FOLLOW_THROUGH_RECORD");
              recordId = selected.dataset.recordId;
              window.fetch = (input, options = {}) => {
                const path = String(input);
                if (!detailRewritten && path.startsWith("/api/follow-through/record?")) {
                  detailRewritten = true;
                  return originalFetch(input, options).then(async (response) => {
                    const payload = await response.json();
                    payload.record = {
                      ...payload.record,
                      id: "synthetic_context_record",
                    };
                    return new Response(JSON.stringify(payload), {
                      status: response.status,
                      headers: { "Content-Type": "application/json" },
                    });
                  });
                }
                if (!failed && path.startsWith("/api/state?node_id=")) {
                  failed = true;
                  return Promise.reject(new Error("INTENTIONAL_CONTEXT_FAILURE"));
                }
                if (path === "/api/follow-through/update") {
                  capturedUpdateId = JSON.parse(options.body).record_id;
                  return Promise.reject(new Error("INTENTIONAL_UPDATE_CAPTURE"));
                }
                return originalFetch(input, options);
              };
              selected.click();
              awaitFailedContext();
            } catch (error) {
              caughtError = String(error);
              finish(true);
            }
                """
            ),
        )
    except Exception as exc:
        raise RenderedAcceptanceError(
            "follow-through failed-context probe did not return a bounded result"
        ) from exc
    _require(
        failed_context_result.get("failed") is True
        and failed_context_result.get("detailRewritten") is True
        and not failed_context_result.get("caughtError")
        and failed_context_result.get("timedOut") is False
        and failed_context_result.get("capturedUpdateId") == failed_context_result.get("recordId")
        and failed_context_result.get("currentId") == failed_context_result.get("recordId")
        and failed_context_result.get("title") == updated_title
        and failed_context_result.get("formTitle") == updated_title,
        "a failed selection context load desynchronized internal and visible record state",
    )
    checks.append("follow-async-latest-request-wins")

    Select(driver.find_element(By.ID, "follow-through-status-filter")).select_by_value("active")
    Select(driver.find_element(By.ID, "follow-through-type-filter")).select_by_value("action")
    Select(driver.find_element(By.ID, "follow-through-node-filter")).select_by_value(
        created_record.node_id
    )
    Select(driver.find_element(By.ID, "follow-through-measure-filter")).select_by_value(
        attribute_id
    )
    wait.until(
        lambda current: updated_title in current.find_element(By.ID, "follow-through-list").text
    )
    _require(
        len(driver.find_elements(By.CSS_SELECTOR, "#follow-through-list [data-record-id]")) == 1,
        "combined follow-through list filters did not narrow to the linked active action",
    )
    checks.append("follow-list-filtering")
    search = driver.find_element(By.ID, "follow-through-search")
    search.send_keys("evidence follow-through updated")
    wait.until(
        lambda current: updated_title in current.find_element(By.ID, "follow-through-list").text
    )
    checks.append("follow-search")
    search.clear()
    Select(driver.find_element(By.ID, "follow-through-status-filter")).select_by_value("")
    Select(driver.find_element(By.ID, "follow-through-type-filter")).select_by_value("")
    Select(driver.find_element(By.ID, "follow-through-node-filter")).select_by_value("")
    Select(driver.find_element(By.ID, "follow-through-measure-filter")).select_by_value("")

    baseline_ids = {
        value for value in _select_option_values(driver, select_id="snapshot-select") if value
    }
    _require(
        bool(baseline_ids),
        "follow-through acceptance requires an existing baseline snapshot",
    )
    baseline_id = sorted(baseline_ids)[0]

    workspace, responses = store.load()
    linked_question = next(
        question
        for question in workspace.questions
        if question.active
        and any(
            contribution.attribute_id == attribute_id for contribution in question.contributions
        )
    )
    existing_answer = responses.values.get(linked_question.id)
    changed_answer = "false" if existing_answer and existing_answer.value == "true" else "true"
    WorkspaceService(store).set_response(
        question_id=linked_question.id,
        value=changed_answer,
        expected_revision=responses.revision,
    )
    driver.refresh()
    _wait_for_workspace(driver)
    wait.until(
        lambda current: (
            current.find_element(By.ID, "follow-through-selected-title").text == updated_title
        )
    )
    checks.append("follow-refresh-persistence")

    _click_by_id(driver, "app-mode-history")
    before_follow_up = {
        value for value in _select_option_values(driver, select_id="snapshot-select") if value
    }
    driver.find_element(By.ID, "save-snapshot").click()
    wait.until(
        lambda current: (
            len(
                {
                    value
                    for value in _select_option_values(current, select_id="snapshot-select")
                    if value
                }
                - before_follow_up
            )
            == 1
        )
    )
    follow_up_id = next(
        iter(
            {value for value in _select_option_values(driver, select_id="snapshot-select") if value}
            - before_follow_up
        )
    )

    _click_by_id(driver, "app-mode-follow-through")
    wait.until(
        lambda current: (
            baseline_id
            in _select_option_values(current, select_id="follow-through-baseline-snapshot")
            and follow_up_id
            in _select_option_values(current, select_id="follow-through-follow-up-snapshot")
        )
    )
    _require(
        _select_option_value(
            driver,
            select_id="follow-through-baseline-snapshot",
            value=baseline_id,
        ),
        "baseline snapshot option disappeared before selection",
    )
    wait.until(
        lambda current: current.find_element(By.ID, "follow-through-link-baseline").is_enabled()
    )
    driver.find_element(By.ID, "follow-through-link-baseline").click()
    wait.until(
        lambda current: (
            f"Baseline: {baseline_id}"
            in current.find_element(By.ID, "follow-through-selected-links").text
        )
    )
    checks.append("follow-baseline-link")

    wait.until(
        lambda current: (
            follow_up_id
            in _select_option_values(current, select_id="follow-through-follow-up-snapshot")
        )
    )
    _require(
        _select_option_value(
            driver,
            select_id="follow-through-follow-up-snapshot",
            value=follow_up_id,
        ),
        "follow-up snapshot option disappeared before selection",
    )
    wait.until(
        lambda current: current.find_element(By.ID, "follow-through-link-follow-up").is_enabled()
    )
    driver.find_element(By.ID, "follow-through-link-follow-up").click()
    wait.until(
        lambda current: (
            f"Follow-up: {follow_up_id}"
            in current.find_element(By.ID, "follow-through-selected-links").text
        )
    )
    checks.append("follow-follow-up-link")
    expected_open_overlay_types = {
        "record_creation",
        "activation",
        "observation",
        "baseline_snapshot",
        "follow_up_snapshot",
    }

    def overlay_snapshot_ready(current: WebDriver) -> dict[str, Any] | bool:
        snapshot = cast(
            dict[str, Any],
            current.execute_script(
                """
                const timeline = document.querySelector("#follow-through-measure-timeline");
                return {
                  pointCount: timeline.querySelectorAll(".follow-through-point").length,
                  types: [...timeline.querySelectorAll("[data-overlay-type]")]
                    .map((item) => item.dataset.overlayType),
                  boundaries: [...timeline.querySelectorAll(
                    ".follow-through-overlay .follow-through-overlay-boundary"
                  )].map((item) => item.textContent || ""),
                  comparisonNotices: timeline.querySelectorAll(
                    ".follow-through-comparison .follow-through-noncausality"
                  ).length,
                  text: timeline.textContent || "",
                };
                """
            ),
        )
        types = snapshot.get("types")
        if (
            isinstance(types, list)
            and all(isinstance(item, str) for item in types)
            and expected_open_overlay_types <= set(types)
            and int(snapshot.get("pointCount", 0)) >= 2
            and int(snapshot.get("comparisonNotices", 0)) > 0
        ):
            return snapshot
        return False

    overlay_snapshot = cast(dict[str, Any], wait.until(overlay_snapshot_ready))
    _require(
        "Score" in str(overlay_snapshot["text"]),
        "longitudinal follow-through timeline omits measure scores",
    )
    checks.append("follow-longitudinal-timeline")
    initial_overlay_types = set(cast(list[str], overlay_snapshot["types"]))
    _require(
        expected_open_overlay_types <= initial_overlay_types,
        "longitudinal view omits open-record or snapshot temporal annotations",
    )
    overlay_boundaries = cast(list[str], overlay_snapshot["boundaries"])
    _require(
        len(overlay_boundaries) >= len(initial_overlay_types)
        and all("does not establish causation" in item for item in overlay_boundaries),
        "longitudinal temporal annotations omit their explicit non-causality boundary",
    )
    observed_overlay_types.update(initial_overlay_types)
    _require(
        int(overlay_snapshot["comparisonNotices"]) > 0
        and NON_CAUSALITY_NOTICE in str(overlay_snapshot["text"]),
        "linked comparison omits the exact non-causality notice",
    )
    checks.append("follow-non-causality-notice")

    lifecycle_service = WorkspaceLifecycleService(store)
    workspace, _responses = store.load()
    definition_change = LifecycleOperation(
        kind=LifecycleOperationKind.UPDATE_QUESTION,
        target_id=linked_question.id,
        changes={"text": f"{linked_question.text} Definition-change acceptance."},
        options={},
    )
    definition_preview = lifecycle_service.preview(definition_change)
    lifecycle_service.apply(
        definition_change,
        expected_revision=workspace.revision,
        preview_fingerprint=definition_preview.fingerprint,
    )
    driver.refresh()
    _wait_for_workspace(driver)
    wait.until(
        lambda current: (
            current.find_element(By.ID, "follow-through-selected-title").text == updated_title
        )
    )
    before_definition_snapshot = {
        value for value in _select_option_values(driver, select_id="snapshot-select") if value
    }
    driver.find_element(By.ID, "save-snapshot").click()
    wait.until(
        lambda current: (
            len(
                {
                    value
                    for value in _select_option_values(current, select_id="snapshot-select")
                    if value
                }
                - before_definition_snapshot
            )
            == 1
        )
    )
    wait.until(
        lambda current: current.find_element(
            By.ID, "follow-through-definition-warning"
        ).is_displayed()
    )
    wait.until(
        lambda current: (
            "3 snapshot points"
            in current.find_element(By.ID, "follow-through-longitudinal-summary").text
        )
    )
    _require(
        "refused" in driver.find_element(By.ID, "follow-through-definition-warning").text.casefold()
        and "definition"
        in driver.find_element(By.ID, "follow-through-definition-warning").text.casefold(),
        "longitudinal UI did not explicitly refuse a changed measure definition",
    )
    checks.append("follow-definition-change-refusal")

    project_measure = next(
        attribute
        for attribute in store.load()[0].attributes
        if attribute.subject_scope.value == "project"
    )
    _require(
        _select_option_value(
            driver,
            select_id="follow-through-measure-filter",
            value=project_measure.id,
        ),
        "project measure option disappeared before matrix selection",
    )
    driver.find_element(By.ID, "follow-through-refresh-matrix").click()
    wait.until(
        lambda current: bool(
            current.find_elements(By.CSS_SELECTOR, "#follow-through-project-matrix table tbody tr")
        )
    )
    matrix_text = driver.find_element(By.ID, "follow-through-project-matrix").text.casefold()
    _require(
        "does not average projects" in matrix_text and "combined score" not in matrix_text,
        "project matrix does not preserve separate project sources",
    )
    checks.append("follow-project-matrix")
    _run_project_matrix_semantic_acceptance(
        driver,
        primary_url=driver.current_url,
        selected_record_title=updated_title,
        checks=checks,
    )
    Select(driver.find_element(By.ID, "follow-through-measure-filter")).select_by_value("")

    before_json = set(downloads.glob("*.json"))
    export_json_button = driver.find_element(By.ID, "follow-through-export-json")
    driver.execute_script(
        "arguments[0].scrollIntoView({block: 'center', inline: 'nearest'});",
        export_json_button,
    )
    export_json_button.click()
    wait.until(lambda _current: bool(set(downloads.glob("*.json")) - before_json))
    follow_json_path = sorted(set(downloads.glob("*.json")) - before_json)[-1]
    follow_json = json.loads(follow_json_path.read_text(encoding="utf-8"))
    _require(
        follow_json.get("record_count") == 1
        and len(follow_json.get("records", [])) == 1
        and follow_json["records"][0].get("id") == record_id
        and bool(follow_json.get("events"))
        and follow_json.get("notice") == NON_CAUSALITY_NOTICE,
        "follow-through JSON export is not the canonical selected-record report",
    )
    checks.append("follow-json-export")

    server_url = driver.current_url
    before_html = set(downloads.glob("*.html"))
    export_html_button = driver.find_element(By.ID, "follow-through-export-html")
    driver.execute_script(
        "arguments[0].scrollIntoView({block: 'center', inline: 'nearest'});",
        export_html_button,
    )
    export_html_button.click()
    wait.until(lambda _current: bool(set(downloads.glob("*.html")) - before_html))
    follow_html_path = sorted(set(downloads.glob("*.html")) - before_html)[-1]
    follow_html = follow_html_path.read_text(encoding="utf-8")
    _require(
        updated_title in follow_html
        and "<script" not in follow_html.casefold()
        and "http://" not in follow_html.casefold()
        and "https://" not in follow_html.casefold(),
        "follow-through HTML export is not self-contained and script-free",
    )
    driver.get(follow_html_path.as_uri())
    wait.until(lambda current: updated_title in current.find_element(By.TAG_NAME, "body").text)
    _require(
        NON_CAUSALITY_NOTICE in driver.find_element(By.TAG_NAME, "body").text,
        "standalone follow-through HTML does not render its observational boundary",
    )
    checks.append("follow-html-export")
    driver.get(server_url)
    _wait_for_workspace(driver)

    wait.until(
        lambda current: updated_title in current.find_element(By.ID, "follow-through-list").text
    )
    driver.find_element(
        By.CSS_SELECTOR, f"#follow-through-list [data-record-id='{record_id}']"
    ).click()
    wait.until(
        lambda current: (
            current.find_element(By.ID, "follow-through-selected-title").text == updated_title
        )
    )
    resolution = driver.find_element(By.ID, "follow-through-transition-note")
    resolution.send_keys("Completed deliberately after recording the acceptance observation.")
    driver.find_element(By.ID, "follow-through-complete").click()
    wait.until(
        lambda current: (
            "Completed" in current.find_element(By.ID, "follow-through-selected-status").text
        )
    )
    _require(
        not driver.find_element(By.ID, "follow-through-activate").is_enabled()
        and not driver.find_element(By.ID, "follow-through-complete").is_enabled()
        and not driver.find_element(By.ID, "follow-through-abandon").is_enabled(),
        "completed record still exposes an enabled lifecycle transition",
    )
    wait.until(
        lambda current: bool(
            current.find_elements(
                By.CSS_SELECTOR,
                "#follow-through-measure-timeline [data-overlay-type='completion']",
            )
        )
    )
    observed_overlay_types.add("completion")
    checks.append("follow-record-complete")

    driver.find_element(By.ID, "follow-through-clear-draft").click()
    _click_by_id(driver, "app-mode-answer")
    driver.find_element(
        By.CSS_SELECTOR,
        f"#attribute-bars [data-source-kind='measure'][data-attribute-id='{attribute_id}']",
    ).click()
    _click_by_id(driver, "app-mode-follow-through")
    abandoned_title = "Rendered abandoned follow-through"
    driver.find_element(By.ID, "follow-through-title").send_keys(abandoned_title)
    driver.find_element(By.ID, "follow-through-description").send_keys(
        "A separate deliberately abandoned acceptance record."
    )
    driver.find_element(By.ID, "follow-through-rationale").send_keys(
        "Prove abandonment without attempting to reopen the completed record."
    )
    driver.find_element(By.ID, "follow-through-confirm-create").click()
    driver.find_element(By.ID, "follow-through-create").click()
    wait.until(
        lambda current: (
            current.find_element(By.ID, "follow-through-selected-title").text == abandoned_title
        )
    )
    driver.find_element(By.ID, "follow-through-transition-note").send_keys(
        "Abandoned deliberately because the acceptance record is no longer needed."
    )
    driver.find_element(By.ID, "follow-through-abandon").click()
    wait.until(
        lambda current: (
            "Abandoned" in current.find_element(By.ID, "follow-through-selected-status").text
        )
    )
    _require(
        any(
            item.title == abandoned_title and item.status.value == "abandoned"
            for item in FollowThroughStore(store).load().records
        ),
        "separate follow-through abandonment did not persist",
    )
    wait.until(
        lambda current: bool(
            current.find_elements(
                By.CSS_SELECTOR,
                "#follow-through-measure-timeline [data-overlay-type='abandonment']",
            )
        )
    )
    observed_overlay_types.add("abandonment")
    _require(
        observed_overlay_types
        == {
            "record_creation",
            "activation",
            "observation",
            "completion",
            "abandonment",
            "baseline_snapshot",
            "follow_up_snapshot",
        },
        "rendered longitudinal acceptance did not exercise all temporal overlay types",
    )
    checks.append("follow-longitudinal-overlays")
    checks.append("follow-record-abandon")
    return updated_title, record_id


def _run_studio_acceptance(
    driver: WebDriver,
    store: WorkspaceStore,
    downloads: Path,
    checks: list[str],
    diagnostics: dict[str, object] | None = None,
) -> tuple[str, str]:
    """Exercise the complete visible Studio-to-evidence journey in Edge."""

    from selenium.common.exceptions import StaleElementReferenceException
    from selenium.webdriver.common.by import By
    from selenium.webdriver.common.keys import Keys
    from selenium.webdriver.support.ui import Select, WebDriverWait

    if diagnostics is not None:
        diagnostics.update(phase="studio", intended_check="studio-navigation-context")

    wait = WebDriverWait(
        driver,
        15,
        poll_frequency=0.1,
        ignored_exceptions=(StaleElementReferenceException,),
    )
    studio_request_wait = WebDriverWait(
        driver,
        120,
        poll_frequency=0.1,
        ignored_exceptions=(StaleElementReferenceException,),
    )

    def owned_bytes() -> tuple[bytes, bytes, bytes, tuple[tuple[str, bytes], ...]]:
        snapshot_directory = store.directory / "snapshots"
        return (
            store.workspace_path.read_bytes(),
            store.responses_path.read_bytes(),
            FollowThroughStore(store).path.read_bytes(),
            tuple(
                (path.name, path.read_bytes()) for path in sorted(snapshot_directory.glob("*.json"))
            )
            if snapshot_directory.exists()
            else (),
        )

    def click_tree_entity(entity_id: str) -> None:
        def click_current(current: WebDriver) -> bool:
            try:
                candidates = current.find_elements(
                    By.CSS_SELECTOR,
                    f"#studio-tree button[data-entity-id='{entity_id}']",
                )
                if not candidates:
                    return False
                current.execute_script(
                    "arguments[0].scrollIntoView({block: 'center', inline: 'nearest'});",
                    candidates[0],
                )
                candidates[0].click()
                return True
            except StaleElementReferenceException:
                return False

        wait.until(click_current)

    def field(element_id: str, value: str) -> None:
        def set_current(current: WebDriver) -> bool:
            try:
                control = current.find_element(By.ID, element_id)
                control.clear()
                control.send_keys(value)
                return control.get_attribute("value") == value
            except StaleElementReferenceException:
                return False

        wait.until(set_current)

    def choose(element_id: str, value: str) -> None:
        def select_current(current: WebDriver) -> bool:
            try:
                control = current.find_element(By.ID, element_id)
                Select(control).select_by_value(value)
                return control.get_attribute("value") == value
            except StaleElementReferenceException:
                return False

        wait.until(select_current)

    def wait_for_question(question_id: str) -> None:
        wait.until(
            lambda current: (
                current.find_element(By.ID, "question-text").get_attribute("data-question-id")
                == question_id
            )
        )

    def studio_preview_request_count() -> int:
        return int(
            driver.execute_script(
                """
                return performance.getEntriesByType('resource').filter(entry =>
                  new URL(entry.name).pathname === '/api/studio/preview'
                ).length;
                """
            )
        )

    def assert_client_rejection(
        *,
        create_button_id: str,
        form_id: str,
        error_region_id: str,
        first_invalid_id: str,
        retained_control_id: str,
        retained_value: str,
    ) -> None:
        before = owned_bytes()
        request_count = studio_preview_request_count()
        _click_by_id(driver, create_button_id)
        wait.until(
            lambda current: (
                current.find_element(By.ID, error_region_id).is_displayed()
                and current.find_element(By.ID, first_invalid_id).get_attribute("aria-invalid")
                == "true"
            )
        )
        _require(
            driver.switch_to.active_element.get_attribute("id") == first_invalid_id,
            f"{form_id} did not focus its first invalid field",
        )
        _require(
            driver.find_element(By.ID, retained_control_id).get_attribute("value")
            == retained_value,
            f"{form_id} did not retain its authored draft value",
        )
        _require(
            not driver.find_element(By.ID, "studio-preview-apply").is_enabled(),
            f"{form_id} client rejection enabled Apply",
        )
        _require(
            studio_preview_request_count() == request_count,
            f"{form_id} sent a preview request for client-known invalid input",
        )
        _require(owned_bytes() == before, f"{form_id} client rejection changed owned bytes")

    def assert_tab_isolation(tab: str) -> None:
        result = cast(
            dict[str, object],
            driver.execute_script(
                """
                const expected = arguments[0];
                const panels = [...document.querySelectorAll('[data-studio-tab-panel]')];
                const active = panels.filter(panel => !panel.hidden);
                const inactive = panels.filter(panel => panel.hidden);
                const selected = [...document.querySelectorAll("button[id^='studio-tab-']")]
                  .filter(button => button.getAttribute('aria-selected') === 'true');
                return {
                  activeNames: active.map(panel => panel.dataset.studioTabPanel),
                  selectedIds: selected.map(button => button.id),
                  inactiveRectangles: inactive.reduce(
                    (count, panel) => count + panel.getClientRects().length, 0
                  ),
                  inactiveEnabledControls: inactive.reduce(
                    (count, panel) => count + [...panel.querySelectorAll(
                      'button, input, select, textarea'
                    )].filter(control => !control.disabled).length, 0
                  ),
                  inactiveValidatingControls: inactive.reduce(
                    (count, panel) => count + [...panel.querySelectorAll(
                      'input, select, textarea'
                    )].filter(control => control.willValidate && !control.disabled).length, 0
                  ),
                  expected,
                };
                """,
                tab,
            ),
        )
        _require(
            result.get("activeNames") == [tab]
            and result.get("selectedIds") == [f"studio-tab-{tab}"]
            and result.get("inactiveRectangles") == 0
            and result.get("inactiveEnabledControls") == 0
            and result.get("inactiveValidatingControls") == 0,
            f"Studio tab {tab} did not isolate layout, focus, and validation: {result}",
        )

    def preview_outcome(current: WebDriver) -> dict[str, object] | bool:
        outcome = cast(
            dict[str, object],
            current.execute_script(
                """
                const preview = document.querySelector('#studio-preview');
                const apply = document.querySelector('#studio-preview-apply');
                if (!preview || !apply) return {state: 'missing'};
                return {
                  state: preview.dataset.requestState || 'unknown',
                  operationKind: preview.dataset.operationKind || '',
                  workspaceRevision: preview.dataset.workspaceRevision || '',
                  fingerprint: preview.dataset.previewFingerprint || '',
                  text: preview.textContent || '',
                  applyEnabled: !apply.disabled,
                };
                """
            ),
        )
        return outcome if outcome.get("state") in {"ready", "error"} else False

    def apply_preview(
        expected_text: str,
        *,
        expected_operation_kind: str | None = None,
        bytes_before_preview: tuple[
            bytes,
            bytes,
            bytes,
            tuple[tuple[str, bytes], ...],
        ]
        | None = None,
    ) -> None:
        try:
            outcome = cast(dict[str, object], studio_request_wait.until(preview_outcome))
        except Exception as exc:
            raise RenderedAcceptanceError(
                f"Studio preview request did not settle for {expected_text}"
            ) from exc
        if outcome.get("state") != "ready":
            raise RenderedAcceptanceError(
                f"Studio preview request was rejected for {expected_text}"
            )
        _require(
            expected_text in str(outcome.get("text", "")) and outcome.get("applyEnabled") is True,
            f"Studio preview did not become applicable for {expected_text}",
        )
        if expected_operation_kind is not None:
            _require(
                outcome.get("operationKind") == expected_operation_kind,
                f"Studio preview returned the wrong operation kind for {expected_text}",
            )
        current_revision = store.load()[0].revision
        _require(
            str(outcome.get("workspaceRevision", "")) == str(current_revision),
            f"Studio preview returned the wrong workspace revision for {expected_text}",
        )
        fingerprint = str(outcome.get("fingerprint", ""))
        _require(
            len(fingerprint) == 64
            and all(character in "0123456789ABCDEF" for character in fingerprint),
            f"Studio preview returned an invalid fingerprint for {expected_text}",
        )
        if bytes_before_preview is not None:
            _require(
                owned_bytes() == bytes_before_preview,
                f"Studio preview changed owned bytes for {expected_text}",
            )
        revision = current_revision
        _click_by_id(driver, "studio-preview-apply")
        try:
            studio_request_wait.until(lambda _current: store.load()[0].revision > revision)
            studio_request_wait.until(
                lambda current: (
                    not current.find_element(By.ID, "studio-preview-apply").is_enabled()
                    and "Persisted Studio state loaded"
                    in current.find_element(By.ID, "studio-draft-status").text
                )
            )
        except Exception as exc:
            raise RenderedAcceptanceError(
                f"Studio apply did not finish refreshing {expected_text}"
            ) from exc

    def create_node(
        *,
        node_id: str,
        kind: str,
        title: str,
        parent_id: str,
        order: int,
        manual_id: str | None = None,
    ) -> None:
        _click_by_id(driver, "studio-new-definition")
        _click_by_id(driver, "studio-tab-structure")
        choose("studio-node-kind", kind)
        if manual_id is not None:
            details = driver.find_element(
                By.XPATH,
                "//*[@id='studio-node-id']/ancestor::details[@data-studio-advanced-id]",
            )
            _require(details.get_attribute("open") is None, "advanced ID opened by default")
            details.find_element(By.TAG_NAME, "summary").send_keys(Keys.SPACE)
            wait.until(lambda _current: details.get_attribute("open") is not None)
            field("studio-node-id", manual_id)
        else:
            _require(
                driver.find_element(By.ID, "studio-node-id").get_attribute("value") == "",
                "new structure form did not default to automatic ID generation",
            )
        field("studio-node-title", title)
        field("studio-node-description", f"Rendered Studio {kind} acceptance definition.")
        choose("studio-node-parent", parent_id)
        field("studio-node-order", str(order))
        before_preview = owned_bytes()
        _click_by_id(driver, "studio-node-create")
        studio_request_wait.until(preview_outcome)
        preview_text = driver.find_element(By.ID, "studio-preview-summary").text
        expected_mode = "manual override" if manual_id is not None else "generated automatically"
        _require(
            f"Definition ID to create ({expected_mode}): {node_id}." in preview_text,
            f"ordinary preview did not disclose the exact {expected_mode} ID {node_id}",
        )
        apply_preview(
            node_id,
            expected_operation_kind="create_node",
            bytes_before_preview=before_preview,
        )
        _require(
            any(node.id == node_id for node in store.load()[0].nodes),
            f"Studio did not persist {kind} {node_id}",
        )

    _click_by_id(driver, "app-mode-studio")
    wait.until(lambda current: current.find_element(By.ID, "studio-workspace").is_displayed())
    _require("mode=studio" in driver.current_url, "Studio navigation did not update history state")
    _click_by_id(driver, "app-mode-answer")
    driver.back()
    wait.until(lambda current: current.find_element(By.ID, "studio-workspace").is_displayed())
    driver.forward()
    wait.until(lambda current: not current.find_element(By.ID, "studio-workspace").is_displayed())
    driver.back()
    wait.until(lambda current: current.find_element(By.ID, "studio-workspace").is_displayed())
    checks.append("studio-navigation-context")

    field("studio-node-description", "Draft context retained across Studio tabs.")
    for tab in ("structure", "measures", "questions", "quality", "setup", "reuse"):
        _click_by_id(driver, f"studio-tab-{tab}")
        assert_tab_isolation(tab)
    _click_by_id(driver, "studio-tab-structure")
    _require(
        driver.find_element(By.ID, "studio-node-description").get_attribute("value")
        == "Draft context retained across Studio tabs.",
        "Studio tab changes lost the local structure draft",
    )
    _click_by_id(driver, "studio-tab-measures")
    _click_by_id(driver, "studio-tab-questions")
    driver.back()
    wait.until(
        lambda current: (
            current.find_element(By.ID, "studio-tab-measures").get_attribute("aria-selected")
            == "true"
        )
    )
    assert_tab_isolation("measures")
    driver.back()
    wait.until(
        lambda current: (
            current.find_element(By.ID, "studio-tab-structure").get_attribute("aria-selected")
            == "true"
        )
    )
    assert_tab_isolation("structure")
    driver.forward()
    wait.until(
        lambda current: (
            current.find_element(By.ID, "studio-tab-measures").get_attribute("aria-selected")
            == "true"
        )
    )
    _click_by_id(driver, "studio-tab-quality")
    driver.refresh()
    _wait_for_workspace(driver)
    wait.until(lambda current: current.find_element(By.ID, "studio-workspace").is_displayed())
    assert_tab_isolation("quality")
    _assert_no_horizontal_overflow(driver, "Studio tab-isolation desktop layout")
    checks.extend(("studio-tab-isolation", "studio-tab-history"))

    before_setup = (
        store.workspace_path.read_bytes(),
        store.responses_path.read_bytes(),
        FollowThroughStore(store).path.read_bytes(),
    )
    _click_by_id(driver, "studio-tab-setup")
    choose("studio-setup-profile", "minimal")
    _click_by_id(driver, "studio-setup-preview")
    wait.until(
        lambda current: (
            "not destructively reset"
            in current.find_element(By.ID, "studio-setup-preview-output").text
        )
    )
    _require(
        not driver.find_element(By.ID, "studio-setup-apply").is_enabled(),
        "minimal setup unexpectedly enabled destructive apply",
    )
    _require(
        before_setup
        == (
            store.workspace_path.read_bytes(),
            store.responses_path.read_bytes(),
            FollowThroughStore(store).path.read_bytes(),
        ),
        "minimal setup preview changed owned bytes",
    )
    checks.append("studio-minimal-setup")

    before_draft = store.workspace_path.read_bytes()
    _click_by_id(driver, "studio-new-definition")
    choose("studio-node-kind", "domain")
    field("studio-node-description", "Retained synthetic node draft.")
    choose("studio-node-parent", "human")
    field("studio-node-order", "80")
    assert_client_rejection(
        create_button_id="studio-node-create",
        form_id="studio-node-form",
        error_region_id="studio-node-errors",
        first_invalid_id="studio-node-title",
        retained_control_id="studio-node-description",
        retained_value="Retained synthetic node draft.",
    )
    field("studio-node-title", "Studio Acceptance Domain")
    node_id_details = driver.find_element(
        By.XPATH,
        "//*[@id='studio-node-id']/ancestor::details[@data-studio-advanced-id]",
    )
    _require(node_id_details.get_attribute("open") is None, "advanced node ID opened by default")
    node_id_details.find_element(By.TAG_NAME, "summary").send_keys(Keys.SPACE)
    wait.until(lambda _current: node_id_details.get_attribute("open") is not None)
    field("studio-node-id", "Invalid ID")
    assert_client_rejection(
        create_button_id="studio-node-create",
        form_id="studio-node-form",
        error_region_id="studio-node-errors",
        first_invalid_id="studio-node-id",
        retained_control_id="studio-node-title",
        retained_value="Studio Acceptance Domain",
    )
    field("studio-node-id", "")
    node_bytes_before_preview = owned_bytes()
    _click_by_id(driver, "studio-node-create")
    studio_request_wait.until(preview_outcome)
    _require(
        "Definition ID to create (generated automatically): studio_acceptance_domain."
        in driver.find_element(By.ID, "studio-preview-summary").text,
        "ordinary node preview did not disclose the generated ID",
    )
    apply_preview(
        "studio_acceptance_domain",
        expected_operation_kind="create_node",
        bytes_before_preview=node_bytes_before_preview,
    )
    _require(
        any(node.id == "studio_acceptance_domain" for node in store.load()[0].nodes),
        "Studio did not persist the generated domain ID",
    )
    checks.extend(
        (
            "studio-generated-node-id",
            "studio-manual-id-disclosure",
            "studio-manual-id-validation",
            "studio-field-validation",
            "studio-validation-no-request",
            "studio-validation-byte-preservation",
            "studio-create-domain",
            "studio-draft-no-persist",
            "studio-apply",
        )
    )
    _require(
        before_draft != store.workspace_path.read_bytes(),
        "Studio apply did not change workspace bytes",
    )
    create_node(
        node_id="studio_acceptance_project",
        kind="project",
        title="Studio Acceptance Project",
        parent_id="studio_acceptance_domain",
        order=10,
    )
    checks.append("studio-create-project")
    create_node(
        node_id="studio_acceptance_category",
        kind="category",
        title="Studio Acceptance Category",
        parent_id="studio_acceptance_project",
        order=20,
    )
    create_node(
        node_id="studio_acceptance_category_two",
        kind="category",
        title="Studio Acceptance Category Two",
        parent_id="studio_acceptance_project",
        order=30,
    )
    checks.append("studio-create-category")
    create_node(
        node_id="studio_collision_category",
        kind="category",
        title="Studio Collision Category",
        parent_id="studio_acceptance_project",
        order=40,
    )
    create_node(
        node_id="studio_collision_category_2",
        kind="category",
        title="Studio Collision Category",
        parent_id="studio_acceptance_project",
        order=50,
    )
    _require(
        {node.id for node in store.load()[0].nodes if node.title == "Studio Collision Category"}
        == {"studio_collision_category", "studio_collision_category_2"},
        "same-title node creation did not use the deterministic collision suffix",
    )
    checks.append("studio-generated-id-collision")
    create_node(
        node_id="studio_manual_reference",
        kind="category",
        title="Studio Manual Reference Category",
        parent_id="studio_acceptance_project",
        order=60,
        manual_id="studio_manual_reference",
    )

    click_tree_entity("studio_acceptance_category_two")
    _click_by_id(driver, "studio-node-move-up")
    apply_preview("studio_acceptance_category_two")
    reordered = {node.id: node for node in store.load()[0].nodes}
    _require(
        reordered["studio_acceptance_category_two"].order
        < reordered["studio_acceptance_category"].order,
        "accessible sibling reorder did not persist deterministic order",
    )
    checks.append("studio-accessible-reorder")

    click_tree_entity("studio_acceptance_category_two")
    choose("studio-node-parent", "studio_acceptance_category")
    _click_by_id(driver, "studio-node-preview")
    apply_preview("studio_acceptance_category_two")
    _require(
        next(
            node for node in store.load()[0].nodes if node.id == "studio_acceptance_category_two"
        ).parent_id
        == "studio_acceptance_category",
        "legal Studio reparent did not persist",
    )
    checks.append("studio-legal-reparent")

    _click_by_id(driver, "studio-new-definition")
    _click_by_id(driver, "studio-tab-measures")
    field("studio-measure-description", "Retained synthetic measure draft.")
    assert_client_rejection(
        create_button_id="studio-measure-create",
        form_id="studio-measure-form",
        error_region_id="studio-measure-errors",
        first_invalid_id="studio-measure-title",
        retained_control_id="studio-measure-description",
        retained_value="Retained synthetic measure draft.",
    )
    field("studio-measure-concept-id", "studio_acceptance")
    field("studio-measure-title", "Studio Acceptance Signal")
    field("studio-measure-description", "Explicit signal authored through the rendered Studio.")
    field("studio-measure-group", "Studio acceptance")
    field("studio-measure-order", "90")
    choose("studio-measure-class", "project_health")
    choose("studio-measure-scope", "project")
    field("studio-measure-low-label", "less explicit")
    field("studio-measure-high-label", "more explicit")
    _click_by_id(driver, "studio-measure-create")
    studio_request_wait.until(preview_outcome)
    _require(
        "Definition ID to create (generated automatically): studio_acceptance_signal."
        in driver.find_element(By.ID, "studio-preview-summary").text,
        "ordinary measure preview did not disclose the generated ID",
    )
    apply_preview("studio_acceptance_signal")
    checks.extend(("studio-create-measure", "studio-generated-measure-id"))

    field("studio-search", "studio_acceptance_signal")
    choose("studio-filter-type", "measure")
    wait.until(
        lambda current: (
            "Studio Acceptance Signal" in current.find_element(By.ID, "studio-search-results").text
        )
    )
    driver.find_element(
        By.XPATH,
        "//*[@id='studio-search-results']//button[contains(., 'Studio Acceptance Signal')]",
    ).click()
    field("studio-measure-description", "Edited visibly while semantic identity stays stable.")
    _click_by_id(driver, "studio-measure-preview")
    apply_preview("studio_acceptance_signal")
    measure = next(
        item for item in store.load()[0].attributes if item.id == "studio_acceptance_signal"
    )
    _require(
        measure.description == "Edited visibly while semantic identity stays stable.",
        "full Studio measure edit did not persist",
    )
    checks.append("studio-edit-full-measure")

    studio_question_id = "this_studio_authored_priority_is_explicit_and_reviewable"
    studio_question_copy_id = f"{studio_question_id}_copy"
    _click_by_id(driver, "studio-new-definition")
    _click_by_id(driver, "studio-tab-questions")
    field("studio-question-description", "Retained synthetic question draft.")
    assert_client_rejection(
        create_button_id="studio-question-create",
        form_id="studio-question-form",
        error_region_id="studio-question-errors",
        first_invalid_id="studio-question-node",
        retained_control_id="studio-question-description",
        retained_value="Retained synthetic question draft.",
    )
    choose("studio-question-node", "studio_acceptance_category")
    field("studio-question-text", "This Studio-authored priority is explicit and reviewable.")
    field("studio-question-description", "Rendered normal-user question authoring acceptance.")
    field("studio-question-tags", "studio, acceptance")
    field("studio-question-order", "10")
    choose("studio-question-scope", "project")
    choose("studio-question-temporal-class", "periodic_review")
    field("studio-question-cadence", "30")
    field("studio-question-true-label", "Explicit now")
    field("studio-question-false-label", "Needs clarification")
    _click_by_id(driver, "studio-contribution-add")
    _click_by_id(driver, "studio-contribution-add")
    contribution_cards = driver.find_elements(By.CSS_SELECTOR, ".studio-contribution")
    _require(len(contribution_cards) == 2, "Studio did not render two contribution editors")
    primary, secondary = contribution_cards
    Select(primary.find_element(By.CSS_SELECTOR, "[data-field='attribute_id']")).select_by_value(
        "studio_acceptance_signal"
    )
    Select(primary.find_element(By.CSS_SELECTOR, "[data-field='role']")).select_by_value("primary")
    for name, value in (
        ("true_points", "3"),
        ("false_points", "-2"),
        ("rationale", "Directly measures whether this priority is explicit."),
        ("true_explanation", "The priority is explicit enough to review."),
        ("false_explanation", "The priority still needs clarification."),
    ):
        control = primary.find_element(By.CSS_SELECTOR, f"[data-field='{name}']")
        control.clear()
        control.send_keys(value)
    Select(secondary.find_element(By.CSS_SELECTOR, "[data-field='attribute_id']")).select_by_value(
        "project_clarity"
    )
    Select(secondary.find_element(By.CSS_SELECTOR, "[data-field='role']")).select_by_value(
        "secondary"
    )
    for name, value in (
        ("true_points", "-1"),
        ("false_points", "1"),
        ("rationale", "A deliberate reverse-scored secondary clarity check."),
        ("true_explanation", "Explicit prioritization can narrow competing options."),
        ("false_explanation", "Unresolved priority can leave more options open."),
    ):
        control = secondary.find_element(By.CSS_SELECTOR, f"[data-field='{name}']")
        control.clear()
        control.send_keys(value)
    wait.until(
        lambda current: (
            "Hypothetical Studio draft"
            in current.find_element(By.ID, "studio-live-meaning-preview").text
            and "Primary" in current.find_element(By.ID, "studio-live-meaning-preview").text
            and "Secondary" in current.find_element(By.ID, "studio-live-meaning-preview").text
        )
    )
    checks.extend(
        (
            "studio-primary-secondary-contributions",
            "studio-reverse-scoring",
            "studio-temporal-cadence",
            "studio-live-draft-preview",
        )
    )
    question_bytes_before = store.workspace_path.read_bytes()
    _click_by_id(driver, "studio-question-create")
    wait.until(
        lambda current: (
            current.find_element(By.ID, "studio-preview").get_attribute("data-request-state")
            == "ready"
        )
    )
    _require(
        store.workspace_path.read_bytes() == question_bytes_before,
        "question preview persisted before explicit apply",
    )
    _require(
        f"Definition ID to create (generated automatically): {studio_question_id}."
        in driver.find_element(By.ID, "studio-preview-summary").text,
        "ordinary question preview did not disclose the generated ID",
    )
    apply_preview(studio_question_id)
    checks.extend(("studio-create-question", "studio-generated-question-id"))

    # Replay the stale preview over the real browser route and prove byte stability.
    stale_result = driver.execute_async_script(
        """
        const done = arguments[arguments.length - 1];
        fetch('/api/studio/apply', {
          method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({operation: {kind: 'create_node', target_ids: [], payload: {
            id: 'studio_stale_probe', kind: 'category', title: 'redacted',
            description: '', parent_id: 'studio_acceptance_project', order: 99
          }, options: {}}, expected_revision: 1, preview_fingerprint: 'A'.repeat(64)})
        }).then(async response => done({status: response.status, body: await response.json()}))
          .catch(error => done({error: String(error)}));
        """
    )
    _require(
        isinstance(stale_result, dict) and stale_result.get("status") == 409,
        f"stale Studio apply did not return 409: {stale_result}",
    )
    _require(
        not any(node.id == "studio_stale_probe" for node in store.load()[0].nodes),
        "stale Studio apply mutated the workspace",
    )
    stale_console_errors = extract_severe_console_errors(
        driver.get_log("browser")  # type: ignore[no-untyped-call]
    )
    _require(
        len(stale_console_errors) == 1
        and "/api/studio/apply" in stale_console_errors[0]
        and "409 (Conflict)" in stale_console_errors[0],
        "stale Studio apply did not produce exactly its expected browser conflict event: "
        + "; ".join(stale_console_errors),
    )
    checks.append("studio-stale-preview")

    # Deterministic search selects the authored question for duplication and lifecycle actions.
    field("studio-search", studio_question_id)
    choose("studio-filter-type", "question")
    studio_request_wait.until(
        lambda current: (
            "This Studio-authored priority"
            in current.find_element(By.ID, "studio-search-results").text
        )
    )
    driver.find_element(
        By.XPATH,
        "//*[@id='studio-search-results']//button[contains(., 'This Studio-authored priority')]",
    ).click()
    _require(
        driver.find_element(By.ID, "studio-question-id").get_attribute("readonly") is not None
        and driver.find_element(By.ID, "studio-question-id").get_attribute("value")
        == studio_question_id,
        "existing generated question ID was not displayed read-only",
    )
    checks.append("studio-existing-id-read-only")
    field("studio-question-duplicate-id", studio_question_copy_id)
    _click_by_id(driver, "studio-question-duplicate")
    apply_preview(studio_question_copy_id)
    _require(
        "duplicate-question-text"
        in {
            item.code
            for item in __import__(
                "true_false_processor.workspace_studio", fromlist=["audit_studio_workspace"]
            )
            .audit_studio_workspace(store.load()[0])
            .diagnostics
        },
        "definition-only duplicate did not surface an exact duplicate diagnostic",
    )
    checks.append("studio-duplicate-warning")
    field("studio-search", studio_question_copy_id)
    wait.until(
        lambda current: current.find_element(By.ID, "studio-search-summary").text.startswith(
            "1 matching definition"
        )
    )
    driver.find_element(
        By.CSS_SELECTOR,
        "#studio-search-results button",
    ).click()
    field(
        "studio-question-text",
        "This Studio-authored priority is explicit and reviewable?",
    )
    field("studio-question-order", "90")
    _click_by_id(driver, "studio-question-preview")
    apply_preview(studio_question_copy_id)

    # Bulk tags, archive, refresh-visible inactive selection, restore, and legal move.
    field("studio-bulk-search", studio_question_id)
    bulk_checkbox = wait.until(
        lambda current: current.find_element(
            By.CSS_SELECTOR,
            f"#studio-bulk-list input[value='{studio_question_id}']",
        )
    )
    bulk_checkbox.click()
    checks.append("studio-bulk-select")
    field("studio-bulk-tags", "journey")
    field("studio-bulk-remove-tags", "acceptance")
    _click_by_id(driver, "studio-bulk-tags-apply")
    apply_preview(studio_question_id)
    updated_question = next(
        item for item in store.load()[0].questions if item.id == studio_question_id
    )
    _require(
        "journey" in updated_question.tags and "acceptance" not in updated_question.tags,
        "bulk tag add/remove did not persist",
    )
    checks.append("studio-bulk-tags")
    bulk_checkbox = wait.until(
        lambda current: current.find_element(
            By.CSS_SELECTOR,
            f"#studio-bulk-list input[value='{studio_question_id}']",
        )
    )
    if not bulk_checkbox.is_selected():
        bulk_checkbox.click()
    _click_by_id(driver, "studio-bulk-archive")
    studio_request_wait.until(preview_outcome)
    _require(
        "archive/restore can reverse the definition state"
        in driver.find_element(By.ID, "studio-preview-summary").text.casefold(),
        "bulk archive preview did not state archive/restore reversibility",
    )
    checks.append("studio-bulk-archive-reversible")
    apply_preview(studio_question_id)
    if diagnostics is not None:
        diagnostics.update(
            intended_check="studio-bulk-restore-reversible",
            expected_stable_ids=[studio_question_id],
        )
    driver.refresh()
    _wait_for_workspace(driver)
    _click_by_id(driver, "app-mode-studio")
    _click_by_id(driver, "studio-tab-questions")
    field("studio-bulk-search", studio_question_id)
    choose("studio-bulk-state", "inactive")
    # A refresh can make the shell interactive before the larger Studio state has
    # finished hydrating. Wait on the persisted inactive question itself instead
    # of applying the short control-interaction timeout to that asynchronous state.
    inactive = studio_request_wait.until(
        lambda current: current.find_element(
            By.CSS_SELECTOR,
            f"#studio-bulk-list input[value='{studio_question_id}']",
        )
    )
    inactive.click()
    _click_by_id(driver, "studio-bulk-restore")
    studio_request_wait.until(preview_outcome)
    _require(
        "archive/restore can reverse the definition state"
        in driver.find_element(By.ID, "studio-preview-summary").text.casefold(),
        "bulk restore preview did not state archive/restore reversibility",
    )
    checks.append("studio-bulk-restore-reversible")
    apply_preview(studio_question_id)
    choose("studio-bulk-state", "")
    field("studio-bulk-search", studio_question_id)
    restored = wait.until(
        lambda current: current.find_element(
            By.CSS_SELECTOR,
            f"#studio-bulk-list input[value='{studio_question_id}']",
        )
    )
    if not restored.is_selected():
        restored.click()
    restored_copy = wait.until(
        lambda current: current.find_element(
            By.CSS_SELECTOR,
            f"#studio-bulk-list input[value='{studio_question_copy_id}']",
        )
    )
    if not restored_copy.is_selected():
        restored_copy.click()
    choose("studio-bulk-target-node", "studio_acceptance_category_two")
    _click_by_id(driver, "studio-bulk-move")
    apply_preview(studio_question_id)
    _require(
        {
            item.id: item.node_id
            for item in store.load()[0].questions
            if item.id in {studio_question_id, studio_question_copy_id}
        }
        == {
            studio_question_id: "studio_acceptance_category_two",
            studio_question_copy_id: "studio_acceptance_category_two",
        },
        "bulk question move did not preserve both authored question IDs",
    )
    checks.extend(("studio-archive-restore", "studio-bulk-move", "studio-refresh-persistence"))

    _click_by_id(driver, "studio-tab-quality")
    wait.until(
        lambda current: (
            "structural authoring"
            in current.find_element(By.ID, "studio-quality-summary").text.casefold()
        )
    )
    quality_text = driver.find_element(By.ID, "studio-quality-results").text
    _require(
        "near-duplicate-question-text" in quality_text,
        "quality dashboard omitted the Studio-authored near duplicate",
    )
    _require(
        "psychometric validity"
        in driver.find_element(By.ID, "studio-quality-summary").text.casefold(),
        "quality dashboard omitted its non-psychometric boundary",
    )
    checks.extend(("studio-quality-dashboard", "studio-near-duplicate-warning"))

    # Answer the newly authored question through the ordinary browser path.
    _click_by_id(driver, "app-mode-answer")
    category_button = wait.until(
        lambda current: current.find_element(
            By.XPATH,
            "//*[@id='hierarchy']//button[.//span[text()='Studio Acceptance Category Two']]",
        )
    )
    category_button.click()
    wait_for_question(studio_question_id)
    _click_by_id(driver, "answer-true")
    wait.until(lambda _current: store.load()[1].values.get(studio_question_id) is not None)
    wait_for_question(studio_question_copy_id)
    scorecard = WorkspaceService(store).scorecard(node_id="studio_acceptance_category_two")
    scorecard_text = json.dumps(scorecard, sort_keys=True)
    _require(
        "studio_acceptance_signal" in scorecard_text and studio_question_id in scorecard_text,
        "Studio-authored answer did not enter score and evidence",
    )
    _click_by_id(driver, "previous-question")
    wait_for_question(studio_question_id)
    _click_by_id(driver, "answer-false")
    wait.until(lambda _current: store.load()[1].values[studio_question_id].value == "false")
    wait_for_question(studio_question_copy_id)
    false_card = WorkspaceService(store).scorecard(node_id="studio_acceptance_category_two")
    _require(studio_question_id in json.dumps(false_card), "False evidence disappeared")
    _click_by_id(driver, "previous-question")
    wait_for_question(studio_question_id)
    _click_by_id(driver, "answer-true")
    wait.until(lambda _current: store.load()[1].values[studio_question_id].value == "true")
    wait_for_question(studio_question_copy_id)
    checks.append("studio-authored-question-scoring")

    _click_by_id(driver, "app-mode-review")
    _click_by_id(driver, "start-review-full")
    wait_for_question(studio_question_id)
    _click_by_id(driver, "answer-true")
    wait_for_question(studio_question_copy_id)
    _click_by_id(driver, "answer-false")
    wait.until(lambda current: current.find_element(By.ID, "session-remaining-count").text == "0")
    _click_by_id(driver, "complete-review")
    wait.until(
        lambda current: (
            "review" in current.find_element(By.ID, "review-completion-summary").text.casefold()
        )
    )
    checks.append("studio-review-compatibility")

    snapshot_ids_before = {path.stem for path in (store.directory / "snapshots").glob("*.json")}
    _click_by_id(driver, "save-snapshot")
    created_snapshot_ids = wait.until(
        lambda _current: (
            {path.stem for path in (store.directory / "snapshots").glob("*.json")}
            - snapshot_ids_before
        )
    )
    _require(len(created_snapshot_ids) == 1, "snapshot save did not create exactly one file")
    created_snapshot_id = next(iter(created_snapshot_ids))
    _click_by_id(driver, "app-mode-history")
    try:
        wait.until(
            lambda current: (
                current.find_element(By.ID, "lifecycle-panel").is_displayed()
                and any(
                    option.get_attribute("value") == created_snapshot_id
                    for option in current.find_elements(By.CSS_SELECTOR, "#snapshot-select option")
                )
            )
        )
    except Exception as exc:
        raise RenderedAcceptanceError(
            "history mode did not expose the newly saved immutable snapshot"
        ) from exc
    checks.append("studio-snapshot-compatibility")

    _click_by_id(driver, "app-mode-insights")
    evidence_link = wait.until(
        lambda current: current.find_element(
            By.CSS_SELECTOR,
            f"button.follow-through-source-button[data-question-id='{studio_question_id}']",
        )
    )
    evidence_link.click()
    _click_by_id(driver, "app-mode-follow-through")
    wait.until(
        lambda current: (
            studio_question_id in current.find_element(By.ID, "follow-through-source-links").text
            and current.find_element(By.ID, "follow-through-source-links").get_attribute(
                "data-revision-state"
            )
            == "ready"
            and current.find_element(By.ID, "follow-through-create").is_enabled()
        )
    )
    follow_title = "Studio authored evidence follow-through"
    field("follow-through-title", follow_title)
    field("follow-through-description", "Human-authored next step linked to Studio evidence.")
    field("follow-through-rationale", "Review the explicit evidence without automatic action.")
    _click_by_id(driver, "follow-through-confirm-create")
    _click_by_id(driver, "follow-through-create")
    studio_request_wait.until(
        lambda current: (
            current.find_element(By.ID, "follow-through-selected-title").text == follow_title
        )
    )
    follow_document = FollowThroughStore(store).load()
    _require(
        any(studio_question_id in record.linked_question_ids for record in follow_document.records),
        "human-authored follow-through did not retain the Studio evidence link",
    )
    checks.append("studio-follow-through-compatibility")

    # Clone the answered/reviewed/follow-through-linked category through visible
    # Studio controls. Reused measures are definition impact, not copied history.
    if diagnostics is not None:
        diagnostics["intended_check"] = "studio-clone-measure-impact"
    clone_workspace_before, clone_responses_before = store.load()
    clone_follow_before = FollowThroughStore(store).load()
    clone_owned_before = owned_bytes()
    clone_source_node = next(
        node for node in clone_workspace_before.nodes if node.id == "studio_acceptance_category_two"
    )
    clone_source_question_ids = {
        question.id
        for question in clone_workspace_before.questions
        if question.node_id == clone_source_node.id
    }
    clone_operation = LifecycleOperation(
        kind=LifecycleOperationKind.CLONE_SUBTREE,
        target_id=clone_source_node.id,
        changes={},
        options={"title": f"{clone_source_node.title} Copy"},
    )
    expected_clone_impact = WorkspaceLifecycleService(store).preview(clone_operation)
    expected_clone_measure_ids = set(expected_clone_impact.affected_measure_ids)
    expected_clone_question_ids = set(expected_clone_impact.affected_question_ids)
    expected_clone_node_ids = set(expected_clone_impact.affected_node_ids)
    _require(
        bool(expected_clone_measure_ids)
        and bool(expected_clone_question_ids)
        and clone_source_question_ids.isdisjoint(expected_clone_question_ids)
        and expected_clone_impact.current_response_question_ids == ()
        and expected_clone_impact.historical_event_count == 0
        and expected_clone_impact.historical_session_count == 0
        and expected_clone_impact.affected_follow_through_record_ids == (),
        "repository clone impact did not separate reused measures from source history",
    )
    _click_by_id(driver, "app-mode-studio")
    _click_by_id(driver, "studio-tab-structure")
    click_tree_entity(clone_source_node.id)
    driver.execute_script(
        """
        window.__studioClonePendingApplyDisabled = false;
        const preview = document.getElementById('studio-preview');
        const apply = document.getElementById('studio-preview-apply');
        const record = () => {
          if (preview.dataset.requestState === 'pending' && apply.disabled) {
            window.__studioClonePendingApplyDisabled = true;
          }
        };
        new MutationObserver(record).observe(preview, {attributes: true, subtree: true});
        new MutationObserver(record).observe(apply, {attributes: true});
        record();
        """
    )
    _click_by_id(driver, "studio-node-clone")
    clone_outcome = cast(dict[str, object], studio_request_wait.until(preview_outcome))
    _require(
        clone_outcome.get("state") == "ready"
        and clone_outcome.get("operationKind") == "clone_subtree"
        and driver.execute_script("return window.__studioClonePendingApplyDisabled === true;"),
        "visible Studio clone did not preserve pending-preview Apply protection",
    )
    _require(
        owned_bytes() == clone_owned_before,
        "visible Studio clone preview changed application-owned bytes",
    )
    clone_summary = driver.find_element(By.ID, "studio-preview-summary").text
    _require(
        f"{len(expected_clone_measure_ids)} measure(s)" in clone_summary
        and "Cloning copies definitions only" in clone_summary
        and "are not copied" in clone_summary,
        "visible Studio clone summary omitted reused measures or no-history boundary",
    )
    clone_advanced = driver.find_element(By.ID, "studio-preview-advanced")
    _require(
        clone_advanced.get_attribute("open") is None,
        "visible Studio clone technical details were expanded by default",
    )
    clone_advanced_summary = driver.find_element(
        By.CSS_SELECTOR, "#studio-preview-advanced > summary"
    )
    clone_advanced_summary.send_keys(Keys.SPACE)
    wait.until(lambda _current: clone_advanced.get_attribute("open") is not None)
    clone_advanced_text = driver.find_element(By.ID, "studio-preview-advanced-content").text
    clone_advanced_lines = {
        label: value
        for line in clone_advanced_text.splitlines()
        if ": " in line
        for label, value in (line.split(": ", 1),)
    }
    rendered_clone_measure_ids = set(
        clone_advanced_lines.get("Affected measure IDs", "").split(", ")
    ) - {"", "none"}
    rendered_clone_question_ids = set(
        clone_advanced_lines.get("Affected question IDs", "").split(", ")
    ) - {"", "none"}
    _require(
        rendered_clone_measure_ids == expected_clone_measure_ids
        and rendered_clone_question_ids == expected_clone_question_ids
        and clone_source_question_ids.isdisjoint(rendered_clone_question_ids)
        and clone_advanced_lines.get("Current answered question IDs") == "none"
        and clone_advanced_lines.get("Follow-through record IDs") == "none",
        "visible Studio clone advanced details mixed source history with reused measures",
    )
    apply_preview(
        next(iter(sorted(expected_clone_measure_ids))),
        expected_operation_kind="clone_subtree",
        bytes_before_preview=clone_owned_before,
    )
    cloned_workspace, cloned_responses = store.load()
    cloned_follow = FollowThroughStore(store).load()
    cloned_node_ids = {node.id for node in cloned_workspace.nodes} - {
        node.id for node in clone_workspace_before.nodes
    }
    cloned_question_ids = {question.id for question in cloned_workspace.questions} - {
        question.id for question in clone_workspace_before.questions
    }
    cloned_questions = tuple(
        question for question in cloned_workspace.questions if question.id in cloned_question_ids
    )
    _require(
        cloned_node_ids == expected_clone_node_ids
        and cloned_question_ids == expected_clone_question_ids
        and {
            contribution.attribute_id
            for question in cloned_questions
            for contribution in question.contributions
        }
        == expected_clone_measure_ids,
        "visible Studio clone did not create the previewed definitions and reused contributions",
    )
    _require(
        not (cloned_question_ids & set(cloned_responses.values))
        and not any(event.question_id in cloned_question_ids for event in cloned_responses.events)
        and not any(
            set(session.question_ids) & cloned_question_ids
            for session in cloned_responses.review_sessions
        )
        and not any(
            set(record.linked_question_ids) & cloned_question_ids
            for record in cloned_follow.records
        )
        and dict(cloned_responses.values) == dict(clone_responses_before.values)
        and cloned_responses.events == clone_responses_before.events
        and cloned_responses.review_sessions == clone_responses_before.review_sessions
        and cloned_follow.records == clone_follow_before.records
        and cloned_follow.events == clone_follow_before.events
        and owned_bytes()[3] == clone_owned_before[3],
        "visible Studio clone copied or changed personal history",
    )
    clone_destination_id = clone_source_node.parent_id
    _require(clone_destination_id is not None, "visible Studio clone source had no destination")
    clone_scorecard = json.dumps(
        WorkspaceService(store).scorecard(node_id=clone_destination_id), sort_keys=True
    )
    _require(
        all(question_id in clone_scorecard for question_id in cloned_question_ids)
        and all(measure_id in clone_scorecard for measure_id in expected_clone_measure_ids),
        "visible Studio clone definitions did not enter the destination scorecard",
    )
    checks.append("studio-clone-measure-impact")

    # Reuse exports are definition-only; backup remains the complete personal artifact.
    if diagnostics is not None:
        diagnostics["intended_check"] = "studio-template-compose"
    driver.execute_script(
        """
        document.getElementById('studio-reuse-selection').replaceChildren();
        document.getElementById('app-mode-studio').click();
        """
    )
    studio_request_wait.until(
        lambda current: bool(
            current.find_elements(
                By.CSS_SELECTOR,
                "#studio-reuse-selection input[data-node-id]",
            )
        )
    )

    def activate_reuse_tab(current: WebDriver) -> bool:
        try:
            return bool(
                current.execute_script(
                    """
                const tab = document.getElementById('studio-tab-reuse');
                if (!tab) return false;
                tab.click();
                const panel = document.querySelector("[data-studio-tab-panel='reuse']");
                return tab.getAttribute('aria-selected') === 'true'
                  && Boolean(panel) && !panel.hidden
                  && document.querySelectorAll(
                    '#studio-reuse-selection input[data-node-id]'
                  ).length > 0;
                """
                )
            )
        except StaleElementReferenceException:
            return False

    studio_request_wait.until(activate_reuse_tab)

    def select_reuse_root(current: WebDriver) -> bool:
        try:
            root_checkbox = current.find_element(
                By.CSS_SELECTOR,
                "#studio-reuse-selection input[data-node-id='studio_acceptance_category']",
            )
            if not root_checkbox.is_selected():
                current.execute_script("arguments[0].click();", root_checkbox)
            return root_checkbox.is_selected()
        except StaleElementReferenceException:
            return False

    studio_request_wait.until(select_reuse_root)
    existing_downloads = {path.resolve() for path in downloads.iterdir() if path.is_file()}
    _click_by_id(driver, "studio-template-export")
    _click_by_id(driver, "studio-pack-export")
    template_path, pack_path = cast(
        tuple[Path, Path],
        wait.until(lambda _current: _completed_studio_export_pair(downloads, existing_downloads)),
    )
    template_text = template_path.read_text(encoding="utf-8")
    pack_text = pack_path.read_text(encoding="utf-8")
    for forbidden in (
        "answer_events",
        "review_sessions",
        "snapshots",
        "follow-through",
        "follow_through",
        follow_title,
    ):
        _require(
            forbidden.casefold() not in template_text.casefold()
            and forbidden.casefold() not in pack_text.casefold(),
            f"reusable Studio export included personal history marker {forbidden}",
        )
    checks.extend(
        (
            "studio-template-compose",
            "studio-pack-compose",
            "studio-personal-history-exclusion",
        )
    )

    driver.find_element(By.ID, "studio-local-template-file").send_keys(str(template_path))
    wait.until(lambda current: current.find_element(By.ID, "studio-template-preview").is_enabled())
    choose("studio-template-parent", "studio_acceptance_project")
    _click_by_id(driver, "studio-template-preview")
    wait.until(lambda current: current.find_element(By.ID, "studio-template-apply").is_enabled())
    template_revision = store.load()[0].revision
    _click_by_id(driver, "studio-template-apply")
    wait.until(
        lambda current: (
            "Personal history was not copied" in current.find_element(By.ID, "studio-feedback").text
        )
    )
    studio_request_wait.until(lambda _current: store.load()[0].revision > template_revision)
    studio_request_wait.until(
        lambda current: (
            "Persisted Studio state loaded"
            in current.find_element(By.ID, "studio-draft-status").text
        )
    )
    studio_request_wait.until(activate_reuse_tab)
    studio_request_wait.until(
        lambda current: bool(
            current.execute_script(
                """
                const panel = document.querySelector("[data-studio-tab-panel='reuse']");
                return Boolean(
                  panel && !panel.hidden && document.getElementById('studio-local-pack-file')
                );
                """
            )
        )
    )
    installed_pack_ids_before = {
        record.installation_id for record in store.load()[0].installed_packs
    }
    driver.find_element(By.ID, "studio-local-pack-file").send_keys(str(pack_path))
    wait.until(lambda current: current.find_element(By.ID, "studio-pack-preview").is_enabled())
    _click_by_id(driver, "studio-pack-preview")
    wait.until(lambda current: current.find_element(By.ID, "studio-pack-apply").is_enabled())
    pack_revision = store.load()[0].revision
    _click_by_id(driver, "studio-pack-apply")
    wait.until(
        lambda current: (
            "provenance" in current.find_element(By.ID, "studio-feedback").text.casefold()
        )
    )
    studio_request_wait.until(lambda _current: store.load()[0].revision > pack_revision)
    studio_request_wait.until(
        lambda current: (
            "Persisted Studio state loaded"
            in current.find_element(By.ID, "studio-draft-status").text
        )
    )
    checks.append("studio-pack-provenance")
    installed_workspace, installed_responses = store.load()
    new_pack_records = tuple(
        record
        for record in installed_workspace.installed_packs
        if record.installation_id not in installed_pack_ids_before
    )
    _require(
        len(new_pack_records) == 1,
        "local Studio pack install did not retain exactly one new provenance record",
    )
    studio_pack_record = new_pack_records[0]
    studio_pack_question_id = next(
        (item.id for item in studio_pack_record.definition_fingerprints if item.kind == "question"),
        "",
    )
    _require(
        bool(studio_pack_question_id),
        "local Studio pack provenance did not contain an installed question definition",
    )

    # Seed bounded local history for the installed definition, then exercise its
    # actual existing-question edit form. Only the prerequisites are seeded here;
    # preview, invalidation, re-preview, and apply remain visible browser actions.
    pack_workspace, pack_responses = store.load()
    pack_question = next(
        item for item in pack_workspace.questions if item.id == studio_pack_question_id
    )
    workspace_service = WorkspaceService(store)
    pack_review = workspace_service.start_review(
        node_id=pack_question.node_id,
        mode="all",
        expected_revision=pack_responses.revision,
        as_of="2026-08-22T15:00:00Z",
    )
    _workspace, pack_responses = store.load()
    workspace_service.set_response(
        question_id=studio_pack_question_id,
        value="true",
        expected_revision=pack_responses.revision,
        session_id=pack_review.id,
        reviewed_at="2026-08-22T15:01:00Z",
    )
    _workspace, pack_responses = store.load()
    workspace_service.complete_review(
        session_id=pack_review.id,
        expected_revision=pack_responses.revision,
        completed_at="2026-08-22T15:02:00Z",
    )
    pack_snapshot, _pack_snapshot_path = save_workspace_snapshot(
        store,
        node_id=pack_question.node_id,
        label="Installed definition acceptance snapshot",
        created_at="2026-08-22T15:03:00Z",
    )
    pack_node_by_id = {item.id: item for item in pack_workspace.nodes}
    pack_source_node = pack_node_by_id[pack_question.node_id]
    _require(
        pack_source_node.parent_id is not None,
        "installed definition acceptance source did not have a legal destination scope",
    )
    pack_destination_node = pack_node_by_id[cast(str, pack_source_node.parent_id)]
    pack_destination_snapshot, _pack_destination_snapshot_path = save_workspace_snapshot(
        store,
        node_id=pack_destination_node.id,
        label="Installed definition destination acceptance snapshot",
        created_at="2026-08-22T15:03:30Z",
    )
    pack_follow_store = FollowThroughStore(store)
    pack_follow_service = WorkspaceFollowThroughService(pack_follow_store)
    pack_follow = pack_follow_store.load()
    saved_follow, pack_follow_record, _event = pack_follow_service.create(
        expected_revision=pack_follow.revision,
        record_type=FollowThroughRecordType.ACTION,
        node_id=pack_question.node_id,
        title="Installed definition acceptance follow-through",
        linked_question_ids=(studio_pack_question_id,),
        linked_attribute_ids=tuple(
            contribution.attribute_id for contribution in pack_question.contributions
        ),
        record_id="studio_pack_impact_follow",
    )
    pack_follow_service.link_snapshot(
        pack_follow_record.id,
        pack_snapshot.snapshot_id,
        slot="baseline",
        expected_revision=saved_follow.revision,
    )
    driver.refresh()
    _wait_for_workspace(driver)
    _click_by_id(driver, "app-mode-studio")
    _click_by_id(driver, "studio-tab-questions")
    field("studio-search", studio_pack_question_id)
    choose("studio-filter-type", "question")
    pack_result_selector = (
        "#studio-search-results button[data-entity-type='question']"
        f"[data-entity-id='{studio_pack_question_id}']"
    )
    studio_request_wait.until(
        lambda current: current.find_element(By.CSS_SELECTOR, pack_result_selector)
    ).click()
    original_pack_description = pack_question.description
    edited_pack_description = "Edited visibly with bounded lifecycle impact."
    field("studio-question-description", edited_pack_description)
    choose("studio-question-node", pack_destination_node.id)
    pack_changes = pack_question.to_dict()
    pack_changes.pop("id")
    pack_changes.pop("active")
    pack_changes["description"] = edited_pack_description
    pack_changes["node_id"] = pack_destination_node.id
    lifecycle_operation = LifecycleOperation(
        kind=LifecycleOperationKind.UPDATE_QUESTION,
        target_id=studio_pack_question_id,
        changes=pack_changes,
        options={},
    )
    expected_lifecycle_impact = WorkspaceLifecycleService(store).preview(lifecycle_operation)
    lifecycle_impact_bytes = owned_bytes()
    driver.execute_script(
        """
        window.__studioLifecyclePendingApplyDisabled = false;
        const preview = document.getElementById('studio-preview');
        const apply = document.getElementById('studio-preview-apply');
        const record = () => {
          if (preview.dataset.requestState === 'pending' && apply.disabled) {
            window.__studioLifecyclePendingApplyDisabled = true;
          }
        };
        new MutationObserver(record).observe(preview, {attributes: true, subtree: true});
        new MutationObserver(record).observe(apply, {attributes: true});
        record();
        """
    )
    _click_by_id(driver, "studio-question-preview")
    lifecycle_outcome = cast(dict[str, object], studio_request_wait.until(preview_outcome))
    _require(
        lifecycle_outcome.get("state") == "ready"
        and lifecycle_outcome.get("operationKind") == "update_question"
        and len(str(lifecycle_outcome.get("fingerprint", ""))) == 64
        and all(
            character in "0123456789ABCDEF"
            for character in str(lifecycle_outcome.get("fingerprint", ""))
        ),
        "existing installed definition lifecycle preview did not match repository state",
    )
    rendered_lifecycle_fingerprint = str(lifecycle_outcome["fingerprint"])
    _require(
        driver.execute_script("return window.__studioLifecyclePendingApplyDisabled === true;"),
        "Studio Apply was not disabled while the lifecycle preview was pending",
    )
    _require(
        owned_bytes() == lifecycle_impact_bytes,
        "existing definition lifecycle preview changed application-owned bytes",
    )
    expected_pack_lifecycle_impact = next(
        item
        for item in expected_lifecycle_impact.installed_pack_impacts
        if item.installation_id == studio_pack_record.installation_id
    )
    expected_candidate_scopes = {pack_source_node.id, pack_destination_node.id}
    for scoped_node in (pack_source_node, pack_destination_node):
        current_scope = scoped_node
        while current_scope.parent_id is not None:
            expected_candidate_scopes.add(current_scope.parent_id)
            current_scope = pack_node_by_id[current_scope.parent_id]
    _require(
        expected_lifecycle_impact.current_response_question_ids == (studio_pack_question_id,)
        and expected_lifecycle_impact.historical_event_count > 0
        and expected_lifecycle_impact.historical_session_count > 0
        and bool(expected_lifecycle_impact.affected_review_question_ids)
        and bool(expected_lifecycle_impact.affected_review_queues)
        and pack_follow_record.id in expected_lifecycle_impact.affected_follow_through_record_ids
        and pack_snapshot.snapshot_id in expected_lifecycle_impact.affected_snapshot_ids
        and pack_destination_snapshot.snapshot_id in expected_lifecycle_impact.affected_snapshot_ids
        and expected_candidate_scopes <= set(expected_lifecycle_impact.affected_scorecard_node_ids)
        and expected_pack_lifecycle_impact.status_before == "current"
        and expected_pack_lifecycle_impact.expected_status_after == "user-diverged"
        and expected_pack_lifecycle_impact.changed_definition_ids
        == (f"question:{studio_pack_question_id}",)
        and f"question:{studio_pack_question_id}"
        in expected_lifecycle_impact.changed_definition_ids,
        "existing definition lifecycle impact omitted bounded history, snapshot, or pack state",
    )
    lifecycle_summary = driver.find_element(By.ID, "studio-preview-summary").text.casefold()
    for consequence in (
        "currently answered",
        "historical answer event",
        "review session",
        "follow-through record",
        "immutable snapshot",
        "installed-pack provenance",
        "backup",
        "not represented as reversible",
    ):
        _require(
            consequence in lifecycle_summary,
            f"existing definition lifecycle summary omitted {consequence}",
        )
    _require(
        pack_source_node.title.casefold() in lifecycle_summary
        and pack_destination_node.title.casefold() in lifecycle_summary
        and "both areas and their ancestors" in lifecycle_summary,
        "candidate-scope summary did not name the source and destination scorecard areas",
    )
    lifecycle_advanced = driver.find_element(By.ID, "studio-preview-advanced")
    _require(
        not bool(driver.execute_script("return arguments[0].open;", lifecycle_advanced)),
        "candidate-scope technical IDs were not collapsed by default",
    )
    driver.execute_script("arguments[0].open = true;", lifecycle_advanced)
    lifecycle_advanced_text = driver.find_element(By.ID, "studio-preview-advanced-content").text
    for exact_value in (
        str(expected_lifecycle_impact.workspace_revision),
        str(expected_lifecycle_impact.responses_revision),
        str(expected_lifecycle_impact.follow_through_revision),
        rendered_lifecycle_fingerprint,
        expected_lifecycle_impact.snapshot_inventory_fingerprint,
        studio_pack_question_id,
        pack_source_node.id,
        pack_destination_node.id,
        pack_follow_record.id,
        pack_snapshot.snapshot_id,
        pack_destination_snapshot.snapshot_id,
        studio_pack_record.installation_id,
        f"question:{studio_pack_question_id}",
    ):
        _require(
            exact_value in lifecycle_advanced_text,
            f"existing definition lifecycle details omitted exact value {exact_value}",
        )
    choose("studio-question-node", pack_source_node.id)
    _require(
        driver.find_element(By.ID, "studio-preview").get_attribute("data-request-state") == "idle"
        and not driver.find_element(By.ID, "studio-preview-apply").is_enabled(),
        "destination change did not invalidate the candidate-scope lifecycle preview",
    )
    choose("studio-question-node", pack_destination_node.id)
    _click_by_id(driver, "studio-question-preview")
    lifecycle_outcome = cast(dict[str, object], studio_request_wait.until(preview_outcome))
    _require(
        lifecycle_outcome.get("fingerprint") == rendered_lifecycle_fingerprint,
        "existing definition re-preview did not restore its exact lifecycle binding",
    )
    _workspace, seeded_pack_responses = store.load()
    seeded_pack_history = (
        dict(seeded_pack_responses.values),
        seeded_pack_responses.events,
        seeded_pack_responses.review_sessions,
    )
    seeded_pack_follow = FollowThroughStore(store).load()
    seeded_pack_snapshots = owned_bytes()[3]
    apply_preview(
        studio_pack_question_id,
        expected_operation_kind="update_question",
        bytes_before_preview=lifecycle_impact_bytes,
    )
    edited_workspace, installed_responses = store.load()
    edited_pack_question = next(
        item for item in edited_workspace.questions if item.id == studio_pack_question_id
    )
    edited_pack_status = next(
        item
        for item in WorkspacePackService(store).status()["installed_packs"]
        if item["installation_id"] == studio_pack_record.installation_id
    )
    _require(
        edited_pack_question.description == edited_pack_description
        and edited_pack_question.node_id == pack_destination_node.id
        and edited_pack_status["status"] == "user-diverged"
        and edited_pack_status["changed_definition_ids"] == [f"question:{studio_pack_question_id}"],
        "visible existing definition edit did not create the expected pack divergence",
    )
    destination_scorecard = WorkspaceService(store).scorecard(node_id=pack_destination_node.id)
    _require(
        studio_pack_question_id in json.dumps(destination_scorecard, sort_keys=True),
        "destination scorecard did not include the moved definition's evidence",
    )
    _require(
        (
            dict(installed_responses.values),
            installed_responses.events,
            installed_responses.review_sessions,
        )
        == seeded_pack_history,
        "visible existing definition edit changed answers or history",
    )
    applied_pack_follow = FollowThroughStore(store).load()
    _require(
        applied_pack_follow.records == seeded_pack_follow.records
        and applied_pack_follow.events == seeded_pack_follow.events
        and any(
            studio_pack_question_id in record.linked_question_ids
            for record in applied_pack_follow.records
        )
        and owned_bytes()[3] == seeded_pack_snapshots,
        "visible candidate-scope move changed snapshot or follow-through attribution",
    )
    _require(
        original_pack_description != edited_pack_description,
        "existing definition acceptance edit was not a real field change",
    )
    checks.append("studio-existing-definition-impact")
    checks.append("studio-candidate-scope-impact")

    # Build one real bulk preview spanning the answered/history-linked authored question
    # and one installed-pack question. This binds every Studio impact connector in one
    # rendered, byte-preserving preview before deliberately creating pack divergence.
    _click_by_id(driver, "studio-tab-questions")
    choose("studio-bulk-state", "")
    field("studio-bulk-search", "")
    while checked := driver.find_elements(By.CSS_SELECTOR, "#studio-bulk-list input:checked"):
        try:
            checked[0].click()
        except StaleElementReferenceException:
            continue
    selected_impact_ids = tuple(sorted((studio_question_id, studio_pack_question_id)))

    def find_impact_checkbox(current: WebDriver, *, target: str) -> WebElement:
        return current.find_element(
            By.CSS_SELECTOR,
            f"#studio-bulk-list input[value='{target}']",
        )

    for question_id in selected_impact_ids:
        field("studio-bulk-search", question_id)
        checkbox = studio_request_wait.until(partial(find_impact_checkbox, target=question_id))
        if not checkbox.is_selected():
            checkbox.click()
    field("studio-bulk-tags", "pack-divergence-probe")
    field("studio-bulk-remove-tags", "")
    impact_operation = StudioOperation(
        kind=StudioOperationKind.BULK_QUESTIONS_TAGS,
        target_ids=selected_impact_ids,
        payload={"add": ["pack-divergence-probe"], "remove": []},
        options={},
    )
    expected_impact = WorkspaceStudioService(store).preview(impact_operation)
    impact_bytes_before = owned_bytes()
    driver.execute_script(
        """
        window.__studioPendingApplyDisabled = false;
        const preview = document.getElementById('studio-preview');
        const apply = document.getElementById('studio-preview-apply');
        const record = () => {
          if (preview.dataset.requestState === 'pending' && apply.disabled) {
            window.__studioPendingApplyDisabled = true;
          }
        };
        new MutationObserver(record).observe(preview, {attributes: true, subtree: true});
        new MutationObserver(record).observe(apply, {attributes: true});
        record();
        """
    )
    _click_by_id(driver, "studio-bulk-tags-apply")
    impact_outcome = cast(dict[str, object], studio_request_wait.until(preview_outcome))
    _require(
        impact_outcome.get("state") == "ready" and impact_outcome.get("applyEnabled") is True,
        "complete Studio impact preview did not become ready",
    )
    _require(
        driver.execute_script("return window.__studioPendingApplyDisabled === true;"),
        "Studio Apply was not observed disabled while the impact preview was pending",
    )
    _require(
        owned_bytes() == impact_bytes_before,
        "complete Studio impact preview mutated application-owned bytes",
    )
    _require(
        impact_outcome.get("fingerprint") == expected_impact.fingerprint,
        "rendered Studio impact fingerprint did not match repository state",
    )
    _require(
        set(expected_impact.current_answered_question_ids) == set(selected_impact_ids)
        and expected_impact.historical_event_count > 0
        and expected_impact.historical_session_count > 0
        and bool(expected_impact.affected_review_question_ids)
        and bool(expected_impact.affected_scorecard_node_ids)
        and bool(expected_impact.affected_follow_through_record_ids)
        and expected_impact.affected_follow_through_event_count > 0
        and created_snapshot_id in expected_impact.affected_snapshot_ids
        and studio_pack_record.installation_id
        in {item.installation_id for item in expected_impact.installed_pack_impacts},
        "repository impact did not include answer, review, follow-through, snapshot, "
        "and pack state",
    )
    ordinary_summary = driver.find_element(By.ID, "studio-preview-summary").text
    for consequence in (
        "currently answered",
        "historical answer event",
        "review session",
        "scorecard area",
        "follow-through record",
        "immutable snapshot",
        "installed-pack provenance",
        "backup",
        "reversible",
    ):
        _require(
            consequence in ordinary_summary.casefold(),
            f"ordinary Studio impact summary omitted {consequence}",
        )
    _require(
        expected_impact.fingerprint not in ordinary_summary
        and all(question_id not in ordinary_summary for question_id in selected_impact_ids)
        and all(
            code not in ordinary_summary
            for code in (
                *expected_impact.structural_warning_codes,
                *expected_impact.structural_blocker_codes,
            )
        ),
        "technical identifiers dominated the ordinary Studio impact summary",
    )
    advanced = driver.find_element(By.ID, "studio-preview-advanced")
    _require(
        not bool(driver.execute_script("return arguments[0].open;", advanced)),
        "advanced Studio impact details were not collapsed by default",
    )
    checks.append("studio-preview-impact")

    # A real draft edit invalidates the exact preview and disables Apply.
    field("studio-bulk-tags", "invalidated-impact-draft")
    _require(
        driver.find_element(By.ID, "studio-preview").get_attribute("data-request-state") == "idle"
        and not driver.find_element(By.ID, "studio-preview-apply").is_enabled(),
        "changing Studio operation input did not invalidate the pending preview",
    )
    field("studio-bulk-tags", "pack-divergence-probe")
    _click_by_id(driver, "studio-bulk-tags-apply")
    impact_outcome = cast(dict[str, object], studio_request_wait.until(preview_outcome))
    _require(
        impact_outcome.get("fingerprint") == expected_impact.fingerprint,
        "re-preview after draft invalidation did not restore the exact binding",
    )

    advanced_summary = driver.find_element(
        By.CSS_SELECTOR,
        "#studio-preview-advanced > summary",
    )
    _require(
        advanced_summary.tag_name.casefold() == "summary" and advanced_summary.is_displayed(),
        "advanced Studio details control was not a visible native disclosure",
    )
    advanced_summary.click()
    wait.until(
        lambda current: bool(
            current.execute_script(
                "return document.getElementById('studio-preview-advanced').open;"
            )
        )
    )
    advanced_text = driver.find_element(By.ID, "studio-preview-advanced-content").text
    for exact_value in (
        str(expected_impact.workspace_revision),
        str(expected_impact.responses_revision),
        str(expected_impact.follow_through_revision),
        expected_impact.fingerprint,
        *expected_impact.affected_question_ids,
        *expected_impact.affected_follow_through_record_ids,
        *expected_impact.affected_snapshot_ids,
        *(item.installation_id for item in expected_impact.installed_pack_impacts),
        *expected_impact.changed_definition_ids,
    ):
        _require(
            exact_value in advanced_text,
            f"advanced Studio impact details omitted exact value {exact_value}",
        )
    advanced_summary.send_keys(Keys.SPACE)
    wait.until(
        lambda current: (
            not bool(
                current.execute_script(
                    "return document.getElementById('studio-preview-advanced').open;"
                )
            )
        )
    )
    advanced_summary.send_keys(Keys.ENTER)
    wait.until(
        lambda current: bool(
            current.execute_script(
                "return document.getElementById('studio-preview-advanced').open;"
            )
        )
    )
    _require(
        driver.execute_script(
            """
            const summary = arguments[0];
            const style = getComputedStyle(summary);
            return document.activeElement === summary && style.outlineStyle !== 'none'
              && style.outlineWidth !== '0px';
            """,
            advanced_summary,
        ),
        "advanced Studio disclosure did not retain visible keyboard focus",
    )
    checks.append("studio-progressive-disclosure")

    response_history_before_divergence = (
        dict(installed_responses.values),
        installed_responses.events,
        installed_responses.review_sessions,
    )
    provenance_before_divergence = studio_pack_record.to_dict()
    apply_preview(
        studio_pack_question_id,
        expected_operation_kind="bulk_questions_tags",
        bytes_before_preview=impact_bytes_before,
    )
    diverged_workspace, diverged_responses = store.load()
    diverged_question = next(
        item for item in diverged_workspace.questions if item.id == studio_pack_question_id
    )
    diverged_record = next(
        item
        for item in diverged_workspace.installed_packs
        if item.installation_id == studio_pack_record.installation_id
    )
    pack_status = WorkspacePackService(store).status()
    installed_status = next(
        item
        for item in pack_status["installed_packs"]
        if item["installation_id"] == studio_pack_record.installation_id
    )
    _require(
        installed_status["status"] == "user-diverged"
        and installed_status["changed_definition_ids"] == [f"question:{studio_pack_question_id}"],
        "installed pack did not report the exact visible Studio definition divergence",
    )
    _require(
        "pack-divergence-probe" in diverged_question.tags
        and diverged_record.to_dict() == provenance_before_divergence,
        "Studio pack divergence was automatically overwritten or changed provenance",
    )
    _require(
        (
            dict(diverged_responses.values),
            diverged_responses.events,
            diverged_responses.review_sessions,
        )
        == response_history_before_divergence,
        "definition divergence copied or changed answers and history",
    )
    _click_by_id(driver, "studio-tab-reuse")
    wait.until(
        lambda current: (
            current.find_element(By.ID, "studio-pack-status").is_displayed()
            and "user-diverged" in current.find_element(By.ID, "studio-pack-status").text.casefold()
        )
    )
    checks.append("studio-pack-divergence")

    backup_before = {
        path.resolve(): (path.stat().st_mtime_ns, path.stat().st_size)
        for path in downloads.iterdir()
        if path.is_file() and path.suffix == ".zip"
    }
    _click_by_id(driver, "app-mode-history")
    _click_by_id(driver, "backup-download")
    wait.until(
        lambda _current: any(
            path.is_file()
            and path.suffix == ".zip"
            and backup_before.get(path.resolve()) != (path.stat().st_mtime_ns, path.stat().st_size)
            for path in downloads.iterdir()
        )
    )
    backup_path = next(
        path
        for path in downloads.iterdir()
        if path.is_file()
        and path.suffix == ".zip"
        and backup_before.get(path.resolve()) != (path.stat().st_mtime_ns, path.stat().st_size)
    )
    inspection = inspect_workspace_backup(backup_path)
    _require(
        inspection.manifest["workspace_id"] == store.load()[0].id,
        "Studio journey backup failed inspection",
    )
    checks.append("studio-normal-user-end-to-end")

    _click_by_id(driver, "app-mode-studio")
    wait.until(lambda current: current.find_element(By.ID, "studio-workspace").is_displayed())
    _assert_no_horizontal_overflow(driver, "Studio desktop layout")
    checks.append("studio-desktop-layout")
    return studio_question_id, follow_title


def run_rendered_acceptance(
    directory: str | Path,
    *,
    artifacts_directory: str | Path | None = None,
    headless: bool = True,
    browser_binary: str | Path | None = None,
    driver_path: str | Path | None = None,
) -> RenderedAcceptanceReport:
    """Run rendered desktop/mobile acceptance in real Microsoft Edge.

    The supplied workspace directory must be disposable and must not already contain
    workspace-owned files. It remains available after the run for inspection.
    """

    try:
        from selenium import webdriver
        from selenium.webdriver.common.by import By
        from selenium.webdriver.common.keys import Keys
        from selenium.webdriver.edge.options import Options
        from selenium.webdriver.edge.service import Service
        from selenium.webdriver.support.ui import Select, WebDriverWait
    except ImportError as exc:
        raise RenderedAcceptanceError(
            "rendered acceptance requires the optional acceptance dependencies; "
            'install with python -m pip install -e ".[dev,acceptance]"'
        ) from exc

    workspace_directory = Path(directory).resolve()
    artifacts = (
        Path(artifacts_directory).resolve()
        if artifacts_directory is not None
        else workspace_directory / "acceptance-artifacts"
    )
    downloads = artifacts / "downloads"
    artifacts.mkdir(parents=True, exist_ok=True)
    if downloads.exists():
        shutil.rmtree(downloads)
    downloads.mkdir(parents=True)

    store = WorkspaceStore(workspace_directory)
    store.initialize(title="Rendered Acceptance Workspace")
    truth_store = TruthLedgerStore(workspace_directory / "truth-ledger")
    truth_store.initialize("rendered.synthetic.context")
    truth_binding_store = TruthBindingStore(workspace_directory / "truth-bindings.local.json")
    truth_repository, original_truth_gitignore = initialize_disposable_truth_repository(
        workspace_directory
    )
    initial_review = WorkspaceService(store).review_status()
    initial_review_summary = cast(dict[str, Any], initial_review["summary"])

    options = Options()
    if headless:
        options.add_argument("--headless=new")
    options.add_argument("--disable-gpu")
    options.add_argument("--no-first-run")
    options.add_argument("--no-default-browser-check")
    options.set_capability(
        "ms:loggingPrefs",
        {"browser": "ALL", "performance": "ALL"},
    )
    options.add_experimental_option(
        "prefs",
        {
            "download.default_directory": str(downloads),
            "download.prompt_for_download": False,
            "download.directory_upgrade": True,
            "safebrowsing.enabled": True,
        },
    )
    if browser_binary is not None:
        options.binary_location = str(Path(browser_binary).resolve())

    service = (
        Service(executable_path=str(Path(driver_path).resolve())) if driver_path else Service()
    )
    driver: WebDriver | None = None
    server: ThreadingHTTPServer | None = None
    server_thread: threading.Thread | None = None
    checks: list[str] = []
    screenshots: list[str] = []
    request_urls: tuple[str, ...] = ()
    console_errors: tuple[str, ...] = ()
    external_requests: tuple[str, ...] = ()
    diagnostics: dict[str, object] = {
        "phase": "startup",
        "intended_check": "desktop-layout",
    }

    try:
        server, server_thread, url = _start_server(
            store,
            truth_store=truth_store,
            truth_binding_store=truth_binding_store,
        )
        driver = webdriver.Edge(service=service, options=options)
        driver.execute_cdp_cmd(
            "Page.setDownloadBehavior",
            {"behavior": "allow", "downloadPath": str(downloads)},
        )
        _set_viewport_size(driver, width=1440, height=900)
        driver.get(url)
        _wait_for_workspace(driver)

        hierarchy_text = driver.find_element(By.ID, "hierarchy").text
        for expected in (
            HUMAN_PROFILE_TITLE,
            "Personal Profile",
            "Projects",
            "Portfolio Review",
            "First Meaningful Project",
            "Purpose",
            "Clarity",
            "Readiness",
            "Momentum",
            "Sustainability",
        ):
            _require(expected in hierarchy_text, f"hierarchy is missing {expected}")
        _click_by_id(driver, "app-mode-review")
        WebDriverWait(driver, 15).until(
            lambda current: current.find_element(By.ID, "review-dashboard").is_displayed()
        )
        _require(
            driver.find_element(By.ID, "review-dashboard").is_displayed(),
            "review dashboard did not render",
        )
        for element_id, summary_key in (
            ("review-due-count", "due_count"),
            ("review-unanswered-count", "unanswered_count"),
            ("review-current-count", "current_count"),
            ("review-untracked-count", "untracked_count"),
            ("review-unscheduled-count", "unscheduled_count"),
        ):
            _require(
                driver.find_element(By.ID, element_id).text
                == str(initial_review_summary[summary_key]),
                f"initial review count is incorrect for {summary_key}",
            )
        _require(
            "not truth or accuracy"
            in driver.find_element(By.ID, "review-dashboard").text.casefold(),
            "review dashboard lacks the freshness caution",
        )
        _assert_no_horizontal_overflow(driver, "desktop layout")
        checks.extend(("desktop-layout", "hierarchy", "initial-question-flow", "review-dashboard"))

        desktop_path = artifacts / "desktop-initial.png"
        driver.save_screenshot(str(desktop_path))
        screenshots.append(str(desktop_path))
        _click_by_id(driver, "app-mode-answer")

        progress_before = driver.find_element(By.ID, "progress").text
        answers = (
            "true",
            "false",
            "true",
            "true",
            "false",
            "true",
            "true",
            "true",
            "false",
        )
        for index, answer in enumerate(answers):
            previous = driver.find_element(By.ID, "progress").text
            if index == 2:
                driver.find_element(By.TAG_NAME, "body").send_keys("t")
            else:
                driver.find_element(By.ID, f"answer-{answer}").click()
            WebDriverWait(driver, 15).until(partial(_progress_changed, previous=previous))
        progress_after = driver.find_element(By.ID, "progress").text
        _require(progress_after != progress_before, "answer progress did not update")
        WebDriverWait(driver, 15).until(
            lambda current: bool(current.find_elements(By.CSS_SELECTOR, "#radar svg.radar"))
        )
        _require(
            len(driver.find_elements(By.CSS_SELECTOR, "#attribute-bars .attribute-row")) >= 3,
            "live scoped measure cards did not render",
        )
        _require(
            "Structure" in driver.find_element(By.ID, "concept-groups").text,
            "concept-family grouping did not render",
        )
        _require(
            bool(driver.find_element(By.ID, "insights").text.strip()),
            "meaning summary did not render",
        )
        _require(
            "Source breakdown" in driver.find_element(By.ID, "attribute-bars").text,
            "source breakdown did not render",
        )
        measure_text = driver.find_element(By.ID, "attribute-bars").text
        _require(
            "Personal Structure Capacity" in measure_text
            and "Project Structural Readiness" in measure_text,
            "personal and project Structure measures did not render separately",
        )
        _click_by_id(driver, "app-mode-review")
        _require(
            int(driver.find_element(By.ID, "review-current-count").text) > 0,
            "tracked answers did not render a current review state",
        )
        _click_by_id(driver, "app-mode-answer")
        checks.append("review-current-evidence")
        _require(
            "You indicate that you generally act without unnecessary permission-seeking."
            in measure_text,
            "natural-language reverse-scored evidence did not render",
        )
        _open_closest_details(driver, "evidence")
        _open_descendant_details(driver, "evidence")
        WebDriverWait(driver, 15).until(
            lambda current: "+1 point" in current.find_element(By.ID, "evidence").text
        )
        checks.extend(
            (
                "true-false-keyboard",
                "live-score-bars",
                "radar-graph",
                "meaning-summary",
                "concept-families",
                "source-breakdown",
                "scoped-structure-separation",
                "natural-language-evidence",
                "evidence",
            )
        )

        driver.refresh()
        _wait_for_workspace(driver)
        _require(
            driver.find_element(By.ID, "progress").text == progress_after,
            "refresh lost answers",
        )
        checks.append("refresh-persistence")

        _quiesce_browser_for_restart(driver)
        _stop_server(server, server_thread)
        server = None
        server_thread = None
        server, server_thread, restarted_url = _start_server(
            store,
            truth_store=truth_store,
            truth_binding_store=truth_binding_store,
        )
        _navigate_to_restarted_workspace(driver, restarted_url)
        _require(
            driver.find_element(By.ID, "progress").text == progress_after,
            "restart lost answers",
        )
        checks.append("restart-persistence")

        acceptance_service = WorkspaceService(store)
        workspace, responses = store.load()
        node_by_id = {node.id: node for node in workspace.nodes}
        due_question = next(
            question
            for question in reversed(workspace.questions)
            if question.active
            and not node_by_id[question.node_id].archived
            and question.review_cadence_days is not None
            and question.id not in responses.values
            and any(
                contribution.true_points != 0 or contribution.false_points != 0
                for contribution in question.contributions
            )
        )
        due_contribution_definition = next(
            contribution
            for contribution in due_question.contributions
            if contribution.true_points != 0 or contribution.false_points != 0
        )
        due_value = "true" if due_contribution_definition.true_points != 0 else "false"
        due_contribution = (
            due_contribution_definition.true_points
            if due_value == "true"
            else due_contribution_definition.false_points
        )
        acceptance_service.set_response(
            question_id=due_question.id,
            value=due_value,
            expected_revision=responses.revision,
            reviewed_at="2000-01-01T00:00:00+00:00",
        )
        driver.refresh()
        _wait_for_workspace(driver)
        _click_by_id(driver, "app-mode-review")
        WebDriverWait(driver, 15).until(
            lambda current: int(current.find_element(By.ID, "review-due-count").text) > 0
        )
        _click_by_id(driver, "app-mode-answer")
        _require(
            "Freshness" in driver.find_element(By.ID, "score-review-summary").text,
            "score freshness did not render",
        )
        _require(
            "due" in driver.find_element(By.ID, "attribute-bars").text.casefold(),
            "due evidence state did not render in live measures",
        )
        checks.extend(("review-freshness", "review-due-evidence"))

        _click_by_id(driver, "app-mode-review")
        driver.find_element(By.ID, "start-review-combined").click()
        WebDriverWait(driver, 15).until(
            lambda current: current.find_element(By.ID, "active-review").is_displayed()
        )
        _require(
            "Combined" in driver.find_element(By.ID, "active-review-title").text,
            "combined review title did not render",
        )
        _require(
            "Queue" in driver.find_element(By.ID, "active-review-progress").text,
            "review queue progress did not render",
        )
        _assert_no_horizontal_overflow(driver, "active review desktop layout")
        first_review_question = driver.find_element(By.ID, "question-text").text
        _require(bool(first_review_question), "review queue did not render its first question")
        checks.extend(("review-session-start", "review-session-progress"))

        driver.find_element(By.ID, "answer-true").click()
        WebDriverWait(driver, 15).until(
            lambda current: current.find_element(By.ID, "review-feedback").text == "Changed"
        )
        _require(
            store.load()[1].events[-1].kind.value == "changed",
            "first browser review answer did not create changed",
        )
        checks.append("answer-changed")

        _click_by_id(driver, "previous-question")
        WebDriverWait(driver, 15).until(
            lambda current: (
                current.find_element(By.ID, "question-text").text == first_review_question
            )
        )
        driver.find_element(By.ID, "answer-true").click()
        WebDriverWait(driver, 15).until(
            lambda current: current.find_element(By.ID, "review-feedback").text == "Reaffirmed"
        )
        _require(
            store.load()[1].events[-1].kind.value == "reaffirmed",
            "repeated browser review answer did not create reaffirmed",
        )
        checks.append("answer-reaffirmed")

        second_review_question = driver.find_element(By.ID, "question-text").text
        _require(
            second_review_question != first_review_question,
            "review did not advance within the captured queue",
        )
        driver.find_element(By.ID, "answer-false").click()
        WebDriverWait(driver, 15).until(
            lambda current: current.find_element(By.ID, "review-feedback").text == "Changed"
        )
        _click_by_id(driver, "previous-question")
        WebDriverWait(driver, 15).until(
            lambda current: (
                current.find_element(By.ID, "question-text").text == second_review_question
            )
        )
        driver.find_element(By.ID, "answer-clear").click()
        WebDriverWait(driver, 15).until(
            lambda current: current.find_element(By.ID, "review-feedback").text == "Cleared"
        )
        _require(
            store.load()[1].events[-1].kind.value == "cleared",
            "browser review clear did not create cleared",
        )
        checks.append("answer-cleared")

        _click_by_id(driver, "previous-question")
        WebDriverWait(driver, 15).until(
            lambda current: (
                current.find_element(By.ID, "question-text").text == second_review_question
            )
        )
        WebDriverWait(driver, 15).until(
            lambda current: (
                len(
                    current.find_elements(
                        By.CSS_SELECTOR,
                        "#response-history [data-event-kind]",
                    )
                )
                >= 2
            )
        )
        history_kinds = tuple(
            item.get_attribute("data-event-kind")
            for item in driver.find_elements(
                By.CSS_SELECTOR,
                "#response-history [data-event-kind]",
            )
        )
        _require(
            history_kinds[:2] == ("cleared", "changed"),
            f"response history is not newest first: {history_kinds}",
        )
        _require(
            driver.find_element(By.ID, "session-changed-count").text == "2"
            and driver.find_element(By.ID, "session-reaffirmed-count").text == "1"
            and driver.find_element(By.ID, "session-cleared-count").text == "1",
            "review session event counters did not update",
        )
        _require(
            int(driver.find_element(By.ID, "session-remaining-count").text) > 0,
            "review no longer permits partial completion",
        )
        checks.append("response-history")

        driver.refresh()
        _wait_for_workspace(driver)
        _require(
            driver.find_element(By.ID, "active-review").is_displayed()
            and driver.find_element(By.ID, "session-reaffirmed-count").text == "1",
            "refresh lost the active review session or its events",
        )
        checks.append("review-persistence")

        _quiesce_browser_for_restart(driver)
        _stop_server(server, server_thread)
        server = None
        server_thread = None
        server, server_thread, restarted_url = _start_server(
            store,
            truth_store=truth_store,
            truth_binding_store=truth_binding_store,
        )
        _navigate_to_restarted_workspace(driver, restarted_url)
        _click_by_id(driver, "app-mode-review")
        _require(
            driver.find_element(By.ID, "active-review").is_displayed()
            and driver.find_element(By.ID, "session-cleared-count").text == "1",
            "server restart lost the active review session or its events",
        )
        checks.append("review-restart-persistence")

        _require(
            int(driver.find_element(By.ID, "session-remaining-count").text) > 0,
            "review fixture unexpectedly became complete",
        )
        driver.find_element(By.ID, "complete-review").click()
        WebDriverWait(driver, 15).until(
            lambda current: not current.find_element(By.ID, "active-review").is_displayed()
        )
        _require(
            "Completed" in driver.find_element(By.ID, "review-completion-summary").text
            and bool(
                driver.find_elements(
                    By.CSS_SELECTOR,
                    "#recent-review-sessions [data-session-status='completed']",
                )
            ),
            "partial review completion summary did not render",
        )
        checks.append("review-session-complete")

        driver.find_element(By.ID, "start-review-combined").click()
        WebDriverWait(driver, 15).until(
            lambda current: current.find_element(By.ID, "active-review").is_displayed()
        )
        driver.find_element(By.ID, "answer-true").click()
        WebDriverWait(driver, 15).until(
            lambda current: current.find_element(By.ID, "review-feedback").text == "Changed"
        )
        event_count_before_abandon = len(store.load()[1].events)
        driver.find_element(By.ID, "abandon-review").click()
        WebDriverWait(driver, 15).until(
            lambda current: not current.find_element(By.ID, "active-review").is_displayed()
        )
        _require(
            "Abandoned" in driver.find_element(By.ID, "review-completion-summary").text
            and len(store.load()[1].events) == event_count_before_abandon,
            "abandonment did not preserve prior response events",
        )
        checks.append("review-session-abandon")

        _click_by_id(driver, "app-mode-answer")
        project_title = "Acceptance Project"
        _open_form(driver, "project-form")
        driver.find_element(By.ID, "project-title").send_keys(project_title)
        _submit_form(driver, "project-form")
        WebDriverWait(driver, 15).until(
            lambda current: project_title in current.find_element(By.ID, "hierarchy").text
        )

        category_title = "Acceptance Category"
        _open_form(driver, "category-form")
        Select(driver.find_element(By.ID, "category-parent")).select_by_visible_text(project_title)
        driver.find_element(By.ID, "category-title").send_keys(category_title)
        _submit_form(driver, "category-form")
        WebDriverWait(driver, 15).until(
            lambda current: category_title in current.find_element(By.ID, "hierarchy").text
        )

        attribute_title = "Acceptance Confidence"
        _open_form(driver, "attribute-form")
        driver.find_element(By.ID, "attribute-title").send_keys(attribute_title)
        driver.find_element(By.ID, "attribute-concept").send_keys("confidence")
        driver.find_element(By.ID, "attribute-group").clear()
        driver.find_element(By.ID, "attribute-group").send_keys("Acceptance")
        Select(driver.find_element(By.ID, "attribute-scope")).select_by_value("project")
        Select(driver.find_element(By.ID, "attribute-class")).select_by_value("project_health")
        driver.find_element(By.ID, "attribute-low-label").clear()
        driver.find_element(By.ID, "attribute-low-label").send_keys("limited acceptance confidence")
        driver.find_element(By.ID, "attribute-high-label").clear()
        driver.find_element(By.ID, "attribute-high-label").send_keys("strong acceptance confidence")
        _submit_form(driver, "attribute-form")
        WebDriverWait(driver, 15).until(
            partial(
                _select_has_option,
                select_id="question-attribute",
                option_text=attribute_title,
            )
        )

        _open_form(driver, "question-form")
        Select(driver.find_element(By.ID, "question-node")).select_by_visible_text(category_title)
        WebDriverWait(driver, 15).until(
            partial(
                _select_has_scoped_options,
                select_id="question-attribute",
                required_value="acceptance_confidence",
                excluded_value="personal_agency_capacity",
            )
        )
        measure_options = set(_select_option_values(driver, select_id="question-attribute"))
        _require(
            "personal_agency_capacity" not in measure_options,
            "project question authoring exposed a personal measure",
        )
        Select(driver.find_element(By.ID, "question-attribute")).select_by_visible_text(
            attribute_title
        )
        Select(driver.find_element(By.ID, "question-temporal-class")).select_by_value(
            "current_state"
        )
        driver.find_element(By.ID, "question-cadence").send_keys("14")
        driver.find_element(By.ID, "custom-question-text").send_keys(
            "The next acceptance step is explainable."
        )
        driver.find_element(By.ID, "question-rationale").send_keys(
            "Directly measures whether the acceptance state can be explained."
        )
        driver.find_element(By.ID, "true-explanation").send_keys(
            "The next acceptance step is currently explainable."
        )
        driver.find_element(By.ID, "false-explanation").send_keys(
            "The next acceptance step is not yet explainable."
        )
        _submit_form(driver, "question-form")
        WebDriverWait(driver, 15).until(
            partial(
                _element_value_is,
                element_id="custom-question-text",
                value="",
            )
        )
        driver.refresh()
        _wait_for_workspace(driver)

        _click_tree_button(driver, category_title)
        WebDriverWait(driver, 15).until(
            lambda current: current.find_element(By.ID, "scope-title").text == category_title
        )
        _require(
            "next acceptance step" in driver.find_element(By.ID, "question-text").text.casefold(),
            "custom question did not render in its category",
        )
        _require(
            "project · current state · review about every 14 days"
            in driver.find_element(By.ID, "question-semantics").text.casefold(),
            "custom question scope, time, and cadence did not render",
        )
        custom_progress_before = driver.find_element(By.ID, "progress").text
        driver.find_element(By.ID, "answer-true").click()
        WebDriverWait(driver, 15).until(partial(_progress_changed, previous=custom_progress_before))
        _require(
            attribute_title in driver.find_element(By.ID, "attribute-bars").text,
            "custom question did not update its scoped measure",
        )
        checks.extend(
            (
                "project-template",
                "category-authoring",
                "attribute-authoring",
                "question-authoring",
                "scope-filtered-authoring",
            )
        )

        _click_tree_button(driver, HUMAN_PROFILE_TITLE)
        WebDriverWait(driver, 15).until(
            lambda current: current.find_element(By.ID, "scope-title").text == HUMAN_PROFILE_TITLE
        )
        WebDriverWait(driver, 15).until(
            lambda current: bool(current.find_elements(By.CSS_SELECTOR, "#radar svg.radar"))
        )

        driver.find_element(By.ID, "save-snapshot").click()
        WebDriverWait(driver, 15).until(
            lambda current: (
                len(current.find_elements(By.CSS_SELECTOR, "#snapshot-select option")) > 1
            )
        )
        _open_closest_details(driver, "snapshot-select")
        Select(driver.find_element(By.ID, "snapshot-select")).select_by_index(1)
        first_question = driver.find_element(By.ID, "question-text").text
        driver.find_element(By.ID, "answer-false").click()
        WebDriverWait(driver, 15).until(
            lambda current: current.find_element(By.ID, "question-text").text != first_question
        )
        driver.find_element(By.ID, "compare-snapshot").click()
        WebDriverWait(driver, 15).until(
            lambda current: "Score" in current.find_element(By.ID, "snapshot-comparison").text
        )
        _require(
            "Personal Curiosity Tendency" in driver.find_element(By.ID, "snapshot-comparison").text,
            "snapshot comparison did not identify the changed scoped measure",
        )
        checks.extend(("snapshot-history", "snapshot-comparison"))

        driver.find_element(By.ID, "export-json").click()
        json_download = _wait_for_download(downloads, ".json")
        driver.find_element(By.ID, "export-html").click()
        html_download = _wait_for_download(downloads, ".html")
        json_document = json.loads(json_download.read_text(encoding="utf-8"))
        html_text = html_download.read_text(encoding="utf-8")
        _require(json_document.get("concept_groups"), "JSON scorecard lacks concept groups")
        _require(json_document.get("insights"), "JSON scorecard lacks meaning insights")
        exported_attributes = json_document.get("attributes", [])
        _require(
            any(item.get("source_breakdown") for item in exported_attributes),
            "JSON scorecard lacks source breakdown data",
        )
        exported_evidence = [
            evidence for item in exported_attributes for evidence in item.get("evidence", [])
        ]
        _require(
            any(
                evidence.get("rationale")
                and evidence.get("subject_scope")
                and evidence.get("temporal_class")
                and "minimum" in evidence
                and "maximum" in evidence
                and "impact" in evidence
                for evidence in exported_evidence
            ),
            "JSON scorecard lacks semantic evidence metadata",
        )
        exported_review = json_document.get("summary", {}).get("review", {})
        _require(
            exported_review.get("due_count", 0) > 0 and "freshness" in exported_review,
            "JSON scorecard lacks the scoped review summary",
        )
        due_attribute = next(
            item
            for item in exported_attributes
            if item.get("attribute_id") == due_contribution_definition.attribute_id
        )
        due_export = next(
            evidence
            for evidence in due_attribute.get("evidence", [])
            if evidence.get("question_id") == due_question.id
        )
        _require(
            due_export.get("review_status") == "due"
            and due_export.get("contribution") == due_contribution,
            "due evidence was removed from scoring or lost its review state",
        )
        _require(
            any(
                evidence.get("latest_event_kind")
                and evidence.get("last_reviewed_at")
                and evidence.get("session_id")
                for evidence in exported_evidence
            ),
            "JSON scorecard lacks event-linked review evidence",
        )
        _require("<svg" in html_text, "HTML scorecard does not contain an SVG graph")
        _require("Meaning summary" in html_text, "HTML scorecard lacks meaning summary")
        _require("Source breakdown" in html_text, "HTML scorecard lacks source breakdown")
        _require(
            "Full technical evidence ledger" in html_text,
            "HTML scorecard lacks technical evidence ledger",
        )
        for expected_review_text in (
            "Review freshness and evidence state",
            "Recently changed or reaffirmed evidence",
            "Review status",
            "Last reviewed",
            "Due date",
            "Latest event",
            "Session",
            "Freshness describes scheduled review recency, not truth or accuracy.",
        ):
            _require(
                expected_review_text in html_text,
                f"HTML scorecard lacks review content: {expected_review_text}",
            )
        _require(
            html_text.index("Meaning summary")
            < html_text.index("Review freshness and evidence state")
            < html_text.index("Scoped measures")
            < html_text.index("Recently changed or reaffirmed evidence")
            < html_text.index("Full technical evidence ledger"),
            "HTML scorecard review sections are not in the required narrative order",
        )
        _require(
            "<script" not in html_text.casefold(),
            "HTML scorecard unexpectedly contains scripts",
        )
        checks.extend(
            (
                "json-download",
                "html-download",
                "semantic-evidence-export",
                "json-review-export",
                "html-review-export",
            )
        )

        _click_by_id(driver, "app-mode-follow-through")
        follow_title, _follow_record_id = _run_follow_through_acceptance(
            driver, store, downloads, checks
        )
        _click_by_id(driver, "app-mode-history")
        lifecycle_title = _run_lifecycle_acceptance(driver, store, downloads, checks)
        _run_pack_acceptance(driver, store, downloads, checks, artifacts=artifacts)
        studio_question_id, _studio_follow_title = _run_studio_acceptance(
            driver,
            store,
            downloads,
            checks,
            diagnostics,
        )
        studio_desktop_path = artifacts / "studio-desktop.png"
        driver.save_screenshot(str(studio_desktop_path))
        screenshots.append(str(studio_desktop_path))
        truth_evidence = run_truth_browser_acceptance(
            driver,
            truth_store=truth_store,
            binding_store=truth_binding_store,
            repository=truth_repository,
            original_gitignore=original_truth_gitignore,
            artifacts=artifacts,
            checks=checks,
        )
        _assert_no_horizontal_overflow(driver, "Truth ledger desktop layout")
        checks.append("truth-desktop-layout")
        truth_desktop_path = artifacts / "truth-ledger-desktop.png"
        driver.save_screenshot(str(truth_desktop_path))
        screenshots.append(str(truth_desktop_path))
        _quiesce_browser_for_restart(driver)
        _stop_server(server, server_thread)
        server = None
        server_thread = None
        server, server_thread, restarted_url = _start_server(
            store,
            truth_store=truth_store,
            truth_binding_store=truth_binding_store,
        )
        _navigate_to_restarted_workspace(driver, restarted_url)
        _click_by_id(driver, "app-mode-history")
        WebDriverWait(driver, 15).until(
            lambda current: (
                "user-diverged"
                in current.find_element(By.ID, "installed-pack-status").text.casefold()
            )
        )
        checks.append("pack-restart-persistence")
        lifecycle_entity_type = driver.find_element(By.ID, "search-entity-type")
        driver.execute_script("arguments[0].value = 'node';", lifecycle_entity_type)
        lifecycle_search = driver.find_element(By.ID, "workspace-search")
        lifecycle_search.send_keys(lifecycle_title)
        WebDriverWait(driver, 15).until(
            lambda current: lifecycle_title in current.find_element(By.ID, "search-results").text
        )
        checks.append("lifecycle-restart-persistence")
        _click_by_id(driver, "app-mode-follow-through")
        follow_search = driver.find_element(By.ID, "follow-through-search")
        follow_search.send_keys(follow_title)
        WebDriverWait(driver, 15).until(
            lambda current: follow_title in current.find_element(By.ID, "follow-through-list").text
        )
        checks.append("follow-restart-persistence")
        _click_by_id(driver, "app-mode-studio")
        _click_by_id(driver, "studio-tab-questions")
        studio_search = driver.find_element(By.ID, "studio-search")
        studio_search.send_keys(studio_question_id)
        WebDriverWait(driver, 15).until(
            lambda current: bool(
                current.find_elements(
                    By.CSS_SELECTOR,
                    "#studio-search-results "
                    f"button[data-entity-type='question'][data-entity-id='{studio_question_id}']",
                )
            )
        )
        restarted_workspace, _restarted_responses = store.load()
        _require(
            {"studio_acceptance_domain", "studio_collision_category_2"}
            <= {item.id for item in restarted_workspace.nodes}
            and "studio_acceptance_signal" in {item.id for item in restarted_workspace.attributes}
            and studio_question_id in {item.id for item in restarted_workspace.questions},
            "refresh/server restart did not preserve the exact generated IDs",
        )
        checks.extend(("studio-restart-persistence", "studio-generated-id-persistence"))
        verify_truth_restart(
            driver,
            expected_pending=truth_evidence["pending_proposals"],
            minimum_history_events=truth_evidence["history_events"],
            checks=checks,
        )
        _click_by_id(driver, "app-mode-studio")
        WebDriverWait(driver, 15).until(
            lambda current: current.find_element(By.ID, "studio-workspace").is_displayed()
        )
        _require(
            studio_question_id
            in json.dumps(
                WorkspaceService(store).scorecard(node_id="studio_acceptance_category_two")
            ),
            "truth ledger integration changed existing Studio behavior",
        )
        checks.append("truth-workspace-compatibility")

        _set_viewport_size(driver, width=390, height=844)
        _navigate_to_restarted_workspace(driver, restarted_url)
        _assert_no_horizontal_overflow(driver, "mobile layout")
        mobile_path = artifacts / "mobile.png"
        driver.save_screenshot(str(mobile_path))
        screenshots.append(str(mobile_path))
        _click_by_id(driver, "app-mode-studio")
        WebDriverWait(driver, 15).until(
            lambda current: current.find_element(By.ID, "studio-workspace").is_displayed()
        )
        _assert_no_horizontal_overflow(driver, "Studio mobile layout")
        for tab in ("structure", "measures", "questions", "quality", "setup", "reuse"):
            _click_by_id(driver, f"studio-tab-{tab}")
            tab_state = cast(
                dict[str, object],
                driver.execute_script(
                    """
                    const expected = arguments[0];
                    const panels = [...document.querySelectorAll('[data-studio-tab-panel]')];
                    const active = panels.filter(panel => !panel.hidden);
                    const inactive = panels.filter(panel => panel.hidden);
                    return {
                      active: active.map(panel => panel.dataset.studioTabPanel),
                      rectangles: inactive.reduce(
                        (count, panel) => count + panel.getClientRects().length, 0
                      ),
                      enabled: inactive.reduce(
                        (count, panel) => count + [...panel.querySelectorAll(
                          'button, input, select, textarea'
                        )].filter(control => !control.disabled).length, 0
                      ),
                      expected,
                    };
                    """,
                    tab,
                ),
            )
            _require(
                tab_state.get("active") == [tab]
                and tab_state.get("rectangles") == 0
                and tab_state.get("enabled") == 0,
                f"mobile Studio tab {tab} did not isolate its panel: {tab_state}",
            )
            _assert_no_horizontal_overflow(driver, f"Studio mobile {tab} tab")
        checks.append("studio-tab-mobile-isolation")
        studio_mobile_path = artifacts / "studio-mobile.png"
        driver.save_screenshot(str(studio_mobile_path))
        screenshots.append(str(studio_mobile_path))
        checks.extend(("mobile-layout", "follow-mobile-layout", "studio-mobile-layout"))
        _click_by_id(driver, "app-mode-ledger")
        WebDriverWait(driver, 15).until(
            lambda current: current.find_element(By.ID, "truth-ledger").is_displayed()
        )
        _assert_no_horizontal_overflow(driver, "Truth ledger mobile layout")
        truth_mobile_path = artifacts / "truth-ledger-mobile.png"
        driver.save_screenshot(str(truth_mobile_path))
        screenshots.append(str(truth_mobile_path))
        checks.append("truth-mobile-layout")

        driver.find_element(By.TAG_NAME, "body").send_keys(Keys.TAB)
        focused_tag = str(driver.execute_script("return document.activeElement.tagName;"))
        _require(
            focused_tag in {"BUTTON", "INPUT", "SELECT", "SUMMARY"},
            "keyboard focus is not on an interactive control",
        )
        _require(
            _has_visible_focus_indicator(driver),
            "keyboard focus does not have a visible indicator",
        )
        checks.extend(
            (
                "keyboard-focus",
                "follow-keyboard-focus",
                "studio-keyboard-focus",
                "truth-keyboard-focus",
            )
        )

        browser_entries = driver.get_log("browser")  # type: ignore[no-untyped-call]
        console_errors = extract_severe_console_errors(browser_entries)
        performance_entries = driver.get_log("performance")  # type: ignore[no-untyped-call]
        request_urls = extract_network_request_urls(performance_entries)
        external_requests = external_request_urls(
            request_urls,
            allowed_hosts={"127.0.0.1", "localhost"},
        )
        _require(
            not console_errors,
            "browser console contains severe errors: " + "; ".join(console_errors),
        )
        _require(
            not external_requests,
            "browser made external HTTP requests: " + "; ".join(external_requests),
        )
        checks.extend(
            (
                "console-clean",
                "no-external-requests",
                "follow-console-clean",
                "follow-no-external-requests",
                "studio-console-clean",
                "studio-no-external-requests",
                "truth-console-clean",
                "truth-no-external-requests",
            )
        )
        missing_review_checks = [check for check in REVIEW_ACCEPTANCE_CHECKS if check not in checks]
        _require(
            not missing_review_checks,
            "rendered review acceptance omitted checks: " + ", ".join(missing_review_checks),
        )
        missing_lifecycle_checks = [
            check for check in LIFECYCLE_ACCEPTANCE_CHECKS if check not in checks
        ]
        _require(
            not missing_lifecycle_checks,
            "rendered lifecycle acceptance omitted checks: " + ", ".join(missing_lifecycle_checks),
        )
        missing_pack_checks = [check for check in PACK_ACCEPTANCE_CHECKS if check not in checks]
        _require(
            not missing_pack_checks,
            "rendered pack acceptance omitted checks: " + ", ".join(missing_pack_checks),
        )
        missing_follow_through_checks = [
            check for check in FOLLOW_THROUGH_ACCEPTANCE_CHECKS if check not in checks
        ]
        _require(
            not missing_follow_through_checks,
            "rendered follow-through acceptance omitted checks: "
            + ", ".join(missing_follow_through_checks),
        )
        missing_studio_checks = [check for check in STUDIO_ACCEPTANCE_CHECKS if check not in checks]
        _require(
            not missing_studio_checks,
            "rendered Studio acceptance omitted checks: " + ", ".join(missing_studio_checks),
        )
        missing_truth_checks = [check for check in TRUTH_ACCEPTANCE_CHECKS if check not in checks]
        _require(
            not missing_truth_checks,
            "rendered Truth Ledger acceptance omitted checks: " + ", ".join(missing_truth_checks),
        )

        report = RenderedAcceptanceReport(
            status="pass",
            browser_name=str(driver.capabilities.get("browserName", "MicrosoftEdge")),
            browser_version=str(driver.capabilities.get("browserVersion", "unknown")),
            headless=headless,
            checks=tuple(checks),
            screenshots=tuple(screenshots),
            downloads=tuple(str(path) for path in sorted(downloads.iterdir()) if path.is_file()),
            request_urls=request_urls,
            console_errors=console_errors,
            external_requests=external_requests,
            artifacts_directory=str(artifacts),
        )
        _write_report(artifacts / "rendered-acceptance.json", report.to_dict())
        return report
    except Exception as exc:
        if driver is not None:
            try:
                browser_entries = driver.get_log("browser")  # type: ignore[no-untyped-call]
                console_errors = extract_severe_console_errors(browser_entries)
            except Exception:
                pass
            try:
                performance_entries = driver.get_log(  # type: ignore[no-untyped-call]
                    "performance"
                )
                request_urls = extract_network_request_urls(performance_entries)
                external_requests = external_request_urls(
                    request_urls,
                    allowed_hosts={"127.0.0.1", "localhost"},
                )
            except Exception:
                pass
            try:
                diagnostics.update(
                    current_url=str(driver.current_url),
                    document_ready_state=str(
                        driver.execute_script("return document.readyState || 'unknown';")
                    ),
                    visible_application_mode=str(
                        driver.execute_script(
                            """
                            const selected = document.querySelector(
                              "button[id^='app-mode-'][aria-current='true']"
                            );
                            return selected ? selected.id : 'unknown';
                            """
                        )
                    ),
                    active_studio_tab=str(
                        driver.execute_script(
                            """
                            const selected = document.querySelector(
                              "button[id^='studio-tab-'][aria-selected='true']"
                            );
                            return selected ? selected.id : 'none';
                            """
                        )
                    ),
                    preview_request_state=str(
                        driver.execute_script(
                            """
                            const preview = document.getElementById('studio-preview');
                            return preview ? (preview.dataset.requestState || 'unset') : 'absent';
                            """
                        )
                    ),
                    apply_enabled=bool(
                        driver.execute_script(
                            """
                            const apply = document.getElementById('studio-preview-apply');
                            return Boolean(apply && !apply.disabled);
                            """
                        )
                    ),
                    browser_session_live=bool(driver.session_id),
                    edge_process_live=True,
                    actual_stable_ids=cast(
                        list[str],
                        driver.execute_script(
                            """
                            return [...document.querySelectorAll(
                              '#studio-bulk-list input[type="checkbox"]'
                            )].map((element) => element.value).sort();
                            """
                        ),
                    ),
                )
            except Exception:
                diagnostics["browser_session_live"] = False
                diagnostics["edge_process_live"] = False
        diagnostics["server_live"] = bool(server_thread and server_thread.is_alive())
        failure_payload = _failure_report_payload(
            error=exc,
            checks=checks,
            artifacts=artifacts,
            request_urls=request_urls,
            console_errors=console_errors,
            external_requests=external_requests,
            diagnostic_context=diagnostics,
        )
        if driver is not None:
            failure_screenshot = artifacts / "failure.png"
            try:
                driver.save_screenshot(str(failure_screenshot))
                failure_payload["failure_screenshot"] = str(failure_screenshot)
            except Exception:
                pass
        _write_report(artifacts / "rendered-acceptance.json", failure_payload)
        if isinstance(exc, RenderedAcceptanceError):
            raise
        raise RenderedAcceptanceError(str(exc)) from exc
    finally:
        _close_runtime(driver, server, server_thread)
