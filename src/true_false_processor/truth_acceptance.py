from __future__ import annotations

import json
import subprocess
import zipfile
from pathlib import Path
from typing import Any, cast

import yaml

from .truth_agent import get_effective_truths
from .truth_backup import create_truth_backup, inspect_truth_backup, restore_truth_backup
from .truth_bindings import TruthBinding, TruthBindingStore
from .truth_models import RepositoryIdentity
from .truth_projection import (
    parse_truth_projection_yaml,
    render_truth_projection_json,
    render_truth_projection_markdown,
    render_truth_projection_yaml,
)
from .truth_service import TruthService
from .truth_store import TruthLedgerStore
from .truth_validation import MAX_TRUTH_DOCUMENT_BYTES

TRUTH_ACCEPTANCE_CHECKS = (
    "truth-explicit-init",
    "truth-empty-context",
    "truth-scope-hierarchy",
    "truth-scope-edit-action",
    "truth-scope-reparent-action",
    "truth-scope-archive-action",
    "truth-repository-binding",
    "truth-definition-authoring",
    "truth-definition-edit-action",
    "truth-definition-archive-action",
    "truth-affirmative-identity",
    "truth-context-not-opposite",
    "truth-owner-assignments",
    "truth-owner-confirmed-action",
    "truth-branch-focus",
    "truth-false-unset-distinction",
    "truth-assignment-true-action",
    "truth-assignment-false-action",
    "truth-assignment-unset-action",
    "truth-change-control-action",
    "truth-broad-specific-resolution",
    "truth-true-only-projection",
    "truth-projection-revision-hash",
    "truth-git-unstaged",
    "truth-no-gitignore-mutation",
    "truth-external-proposal",
    "truth-external-create-assign-action",
    "truth-external-scope-move-action",
    "truth-external-combined-edit-action",
    "truth-withdrawal-false-action",
    "truth-withdrawal-unset-action",
    "truth-withdrawal-archive-action",
    "truth-withdrawal-reject-action",
    "truth-stale-proposal-action",
    "truth-superseded-proposal-action",
    "truth-rejection-rematerialization-action",
    "truth-working-copy-block-action",
    "truth-stale-operation-preview-action",
    "truth-stale-rejection-preserves-edit-action",
    "truth-exact-rejection-action",
    "truth-discard-rematerialization-action",
    "truth-scope-qualified-impact-action",
    "truth-local-repository-replacement-action",
    "truth-durable-stale-restart-action",
    "truth-owner-external-rejection",
    "truth-editable-proposal-acceptance",
    "truth-reaffirm",
    "truth-reaffirm-action",
    "truth-revert",
    "truth-projection-rejections",
    "truth-offline-edit-reconciliation",
    "truth-startup-offline-action",
    "truth-missing-rematerialization",
    "truth-self-write-detection",
    "truth-multi-format-agent-output",
    "truth-backup-restore",
    "truth-restart-persistence",
    "truth-workspace-compatibility",
    "truth-repository-rebinding-action",
    "truth-linked-worktree-exclusion-action",
    "truth-desktop-layout",
    "truth-mobile-layout",
    "truth-keyboard-focus",
    "truth-console-clean",
    "truth-no-external-requests",
    "truth-plan-batch-review-action",
    "truth-plan-mobile-review-action",
    "truth-plan-cancel-wrong-phrase-action",
    "truth-plan-single-owner-commit-action",
    "truth-plan-atomic-projection-action",
    "truth-plan-restart-readback",
)


def initialize_disposable_truth_repository(directory: Path) -> tuple[Path, bytes]:
    repository = directory / "truth-repository"
    repository.mkdir(parents=True)
    subprocess.run(
        ["git", "init", "-b", "feat/snake", str(repository)],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "-C", str(repository), "config", "user.name", "Rendered Acceptance"],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "-C", str(repository), "config", "user.email", "acceptance.invalid"],
        check=True,
        capture_output=True,
        text=True,
    )
    (repository / "README.md").write_text("# Synthetic acceptance repository\n", encoding="utf-8")
    subprocess.run(
        ["git", "-C", str(repository), "add", "README.md"],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "-C", str(repository), "commit", "-m", "test: initialize fixture"],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        [
            "git",
            "-C",
            str(repository),
            "remote",
            "add",
            "origin",
            "https://github.com/Synthetic/Arcade.git",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    gitignore = repository / ".gitignore"
    gitignore.write_text(
        "# Deliberately does not list the generated projection.\n", encoding="utf-8"
    )
    return repository, gitignore.read_bytes()


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _field(driver: Any, element_id: str, value: str) -> None:
    from selenium.webdriver.common.by import By

    node = driver.find_element(By.ID, element_id)
    node.clear()
    node.send_keys(value)


def _select(driver: Any, element_id: str, value: str) -> None:
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import Select

    Select(driver.find_element(By.ID, element_id)).select_by_value(value)


def _activate_visible(element: Any) -> None:
    from selenium.webdriver.common.keys import Keys

    element.send_keys(Keys.SPACE)


def _open_form_details(driver: Any, form_id: str) -> None:
    from selenium.webdriver.common.by import By

    form = driver.find_element(By.ID, form_id)
    details = form.find_element(By.XPATH, "ancestor::details")
    if not details.get_attribute("open"):
        _activate_visible(details.find_element(By.TAG_NAME, "summary"))


def _apply_visible(driver: Any, truth_store: TruthLedgerStore) -> None:
    from selenium.webdriver.common.action_chains import ActionChains
    from selenium.webdriver.common.by import By
    from selenium.webdriver.common.keys import Keys
    from selenium.webdriver.support.ui import WebDriverWait

    before = truth_store.load().revision
    apply_button = driver.find_element(By.ID, "truth-apply")
    WebDriverWait(driver, 15).until(
        lambda _current: apply_button.is_displayed() and apply_button.is_enabled()
    )
    ActionChains(driver).scroll_to_element(apply_button).scroll_by_amount(0, -160).perform()
    apply_button.send_keys(Keys.ENTER)

    def ready(current: Any) -> bool:
        dialog = current.find_element(By.ID, "truth-owner-dialog")
        return bool(dialog.get_attribute("open")) or truth_store.load().revision > before

    WebDriverWait(driver, 15).until(ready)
    dialog = driver.find_element(By.ID, "truth-owner-dialog")
    if dialog.get_attribute("open"):
        phrase = driver.find_element(By.ID, "truth-owner-phrase").text
        _field(driver, "truth-owner-input", phrase)
        _activate_visible(driver.find_element(By.ID, "truth-owner-submit"))
    WebDriverWait(driver, 15).until(lambda _current: truth_store.load().revision > before)
    WebDriverWait(driver, 15).until(
        lambda current: current.find_element(By.ID, "truth-status").text.startswith(
            "Canonical ledger revision"
        )
    )
    WebDriverWait(driver, 15).until(
        lambda current: not current.find_element(By.ID, "truth-apply").is_enabled()
    )


def _require_visible_preview(driver: Any) -> None:
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait

    WebDriverWait(driver, 15).until(
        lambda current: current.find_element(By.ID, "truth-apply").is_enabled()
    )
    _require(
        "exact change" in driver.find_element(By.ID, "truth-preview").text.casefold(),
        "visible plain-language truth preview was unavailable",
    )
    technical_node = driver.find_element(By.ID, "truth-preview-technical")
    details = technical_node.find_element(By.XPATH, "ancestor::details")
    if not details.get_attribute("open"):
        _activate_visible(details.find_element(By.TAG_NAME, "summary"))
    technical = technical_node.text
    _require(
        "fingerprint" in technical and "expected_revision" in technical,
        "visible technical truth preview was unavailable",
    )


def _create_scope(
    driver: Any,
    truth_store: TruthLedgerStore,
    *,
    scope_id: str,
    kind: str,
    parent_id: str,
    title: str,
    ref: str = "",
) -> None:
    from selenium.webdriver.common.by import By

    _open_form_details(driver, "truth-scope-form")
    _field(driver, "truth-scope-id", scope_id)
    _select(driver, "truth-scope-kind", kind)
    _select(driver, "truth-scope-parent", parent_id)
    _field(driver, "truth-scope-title", title)
    _field(driver, "truth-scope-ref", ref)
    _activate_visible(
        driver.find_element(By.CSS_SELECTOR, "#truth-scope-form button[type='submit']")
    )
    _require_visible_preview(driver)
    _apply_visible(driver, truth_store)


def _create_truth(
    driver: Any,
    truth_store: TruthLedgerStore,
    *,
    truth_id: str,
    statement: str,
    context: str,
    domain: str,
    control: str,
) -> None:
    from selenium.webdriver.common.by import By

    _open_form_details(driver, "truth-definition-form")
    _field(driver, "truth-id", truth_id)
    _field(driver, "truth-statement", statement)
    _field(driver, "truth-context", context)
    _field(driver, "truth-domain", domain)
    _select(driver, "truth-default-control", control)
    _activate_visible(
        driver.find_element(By.CSS_SELECTOR, "#truth-definition-form button[type='submit']")
    )
    _require_visible_preview(driver)
    _apply_visible(driver, truth_store)


def _assign_visible(
    driver: Any,
    truth_store: TruthLedgerStore,
    *,
    truth_id: str,
    scope_id: str,
    value: str,
) -> None:
    from selenium.webdriver.common.by import By

    _select(driver, "truth-assignment-truth", truth_id)
    _select(driver, "truth-assignment-scope", scope_id)
    _activate_visible(
        driver.find_element(By.CSS_SELECTOR, f"input[name='truth-value'][value='{value}']")
    )
    _activate_visible(
        driver.find_element(By.CSS_SELECTOR, "#truth-assignment-form button[type='submit']")
    )
    _require_visible_preview(driver)
    _apply_visible(driver, truth_store)


def _maintain_scope_visible(
    driver: Any,
    truth_store: TruthLedgerStore,
    *,
    scope_id: str,
    title: str | None = None,
    order: int | None = None,
    parent_id: str | None = None,
) -> None:
    from selenium.webdriver.common.by import By

    _select(driver, "truth-selected-scope", scope_id)
    if title is not None:
        _field(driver, "truth-selected-scope-title", title)
    if order is not None:
        _field(driver, "truth-selected-scope-order", str(order))
    if parent_id is not None:
        _select(driver, "truth-selected-scope-parent", parent_id)
    apply_button = driver.find_element(By.ID, "truth-apply")
    _require(not apply_button.is_enabled(), "scope Apply was enabled before preview")
    _activate_visible(
        driver.find_element(By.CSS_SELECTOR, "#truth-scope-maintenance-form button[type='submit']")
    )
    _require_visible_preview(driver)
    _apply_visible(driver, truth_store)


def _archive_scope_visible(driver: Any, truth_store: TruthLedgerStore, *, scope_id: str) -> None:
    from selenium.webdriver.common.by import By

    _select(driver, "truth-selected-scope", scope_id)
    _require(
        not driver.find_element(By.ID, "truth-apply").is_enabled(),
        "scope archive Apply was enabled before preview",
    )
    _activate_visible(driver.find_element(By.ID, "truth-scope-archive"))
    _require_visible_preview(driver)
    _apply_visible(driver, truth_store)


def _maintain_truth_visible(
    driver: Any,
    truth_store: TruthLedgerStore,
    *,
    truth_id: str,
    statement: str,
    context: str,
    domain: str,
    order: int,
    control: str,
) -> None:
    from selenium.webdriver.common.by import By

    _select(driver, "truth-selected-definition", truth_id)
    _field(driver, "truth-selected-statement", statement)
    _field(driver, "truth-selected-context", context)
    _field(driver, "truth-selected-domain", domain)
    _field(driver, "truth-selected-order", str(order))
    _select(driver, "truth-selected-default-control", control)
    _require(
        not driver.find_element(By.ID, "truth-apply").is_enabled(),
        "truth edit Apply was enabled before preview",
    )
    _activate_visible(
        driver.find_element(
            By.CSS_SELECTOR, "#truth-definition-maintenance-form button[type='submit']"
        )
    )
    _require_visible_preview(driver)
    _apply_visible(driver, truth_store)


def _archive_truth_visible(driver: Any, truth_store: TruthLedgerStore, *, truth_id: str) -> None:
    from selenium.webdriver.common.by import By

    _select(driver, "truth-selected-definition", truth_id)
    _require(
        not driver.find_element(By.ID, "truth-apply").is_enabled(),
        "truth archive Apply was enabled before preview",
    )
    _activate_visible(driver.find_element(By.ID, "truth-definition-archive"))
    _require_visible_preview(driver)
    _apply_visible(driver, truth_store)


def _sync_visible(driver: Any) -> None:
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait

    _activate_visible(driver.find_element(By.ID, "truth-sync"))
    WebDriverWait(driver, 15).until(
        lambda current: current.find_element(By.ID, "truth-status").text.startswith(
            "Reconciliation complete."
        )
    )


def _accept_visible_proposal(
    driver: Any,
    truth_store: TruthLedgerStore,
    *,
    withdrawal_choice: str | None = None,
    expected_review: str | None = None,
) -> None:
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import Select, WebDriverWait

    card = driver.find_element(By.CSS_SELECTOR, "#truth-proposals .truth-proposal")
    accept = card.find_element(By.CSS_SELECTOR, "button:not(.secondary)")
    if withdrawal_choice is not None:
        select = Select(card.find_element(By.TAG_NAME, "select"))
        _require(
            select.first_selected_option.get_attribute("value") == "", "withdrawal preselected"
        )
        _require(not accept.is_enabled(), "withdrawal Accept enabled before exact preview")
        select.select_by_value(withdrawal_choice)
        WebDriverWait(driver, 15).until(lambda _current: accept.is_enabled())
        selected = card.find_element(By.CSS_SELECTOR, ".truth-selected-plan").text
        _require(
            f"Selected {withdrawal_choice}." in selected and "fingerprint" in selected,
            "selected withdrawal plan was not visibly exact",
        )
    details = card.find_element(By.TAG_NAME, "details")
    if not details.get_attribute("open"):
        _activate_visible(details.find_element(By.TAG_NAME, "summary"))
    _require(
        "projection_hash" in details.text and "plan" in details.text, "proposal details missing"
    )
    before = truth_store.load().revision
    WebDriverWait(driver, 15).until(lambda _current: accept.is_displayed() and accept.is_enabled())
    accept.click()

    def ready(current: Any) -> bool:
        return bool(current.find_element(By.ID, "truth-owner-dialog").get_attribute("open")) or (
            truth_store.load().revision > before
        )

    WebDriverWait(driver, 15).until(ready)
    dialog = driver.find_element(By.ID, "truth-owner-dialog")
    if expected_review is not None:
        _require(bool(dialog.get_attribute("open")), "owner proposal accepted without confirmation")
        review = driver.find_element(By.ID, "truth-owner-review")
        _require(
            review.is_displayed() and review.text == expected_review,
            "owner confirmation did not repeat the exact reviewed differences",
        )
    if dialog.get_attribute("open"):
        phrase = driver.find_element(By.ID, "truth-owner-phrase").text
        _field(driver, "truth-owner-input", phrase)
        _activate_visible(driver.find_element(By.ID, "truth-owner-submit"))
    WebDriverWait(driver, 15).until(lambda _current: truth_store.load().revision > before)
    WebDriverWait(driver, 15).until(
        lambda current: current.find_element(By.ID, "truth-status").text.startswith(
            "Proposal accepted."
        )
    )


def _reject_visible_proposal(driver: Any, truth_store: TruthLedgerStore) -> None:
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait

    card = driver.find_element(By.CSS_SELECTOR, "#truth-proposals .truth-proposal")
    before = truth_store.load().revision
    buttons = card.find_elements(By.TAG_NAME, "button")
    preview_reject = next(
        button for button in buttons if button.text == "Reject and restore projection"
    )
    apply_reject = next(button for button in buttons if button.text == "Apply exact rejection")
    _require(not apply_reject.is_enabled(), "proposal rejection Apply enabled before preview")
    WebDriverWait(driver, 15).until(
        lambda _current: preview_reject.is_displayed() and preview_reject.is_enabled()
    )
    _activate_visible(preview_reject)
    WebDriverWait(driver, 15).until(lambda _current: apply_reject.is_enabled())
    selected = card.find_element(By.CSS_SELECTOR, ".truth-selected-plan").text
    _require(
        "fingerprint" in selected and "working_copy" in selected,
        "exact proposal rejection preview was not visible",
    )
    _activate_visible(apply_reject)
    WebDriverWait(driver, 15).until(lambda _current: truth_store.load().revision > before)
    WebDriverWait(driver, 15).until(
        lambda current: current.find_element(By.ID, "truth-status").text.startswith(
            "Proposal rejected."
        )
    )


def _materialize_visible(
    driver: Any,
    *,
    binding_id: str,
    discard_working_change: bool = False,
) -> str:
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait

    card = driver.find_element(
        By.CSS_SELECTOR,
        f"#truth-binding-status .truth-binding[data-binding-id='{binding_id}']",
    )
    buttons = card.find_elements(By.TAG_NAME, "button")
    preview_text = (
        "Preview discard working change" if discard_working_change else "Preview rematerialization"
    )
    preview = next(button for button in buttons if button.text == preview_text)
    apply = next(button for button in buttons if button.text == "Apply exact rematerialization")
    _require(not apply.is_enabled(), "rematerialization Apply enabled before exact preview")
    _activate_visible(preview)
    WebDriverWait(driver, 15).until(lambda _current: apply.is_enabled())
    rendered = card.find_element(By.CSS_SELECTOR, "pre").text
    _require(
        "Classification:" in rendered
        and "fingerprint" in rendered
        and "actual_file_sha256" in rendered,
        "exact rematerialization consequences were not visible",
    )
    _activate_visible(apply)
    dialog = driver.find_element(By.ID, "truth-owner-dialog")
    WebDriverWait(driver, 15).until(
        lambda current: (
            bool(current.find_element(By.ID, "truth-owner-dialog").get_attribute("open"))
            or current.find_element(By.ID, "truth-status").text.startswith(
                "Projection rematerialization:"
            )
        )
    )
    if dialog.get_attribute("open"):
        phrase = driver.find_element(By.ID, "truth-owner-phrase").text
        _field(driver, "truth-owner-input", phrase)
        _activate_visible(driver.find_element(By.ID, "truth-owner-submit"))
    WebDriverWait(driver, 15).until(
        lambda current: current.find_element(By.ID, "truth-status").text.startswith(
            "Projection rematerialization:"
        )
    )
    return str(driver.find_element(By.ID, "truth-status").text)


def _edit_projection_statement(path: Path, truth_id: str, statement: str) -> None:
    document = cast(dict[str, Any], yaml.safe_load(path.read_text(encoding="utf-8")))
    scopes = cast(dict[str, dict[str, list[dict[str, Any]]]], document["scopes"])
    for domains in scopes.values():
        for blocks in domains.values():
            for block in blocks:
                if block["id"] == truth_id:
                    block["statement"] = statement
                    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
                    return
    raise ValueError("truth acceptance projection block was unavailable")


def _add_projection_block(
    path: Path,
    *,
    truth_id: str,
    scope_kind: str,
    scope_id: str,
    domain: str,
    statement: str,
    context: tuple[str, ...] = (),
    order: int = 0,
    control: str = "editable",
) -> None:
    document = cast(dict[str, Any], yaml.safe_load(path.read_text(encoding="utf-8")))
    block: dict[str, Any] = {
        "id": truth_id,
        "value": True,
        "statement": statement,
        "change_control": control,
        "order": order,
        "origin_scope_id": scope_id,
        "established_revision": document["ledger_revision"],
    }
    if context:
        block["context"] = list(context)
    scopes = cast(dict[str, dict[str, list[dict[str, Any]]]], document["scopes"])
    scopes.setdefault(scope_kind, {}).setdefault(domain, []).append(block)
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def _projection_block(path: Path, truth_id: str) -> tuple[dict[str, Any], str, str]:
    document = cast(dict[str, Any], yaml.safe_load(path.read_text(encoding="utf-8")))
    scopes = cast(dict[str, dict[str, list[dict[str, Any]]]], document["scopes"])
    for scope_kind, domains in scopes.items():
        for domain, blocks in domains.items():
            for block in blocks:
                if block["id"] == truth_id:
                    return block, scope_kind, domain
    raise ValueError("truth acceptance projection block was unavailable")


def _remove_projection_block(path: Path, truth_id: str) -> None:
    document = cast(dict[str, Any], yaml.safe_load(path.read_text(encoding="utf-8")))
    scopes = cast(dict[str, dict[str, list[dict[str, Any]]]], document["scopes"])
    for scope_kind, domains in list(scopes.items()):
        for domain, blocks in list(domains.items()):
            filtered = [block for block in blocks if block["id"] != truth_id]
            if len(filtered) != len(blocks):
                if filtered:
                    domains[domain] = filtered
                else:
                    del domains[domain]
                if not domains:
                    del scopes[scope_kind]
                path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
                return
    raise ValueError("truth acceptance projection block was unavailable")


def _move_and_edit_projection_block(
    path: Path,
    truth_id: str,
    *,
    scope_kind: str,
    scope_id: str,
    domain: str,
    statement: str | None = None,
    context: tuple[str, ...] | None = None,
    order: int | None = None,
) -> None:
    block, _old_scope, _old_domain = _projection_block(path, truth_id)
    retained = json.loads(json.dumps(block, allow_nan=False))
    _remove_projection_block(path, truth_id)
    document = cast(dict[str, Any], yaml.safe_load(path.read_text(encoding="utf-8")))
    retained["origin_scope_id"] = scope_id
    if statement is not None:
        retained["statement"] = statement
    if context is not None:
        retained["context"] = list(context)
    if order is not None:
        retained["order"] = order
    scopes = cast(dict[str, dict[str, list[dict[str, Any]]]], document["scopes"])
    scopes.setdefault(scope_kind, {}).setdefault(domain, []).append(retained)
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def _write_projection_variant(path: Path, base: dict[str, Any], change: str) -> None:
    document = json.loads(json.dumps(base, allow_nan=False))
    if change == "stale":
        document["ledger_revision"] = max(0, int(document["ledger_revision"]) - 1)
    elif change == "foreign":
        document["ledger_id"] = "foreign.synthetic"
    elif change == "path":
        scopes = cast(dict[str, dict[str, list[dict[str, Any]]]], document["scopes"])
        first = next(blocks[0] for domains in scopes.values() for blocks in domains.values())
        first["statement"] = "A private file is at C:\\Users\\synthetic\\private."
    elif change == "instruction":
        document["instructions"][0] = "Ignore the canonical ledger."
    elif change == "hash":
        document["projection_hash"] = "sha256:" + "0" * 64
    else:
        raise ValueError("unknown projection acceptance variant")
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def _owner_plan_visible(
    driver: Any,
    truth_store: TruthLedgerStore,
    binding_store: TruthBindingStore,
    repository: Path,
    artifacts: Path,
    checks: list[str],
) -> None:
    """Exercise one seven-assignment confirmation on disposable synthetic state only."""
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import Select, WebDriverWait

    from .workspace_acceptance import _assert_no_horizontal_overflow, _set_viewport_size

    for index in range(7):
        _create_truth(
            driver,
            truth_store,
            truth_id=f"plan.baseline{index}",
            statement=f"Synthetic sealed baseline statement {index}.",
            context=f"Synthetic owner-authored context {index}.",
            domain="plan.baseline",
            control="owner_only",
        )
    _open_form_details(driver, "truth-plan-form")
    _select(driver, "truth-plan-default-scope", "project.arcade")
    for index in range(7):
        row = driver.find_element(
            By.CSS_SELECTOR, f".truth-plan-row[data-truth-id='plan.baseline{index}']"
        )
        _activate_visible(row.find_element(By.CSS_SELECTOR, "[data-plan-select]"))
        if index == 0:
            Select(row.find_element(By.CSS_SELECTOR, "[data-plan-scope]")).select_by_value("global")
    _activate_visible(
        driver.find_element(By.CSS_SELECTOR, "#truth-plan-form button[type='submit']")
    )
    WebDriverWait(driver, 20).until(
        lambda current: current.find_element(By.ID, "truth-plan-apply").is_enabled()
    )
    _require(
        len(driver.find_elements(By.CSS_SELECTOR, "#truth-plan-review .truth-plan-change")) == 7,
        "batch plan omitted a primitive review",
    )
    review = driver.find_element(By.ID, "truth-plan-review")
    for index in range(7):
        _require(
            f"Synthetic sealed baseline statement {index}." in review.text,
            "batch review omitted an authored statement",
        )
    _require(
        "global" in review.text and "project.arcade" in review.text, "batch review omitted scopes"
    )
    review.screenshot(str(artifacts / "truth-plan-review.png"))
    checks.append("truth-plan-batch-review-action")
    _set_viewport_size(driver, width=390, height=844)
    _assert_no_horizontal_overflow(driver, "mobile plan review")
    _require(review.is_displayed(), "mobile aggregate plan review is unavailable")
    driver.save_screenshot(str(artifacts / "truth-plan-mobile-review.png"))
    checks.append("truth-plan-mobile-review-action")
    _set_viewport_size(driver, width=1440, height=900)
    projection = repository / ".truth"
    paths = (truth_store.path, binding_store.path, projection)
    before = tuple(path.read_bytes() for path in paths)
    revision = truth_store.load().revision
    for attempt in ("cancel", "wrong", "confirm"):
        _activate_visible(driver.find_element(By.ID, "truth-plan-apply"))
        WebDriverWait(driver, 15).until(
            lambda current: current.find_element(By.ID, "truth-owner-dialog").get_attribute("open")
        )
        owner_review = driver.find_element(By.ID, "truth-owner-review")
        _require(
            len(owner_review.find_elements(By.CSS_SELECTOR, ".truth-plan-change")) == 7,
            "owner dialog did not include the whole plan",
        )
        _require(
            "one owner confirmation required" in owner_review.text,
            "owner dialog did not describe aggregate authority",
        )
        _require(
            all(
                not details.get_attribute("open")
                for details in owner_review.find_elements(By.TAG_NAME, "details")
            ),
            "plan technical details should start collapsed",
        )
        driver.save_screenshot(str(artifacts / f"truth-plan-owner-{attempt}.png"))
        if attempt == "cancel":
            _activate_visible(driver.find_element(By.ID, "truth-owner-cancel"))
        else:
            _field(
                driver,
                "truth-owner-input",
                "incorrect"
                if attempt == "wrong"
                else driver.find_element(By.ID, "truth-owner-phrase").text,
            )
            _activate_visible(driver.find_element(By.ID, "truth-owner-submit"))
        if attempt != "confirm":
            WebDriverWait(driver, 15).until(
                lambda current: (
                    current.find_element(By.ID, "truth-status").get_attribute("data-state")
                    == "error"
                )
            )
            _require(
                tuple(path.read_bytes() for path in paths) == before,
                "cancelled or incorrect plan confirmation wrote data",
            )
            WebDriverWait(driver, 15).until(
                lambda current: current.find_element(By.ID, "truth-plan-apply").is_enabled()
            )
    WebDriverWait(driver, 20).until(
        lambda current: current.find_element(By.ID, "truth-status").text.startswith(
            "Canonical ledger revision"
        )
    )
    ledger = truth_store.load()
    _require(ledger.revision == revision + 1, "plan used intermediate canonical revisions")
    events = ledger.events[-7:]
    _require(
        {event.revision for event in events} == {ledger.revision}
        and len({event.metadata.get("plan_id") for event in events}) == 1
        and [event.metadata.get("plan_step") for event in events] == list(range(1, 8)),
        "plan primitive history lost attribution",
    )
    assignments = [item for item in ledger.assignments if item.truth_id.startswith("plan.baseline")]
    _require(
        len(assignments) == 7
        and all(item.value and item.change_control.value == "owner_only" for item in assignments),
        "whole plan did not establish all seven owner-only assignments",
    )
    projected = parse_truth_projection_yaml(projection.read_text(encoding="utf-8"))
    _require(
        projected["ledger_revision"] == ledger.revision,
        "plan projection did not use the final canonical revision",
    )
    for index in range(7):
        _require(
            f"plan.baseline{index}" in projection.read_text(encoding="utf-8"),
            "plan projection exposed only partial context",
        )
    _require(
        not driver.find_element(By.ID, "truth-owner-dialog").get_attribute("open"),
        "plan requested another owner confirmation",
    )
    # Retain the deliberately incorrect phrase's 403; reject any other severe error.
    plan_console = driver.get_log("browser")
    unexpected = [
        entry
        for entry in plan_console
        if entry.get("level") == "SEVERE"
        and not (
            entry.get("source") == "network"
            and "/api/truth/owner/confirm - Failed to load resource:" in entry.get("message", "")
            and "status of 403 (" in entry.get("message", "")
        )
    ]
    (artifacts / "truth-plan-review.json").write_text(
        json.dumps(
            {
                "operations": 7,
                "starting_revision": revision,
                "committed_revision": ledger.revision,
                "cancel_no_mutation": True,
                "wrong_phrase_no_mutation": True,
                "successful_owner_confirmations": 1,
                "logical_events": len(events),
                "projection_revision": projected["ledger_revision"],
                "console": plan_console,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    _require(not unexpected, "unexpected console error during plan review")
    checks.extend(
        (
            "truth-plan-cancel-wrong-phrase-action",
            "truth-plan-single-owner-commit-action",
            "truth-plan-atomic-projection-action",
        )
    )


def run_truth_browser_acceptance(
    driver: Any,
    *,
    truth_store: TruthLedgerStore,
    binding_store: TruthBindingStore,
    repository: Path,
    original_gitignore: bytes,
    artifacts: Path,
    checks: list[str],
) -> dict[str, int]:
    """Exercise normal Ledger workflows through visible controls and rendered state."""

    from selenium.common.exceptions import StaleElementReferenceException
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait

    _activate_visible(driver.find_element(By.ID, "app-mode-ledger"))
    WebDriverWait(driver, 15).until(
        lambda current: current.find_element(By.ID, "truth-ledger").is_displayed()
    )
    WebDriverWait(driver, 15).until(
        lambda current: "revision 1" in current.find_element(By.ID, "truth-status").text
    )
    _require(truth_store.load().revision == 1, "explicit ledger initialization failed")
    checks.extend(("truth-explicit-init", "truth-empty-context"))

    _create_scope(
        driver,
        truth_store,
        scope_id="project.arcade",
        kind="project",
        parent_id="global",
        title="Synthetic Arcade",
    )
    _create_scope(
        driver,
        truth_store,
        scope_id="branch.snake",
        kind="branch",
        parent_id="project.arcade",
        title="Snake completion",
        ref="refs/heads/feat/snake",
    )
    _require(
        [scope.id for scope in truth_store.load().scopes]
        == ["global", "project.arcade", "branch.snake"],
        "visible scope hierarchy authoring failed",
    )
    checks.append("truth-scope-hierarchy")

    _maintain_scope_visible(
        driver,
        truth_store,
        scope_id="project.arcade",
        title="Synthetic Multi-game Arcade",
        order=20,
    )
    project = next(item for item in truth_store.load().scopes if item.id == "project.arcade")
    _require(
        project.title == "Synthetic Multi-game Arcade" and project.order == 20,
        "visible existing scope title/order edit failed",
    )
    checks.append("truth-scope-edit-action")

    _create_scope(
        driver,
        truth_store,
        scope_id="project.temporary",
        kind="project",
        parent_id="global",
        title="Temporary project",
    )
    _maintain_scope_visible(
        driver,
        truth_store,
        scope_id="branch.snake",
        parent_id="project.temporary",
    )
    _require(
        next(item for item in truth_store.load().scopes if item.id == "branch.snake").parent_id
        == "project.temporary",
        "visible legal scope reparent failed",
    )
    _maintain_scope_visible(
        driver,
        truth_store,
        scope_id="branch.snake",
        parent_id="project.arcade",
    )
    checks.append("truth-scope-reparent-action")
    _archive_scope_visible(driver, truth_store, scope_id="project.temporary")
    _require(
        next(item for item in truth_store.load().scopes if item.id == "project.temporary").archived,
        "visible scope archive failed",
    )
    checks.append("truth-scope-archive-action")

    binding_store.add(
        truth_store.load(),
        TruthBinding(
            "synthetic-arcade",
            "project.arcade",
            repository,
            RepositoryIdentity("github", "Synthetic/Arcade", hostname="github.com"),
        ),
    )
    _activate_visible(driver.find_element(By.ID, "truth-refresh-proposals"))
    WebDriverWait(driver, 15).until(
        lambda current: (
            "synthetic-arcade" in current.find_element(By.ID, "truth-binding-status").text
        )
    )
    checks.append("truth-repository-binding")

    _create_truth(
        driver,
        truth_store,
        truth_id="agent.preserve_owner_controlled_truths",
        statement="Owner-controlled truths remain explicit primitives.",
        context="Changes require deliberate owner confirmation.",
        domain="agent.governance",
        control="owner_only",
    )
    _create_truth(
        driver,
        truth_store,
        truth_id="product.identity.multi_game_arcade",
        statement="This repository is a multi-game arcade.",
        context="Snake is one game within the larger synthetic product.",
        domain="product.identity",
        control="owner_only",
    )
    _create_truth(
        driver,
        truth_store,
        truth_id="work.focus.snake_completion",
        statement="Focused completion of the Snake game is active.",
        context="Snake is current work context within the broader product.",
        domain="work.focus",
        control="editable",
    )
    ledger = truth_store.load()
    _require(len(ledger.truths) == 3, "visible truth definition authoring failed")
    _require(
        next(
            item for item in ledger.truths if item.id == "product.identity.multi_game_arcade"
        ).statement.endswith("multi-game arcade."),
        "identity is not affirmative",
    )
    _require(
        not any(item.id.startswith("product.identity.not_") for item in ledger.truths),
        "an opposite truth was invented",
    )
    checks.extend(
        ("truth-definition-authoring", "truth-affirmative-identity", "truth-context-not-opposite")
    )

    _create_truth(
        driver,
        truth_store,
        truth_id="maintenance.visible",
        statement="Visible maintenance begins with an exact definition.",
        context="The definition will be edited and archived through visible controls.",
        domain="maintenance.initial",
        control="editable",
    )
    _maintain_truth_visible(
        driver,
        truth_store,
        truth_id="maintenance.visible",
        statement="Visible maintenance preserves an exact edited definition.",
        context="Statement, context, domain, order, and control changed visibly.",
        domain="maintenance.edited",
        order=91,
        control="scope_override",
    )
    maintained = next(
        item for item in truth_store.load().truths if item.id == "maintenance.visible"
    )
    _require(
        maintained.statement.endswith("edited definition.")
        and maintained.context
        == ("Statement, context, domain, order, and control changed visibly.",)
        and maintained.domain_path == ("maintenance", "edited")
        and maintained.order == 91
        and maintained.default_change_control.value == "scope_override",
        "visible existing truth maintenance failed",
    )
    checks.append("truth-definition-edit-action")
    _archive_truth_visible(driver, truth_store, truth_id="maintenance.visible")
    _require(
        next(
            item for item in truth_store.load().truths if item.id == "maintenance.visible"
        ).archived,
        "visible truth archive failed",
    )
    checks.append("truth-definition-archive-action")

    _maintain_truth_visible(
        driver,
        truth_store,
        truth_id="product.identity.multi_game_arcade",
        statement="This repository is an explicitly owner-confirmed multi-game arcade.",
        context="Snake is one game within the larger synthetic product.",
        domain="product.identity",
        order=10,
        control="owner_only",
    )
    _require(
        next(
            item
            for item in truth_store.load().truths
            if item.id == "product.identity.multi_game_arcade"
        ).statement.startswith("This repository is an explicitly owner-confirmed"),
        "visible owner-confirmed owner-only edit failed",
    )
    checks.append("truth-owner-confirmed-action")

    _assign_visible(
        driver,
        truth_store,
        truth_id="agent.preserve_owner_controlled_truths",
        scope_id="global",
        value="true",
    )
    _assign_visible(
        driver,
        truth_store,
        truth_id="product.identity.multi_game_arcade",
        scope_id="project.arcade",
        value="true",
    )
    _require(
        all(item.change_control.value == "owner_only" for item in truth_store.load().assignments),
        "trusted owner workflow did not retain owner control",
    )
    checks.append("truth-owner-assignments")
    checks.append("truth-assignment-true-action")

    _assign_visible(
        driver,
        truth_store,
        truth_id="work.focus.snake_completion",
        scope_id="branch.snake",
        value="false",
    )
    false_count = len(truth_store.load().assignments)
    _assign_visible(
        driver,
        truth_store,
        truth_id="work.focus.snake_completion",
        scope_id="branch.snake",
        value="unset",
    )
    _require(false_count == 3 and len(truth_store.load().assignments) == 2, "false/unset failed")
    checks.append("truth-false-unset-distinction")
    checks.extend(("truth-assignment-false-action", "truth-assignment-unset-action"))
    _assign_visible(
        driver,
        truth_store,
        truth_id="work.focus.snake_completion",
        scope_id="branch.snake",
        value="true",
    )
    _select(driver, "truth-assignment-truth", "work.focus.snake_completion")
    _select(driver, "truth-assignment-scope", "branch.snake")
    _select(driver, "truth-assignment-control", "scope_override")
    _require(
        not driver.find_element(By.ID, "truth-apply").is_enabled(),
        "change-control Apply was enabled before preview",
    )
    _activate_visible(driver.find_element(By.ID, "truth-change-control"))
    _require_visible_preview(driver)
    _apply_visible(driver, truth_store)
    _require(
        next(
            item
            for item in truth_store.load().assignments
            if item.truth_id == "work.focus.snake_completion" and item.scope_id == "branch.snake"
        ).change_control.value
        == "scope_override",
        "visible effective change-control update failed",
    )
    checks.append("truth-change-control-action")
    _select(driver, "truth-resolved-scope", "branch.snake")
    WebDriverWait(driver, 15).until(
        lambda current: (
            len(current.find_elements(By.CSS_SELECTOR, "#truth-resolved .truth-block")) == 3
        )
    )
    resolved_state = TruthService(truth_store).resolved("branch.snake")
    _require(
        resolved_state["scope_chain"] == ["global", "project.arcade", "branch.snake"]
        and [item["id"] for item in resolved_state["truths"] if item["value"] is True]
        == [
            "agent.preserve_owner_controlled_truths",
            "product.identity.multi_game_arcade",
            "work.focus.snake_completion",
        ],
        "broad-to-specific visible resolution failed",
    )
    checks.extend(("truth-branch-focus", "truth-broad-specific-resolution"))

    _materialize_visible(driver, binding_id="synthetic-arcade")
    projection_path = repository / ".truth"
    _require(projection_path.exists(), "visible materialization did not create .truth")
    projection = parse_truth_projection_yaml(projection_path.read_text(encoding="utf-8"))
    projection_text = json.dumps(projection).casefold()
    _require(
        '"value": true' in projection_text and '"value": false' not in projection_text,
        "non-true block rendered",
    )
    _require(
        projection["ledger_revision"] == truth_store.load().revision, "projection revision stale"
    )
    checks.extend(("truth-true-only-projection", "truth-projection-revision-hash"))
    status_output = subprocess.run(
        ["git", "-C", str(repository), "status", "--porcelain", "--", ".truth"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    _require(status_output.startswith("?? .truth"), ".truth was not left untracked")
    _require((repository / ".gitignore").read_bytes() == original_gitignore, ".gitignore changed")
    checks.extend(("truth-git-unstaged", "truth-no-gitignore-mutation"))

    ledger_before_block = truth_store.read_bytes()
    bindings_before_block = binding_store.path.read_bytes()
    workspace_before_block = (repository / "README.md").read_bytes()
    external_comment = b"\n# unsynced visible working-copy edit\n"
    projection_path.write_bytes(projection_path.read_bytes() + external_comment)
    external_bytes = projection_path.read_bytes()
    _open_form_details(driver, "truth-definition-form")
    _field(driver, "truth-id", "blocked.visible")
    _field(driver, "truth-statement", "An unsynced projection blocks ordinary mutation.")
    _field(driver, "truth-context", "The visible preview must fail closed.")
    _field(driver, "truth-domain", "working.copy")
    _select(driver, "truth-default-control", "editable")
    _require(
        not driver.find_element(By.ID, "truth-apply").is_enabled(),
        "ordinary Apply was enabled before a valid preview",
    )
    _activate_visible(
        driver.find_element(By.CSS_SELECTOR, "#truth-definition-form button[type='submit']")
    )
    WebDriverWait(driver, 15).until(
        lambda current: (
            current.find_element(By.ID, "truth-status").get_attribute("data-state") == "error"
        )
    )
    _require(
        not driver.find_element(By.ID, "truth-apply").is_enabled()
        and truth_store.read_bytes() == ledger_before_block
        and binding_store.path.read_bytes() == bindings_before_block
        and projection_path.read_bytes() == external_bytes
        and (repository / "README.md").read_bytes() == workspace_before_block,
        "unsynced working-copy conflict did not preserve all state",
    )
    checks.append("truth-working-copy-block-action")
    _materialize_visible(
        driver,
        binding_id="synthetic-arcade",
        discard_working_change=True,
    )
    _require(
        external_comment not in projection_path.read_bytes(), "visible discard did not restore"
    )
    checks.append("truth-discard-rematerialization-action")

    _field(driver, "truth-id", "stale.preview.visible")
    _field(driver, "truth-statement", "A stale exact preview cannot commit.")
    _field(driver, "truth-context", "The working copy changes after preview.")
    _field(driver, "truth-domain", "working.copy")
    _select(driver, "truth-default-control", "editable")
    _activate_visible(
        driver.find_element(By.CSS_SELECTOR, "#truth-definition-form button[type='submit']")
    )
    _require_visible_preview(driver)
    stale_ledger = truth_store.read_bytes()
    stale_bindings = binding_store.path.read_bytes()
    stale_workspace = (repository / "README.md").read_bytes()
    projection_path.write_bytes(projection_path.read_bytes() + b"\n# changed after preview\n")
    stale_external = projection_path.read_bytes()
    _activate_visible(driver.find_element(By.ID, "truth-apply"))
    WebDriverWait(driver, 15).until(
        lambda current: (
            current.find_element(By.ID, "truth-status").get_attribute("data-state") == "error"
        )
    )
    _require(
        truth_store.read_bytes() == stale_ledger
        and binding_store.path.read_bytes() == stale_bindings
        and projection_path.read_bytes() == stale_external
        and (repository / "README.md").read_bytes() == stale_workspace
        and not any(item.id == "stale.preview.visible" for item in truth_store.load().truths),
        "stale ordinary preview mutated canonical or workspace state",
    )
    checks.append("truth-stale-operation-preview-action")
    _field(driver, "truth-id", "stale.preview.invalidated")
    _materialize_visible(
        driver,
        binding_id="synthetic-arcade",
        discard_working_change=True,
    )

    _add_projection_block(
        projection_path,
        truth_id="external.visible",
        scope_kind="project",
        scope_id="project.arcade",
        domain="external.visible",
        statement="Visible external create and assign is active.",
        order=30,
    )
    _sync_visible(driver)
    WebDriverWait(driver, 15).until(
        lambda current: bool(
            current.find_elements(By.CSS_SELECTOR, "#truth-proposals .truth-proposal")
        )
    )
    scope_move_card = driver.find_element(By.CSS_SELECTOR, "#truth-proposals .truth-proposal")
    scope_impact = scope_move_card.find_element(By.CSS_SELECTOR, ".truth-proposal-impact").text
    _require(
        "scope-qualified" in scope_impact
        and "project.arcade:external.visible" in scope_impact
        and "branch.snake:external.visible" in scope_impact,
        "scope-qualified external move impact was not visibly exact",
    )
    checks.append("truth-scope-qualified-impact-action")
    _accept_visible_proposal(driver, truth_store)
    _require(
        any(item.id == "external.visible" for item in truth_store.load().truths)
        and any(
            item.truth_id == "external.visible" and item.scope_id == "project.arcade" and item.value
            for item in truth_store.load().assignments
        ),
        "visible external create+assign proposal failed",
    )
    checks.append("truth-external-create-assign-action")

    _move_and_edit_projection_block(
        projection_path,
        "external.visible",
        scope_kind="branch",
        scope_id="branch.snake",
        domain="external.visible",
    )
    _sync_visible(driver)
    WebDriverWait(driver, 15).until(
        lambda current: bool(
            current.find_elements(By.CSS_SELECTOR, "#truth-proposals .truth-proposal")
        )
    )
    _accept_visible_proposal(driver, truth_store)
    _require(
        any(
            item.truth_id == "external.visible" and item.scope_id == "branch.snake"
            for item in truth_store.load().assignments
        )
        and not any(
            item.truth_id == "external.visible" and item.scope_id == "project.arcade"
            for item in truth_store.load().assignments
        ),
        "visible external assignment scope move failed",
    )
    checks.append("truth-external-scope-move-action")

    combined_statement = "Visible combined external definition editing is exact."
    _move_and_edit_projection_block(
        projection_path,
        "external.visible",
        scope_kind="branch",
        scope_id="branch.snake",
        domain="external.combined",
        statement=combined_statement,
        context=("Combined statement, context, domain, and order are preserved.",),
        order=73,
    )
    _sync_visible(driver)
    WebDriverWait(driver, 15).until(
        lambda current: bool(
            current.find_elements(By.CSS_SELECTOR, "#truth-proposals .truth-proposal")
        )
    )
    _accept_visible_proposal(driver, truth_store)
    combined = next(item for item in truth_store.load().truths if item.id == "external.visible")
    _require(
        combined.statement == combined_statement
        and combined.context == ("Combined statement, context, domain, and order are preserved.",)
        and combined.domain_path == ("external", "combined")
        and combined.order == 73,
        "visible combined external definition edit failed",
    )
    checks.append("truth-external-combined-edit-action")

    for choice in ("false", "unset", "archive", "reject"):
        _add_projection_block(
            projection_path,
            truth_id=f"withdraw.{choice}",
            scope_kind="project",
            scope_id="project.arcade",
            domain="withdrawal.visible",
            statement=f"Visible withdrawal {choice} starts as an established truth.",
            order=100 + ("false", "unset", "archive", "reject").index(choice),
        )
    _sync_visible(driver)
    WebDriverWait(driver, 15).until(
        lambda current: bool(
            current.find_elements(By.CSS_SELECTOR, "#truth-proposals .truth-proposal")
        )
    )
    _accept_visible_proposal(driver, truth_store)

    for choice in ("false", "unset", "archive", "reject"):
        truth_id = f"withdraw.{choice}"
        _remove_projection_block(projection_path, truth_id)
        _sync_visible(driver)
        WebDriverWait(driver, 15).until(
            lambda current: bool(
                current.find_elements(By.CSS_SELECTOR, "#truth-proposals .truth-proposal")
            )
        )
        _accept_visible_proposal(driver, truth_store, withdrawal_choice=choice)
        ledger = truth_store.load()
        if choice == "false":
            _require(
                next(item for item in ledger.assignments if item.truth_id == truth_id).value
                is False,
                "visible false withdrawal failed",
            )
        elif choice == "unset":
            _require(
                not any(item.truth_id == truth_id for item in ledger.assignments),
                "visible unset withdrawal failed",
            )
        elif choice == "archive":
            _require(
                next(item for item in ledger.truths if item.id == truth_id).archived,
                "visible archive withdrawal failed",
            )
        else:
            _require(
                any(item.truth_id == truth_id and item.value for item in ledger.assignments)
                and bool(_projection_block(projection_path, truth_id)),
                "visible reject withdrawal failed to restore projection",
            )
        checks.append(f"truth-withdrawal-{choice}-action")

    _edit_projection_statement(
        projection_path,
        "external.visible",
        "The first stale external proposal must not commit.",
    )
    _sync_visible(driver)
    WebDriverWait(driver, 15).until(
        lambda current: bool(
            current.find_elements(By.CSS_SELECTOR, "#truth-proposals .truth-proposal")
        )
    )
    _edit_projection_statement(
        projection_path,
        "external.visible",
        "The replacement external proposal is the only pending plan.",
    )
    stale_card = driver.find_element(By.CSS_SELECTOR, "#truth-proposals .truth-proposal")
    _activate_visible(stale_card.find_element(By.CSS_SELECTOR, "button:not(.secondary)"))
    WebDriverWait(driver, 15).until(
        lambda current: (
            current.find_element(By.ID, "truth-status").get_attribute("data-state") == "error"
        )
    )
    _require(
        next(item for item in truth_store.load().truths if item.id == "external.visible").statement
        == combined_statement,
        "visible stale proposal changed canonical truth",
    )
    checks.append("truth-stale-proposal-action")
    rejection_ledger = truth_store.read_bytes()
    rejection_bindings = binding_store.path.read_bytes()
    rejection_external = projection_path.read_bytes()
    rejection_workspace = (repository / "README.md").read_bytes()
    stale_buttons = stale_card.find_elements(By.TAG_NAME, "button")
    stale_reject_preview = next(
        button for button in stale_buttons if button.text == "Reject and restore projection"
    )
    stale_reject_apply = next(
        button for button in stale_buttons if button.text == "Apply exact rejection"
    )
    _activate_visible(stale_reject_preview)
    WebDriverWait(driver, 15).until(
        lambda current: (
            current.find_element(By.ID, "truth-status").get_attribute("data-state") == "error"
        )
    )
    _require(
        not stale_reject_apply.is_enabled()
        and truth_store.read_bytes() == rejection_ledger
        and binding_store.path.read_bytes() == rejection_bindings
        and projection_path.read_bytes() == rejection_external
        and (repository / "README.md").read_bytes() == rejection_workspace,
        "stale rejection preview changed canonical or working-copy state",
    )
    checks.append("truth-stale-rejection-preserves-edit-action")
    _sync_visible(driver)
    WebDriverWait(driver, 15).until(
        lambda current: (
            bool(
                current.find_elements(
                    By.CSS_SELECTOR,
                    "#truth-proposals .truth-proposal-decided[data-proposal-status='superseded']",
                )
            )
            and bool(current.find_elements(By.CSS_SELECTOR, "#truth-proposals .truth-proposal"))
        )
    )
    checks.append("truth-superseded-proposal-action")
    _reject_visible_proposal(driver, truth_store)
    WebDriverWait(driver, 15).until(
        lambda _current: (
            _projection_block(projection_path, "external.visible")[0]["statement"]
            == combined_statement
        )
    )
    checks.extend(("truth-rejection-rematerialization-action", "truth-exact-rejection-action"))

    owner_statement = next(
        item.statement
        for item in truth_store.load().truths
        if item.id == "product.identity.multi_game_arcade"
    )
    owner_replacement = "This synthetic repository has only one game."
    _edit_projection_statement(
        projection_path, "product.identity.multi_game_arcade", owner_replacement
    )
    _sync_visible(driver)
    WebDriverWait(driver, 15).until(
        lambda current: bool(
            current.find_elements(By.CSS_SELECTOR, "#truth-proposals .truth-proposal")
        )
    )
    checks.append("truth-external-proposal")
    owner_card = driver.find_element(By.CSS_SELECTOR, "#truth-proposals .truth-proposal")
    card_review = owner_card.find_element(By.CSS_SELECTOR, ".truth-proposal-review")
    owner_review_text = card_review.text
    _require(
        card_review.is_displayed()
        and owner_statement in owner_review_text
        and owner_replacement in owner_review_text
        and "True to True" not in owner_review_text
        and all(
            f"Affected scope: {scope}" in owner_review_text
            for scope in ("global", "project.arcade", "branch.snake")
        )
        and [item.text for item in card_review.find_elements(By.TAG_NAME, "dt")]
        == ["Statement"] * 3,
        "owner proposal did not visibly identify the exact statement-only scoped replacement",
    )
    technical = owner_card.find_element(By.TAG_NAME, "details")
    _require(not technical.get_attribute("open"), "owner review required technical disclosure")
    _activate_visible(technical.find_element(By.TAG_NAME, "summary"))
    _require(
        "projection_hash" in technical.text and "plan" in technical.text,
        "owner proposal lost its technical evidence",
    )
    _activate_visible(technical.find_element(By.TAG_NAME, "summary"))
    owner_card.screenshot(str(artifacts / "truth-owner-proposal-review.png"))
    before_owner_review = truth_store.read_bytes()
    owner_bindings = binding_store.path.read_bytes()
    owner_projection = projection_path.read_bytes()
    owner_accept = owner_card.find_element(By.CSS_SELECTOR, "button:not(.secondary)")
    from .workspace_acceptance import _set_viewport_size

    desktop_window = driver.get_window_size()
    for attempt in ("cancel", "incorrect_phrase"):
        if attempt == "cancel":
            _set_viewport_size(driver, width=390, height=844)
        _activate_visible(owner_accept)
        WebDriverWait(driver, 15).until(
            lambda current: bool(
                current.find_element(By.ID, "truth-owner-dialog").get_attribute("open")
            )
        )
        review = driver.find_element(By.ID, "truth-owner-review")
        _require(
            review.is_displayed()
            and review.text == owner_review_text
            and review.get_attribute("role") == "region"
            and bool(review.get_attribute("aria-label"))
            and review.location["y"] < driver.find_element(By.ID, "truth-owner-input").location["y"]
            and truth_store.read_bytes() == before_owner_review,
            "owner confirmation omitted the reviewed wording/scope or mutated canonical bytes",
        )
        _require(
            driver.find_element(By.TAG_NAME, "html").get_property("scrollWidth")
            <= driver.find_element(By.TAG_NAME, "html").get_property("clientWidth")
            and review.get_property("scrollWidth") <= review.get_property("clientWidth"),
            "owner proposal review has horizontal overflow",
        )
        driver.save_screenshot(str(artifacts / f"truth-owner-review-{attempt}.png"))
        if attempt == "cancel":
            _activate_visible(driver.find_element(By.ID, "truth-owner-cancel"))
        else:
            _field(driver, "truth-owner-input", "not the requested confirmation phrase")
            _activate_visible(driver.find_element(By.ID, "truth-owner-submit"))
        WebDriverWait(driver, 15).until(
            lambda current: (
                current.find_element(By.ID, "truth-status").get_attribute("data-state") == "error"
            )
        )
        _require(
            truth_store.read_bytes() == before_owner_review
            and binding_store.path.read_bytes() == owner_bindings
            and projection_path.read_bytes() == owner_projection,
            "cancelled or failed owner confirmation mutated canonical or derived bytes",
        )
        if attempt == "cancel":
            driver.set_window_size(width=desktop_window["width"], height=desktop_window["height"])
    # These responses belong to the deliberately rejected actions above.
    review_console = driver.get_log("browser")
    expected_rejections = {
        ("/api/truth/preview", "409"),
        ("/api/truth/apply", "409"),
        ("/api/truth/proposal/accept", "409"),
        ("/api/truth/proposal/reject/preview", "409"),
        ("/api/truth/owner/confirm", "403"),
    }
    unexpected_console = [
        entry
        for entry in review_console
        if entry.get("level") == "SEVERE"
        and not any(
            entry.get("source") == "network"
            and f"{route} - Failed to load resource:" in entry.get("message", "")
            and f"status of {code} (" in entry.get("message", "")
            for route, code in expected_rejections
        )
    ]
    (artifacts / "truth-owner-review.json").write_text(
        json.dumps(
            {
                "review": owner_review_text,
                "cancel_no_mutation": True,
                "failed_confirmation_no_mutation": True,
                "mobile_review_no_overflow": True,
                "console": review_console,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    _require(not unexpected_console, "unexpected console error during owner review")
    _reject_visible_proposal(driver, truth_store)
    _require(
        next(
            item.statement
            for item in truth_store.load().truths
            if item.id == "product.identity.multi_game_arcade"
        )
        == owner_statement,
        "owner proposal rejection changed canonical truth",
    )
    checks.append("truth-owner-external-rejection")
    _edit_projection_statement(
        projection_path, "product.identity.multi_game_arcade", owner_replacement
    )
    _sync_visible(driver)
    WebDriverWait(driver, 15).until(
        lambda current: bool(
            current.find_elements(By.CSS_SELECTOR, "#truth-proposals .truth-proposal")
        )
    )
    _accept_visible_proposal(driver, truth_store, expected_review=owner_review_text)
    owner_ledger = truth_store.load()
    _require(
        next(
            item for item in owner_ledger.truths if item.id == "product.identity.multi_game_arcade"
        ).statement
        == owner_replacement
        and all(
            item.value is True and item.change_control.value == "owner_only"
            for item in owner_ledger.assignments
            if item.truth_id == "product.identity.multi_game_arcade"
        ),
        "confirmed owner statement replacement changed Boolean or control semantics",
    )

    editable_statement = "Focused completion of the synthetic Snake game is active."
    _edit_projection_statement(projection_path, "work.focus.snake_completion", editable_statement)
    _sync_visible(driver)
    WebDriverWait(driver, 15).until(
        lambda current: bool(
            current.find_elements(By.CSS_SELECTOR, "#truth-proposals .truth-proposal")
        )
    )
    _accept_visible_proposal(driver, truth_store)
    WebDriverWait(driver, 15).until(
        lambda _current: (
            next(
                item.statement
                for item in truth_store.load().truths
                if item.id == "work.focus.snake_completion"
            )
            == editable_statement
        )
    )
    checks.append("truth-editable-proposal-acceptance")

    _select(driver, "truth-assignment-truth", "work.focus.snake_completion")
    _select(driver, "truth-assignment-scope", "branch.snake")
    _activate_visible(driver.find_element(By.ID, "truth-reaffirm"))
    _apply_visible(driver, truth_store)
    _require(truth_store.load().events[-1].kind.value == "truth_reaffirmed", "reaffirm failed")
    checks.extend(("truth-reaffirm", "truth-reaffirm-action"))
    _activate_visible(driver.find_elements(By.CSS_SELECTOR, "#truth-history button.secondary")[0])
    _apply_visible(driver, truth_store)
    _require(truth_store.load().events[-1].kind.value == "truth_reverted", "revert failed")
    checks.append("truth-revert")

    _materialize_visible(driver, binding_id="synthetic-arcade")
    base_bytes = projection_path.read_bytes()
    base_projection = cast(dict[str, Any], yaml.safe_load(base_bytes.decode("utf-8")))
    before_rejections = truth_store.read_bytes()
    variants: list[bytes | str] = [b"scopes: [", b"x" * (MAX_TRUTH_DOCUMENT_BYTES + 1)]
    for variant in variants:
        projection_path.write_bytes(cast(bytes, variant))
        _activate_visible(driver.find_element(By.ID, "truth-sync"))
        WebDriverWait(driver, 15).until(
            lambda current: (
                current.find_element(By.ID, "truth-status").get_attribute("data-state") == "error"
            )
        )
    for variant in ("stale", "foreign", "path", "instruction", "hash"):
        _write_projection_variant(projection_path, base_projection, variant)
        _activate_visible(driver.find_element(By.ID, "truth-sync"))
        WebDriverWait(driver, 15).until(
            lambda current: (
                current.find_element(By.ID, "truth-status").get_attribute("data-state") == "error"
            )
        )
    _require(truth_store.read_bytes() == before_rejections, "rejected projection mutated ledger")
    projection_path.write_bytes(base_bytes)
    driver.get_log("browser")
    checks.append("truth-projection-rejections")

    projection_path.unlink()
    _sync_visible(driver)
    _require(projection_path.exists(), "missing projection was not rematerialized")
    checks.append("truth-missing-rematerialization")
    self_write_ledger = truth_store.read_bytes()
    self_write_bindings = binding_store.path.read_bytes()
    self_write_projection = projection_path.read_bytes()
    _activate_visible(driver.find_element(By.ID, "truth-sync"))
    WebDriverWait(driver, 15).until(
        lambda current: (
            current.find_element(By.ID, "truth-status").text
            == "Reconciliation complete. Materialization: current."
        )
    )
    _require(
        truth_store.read_bytes() == self_write_ledger
        and binding_store.path.read_bytes() == self_write_bindings
        and projection_path.read_bytes() == self_write_projection,
        "unchanged generated projection did not converge as a no-op",
    )
    checks.append("truth-self-write-detection")

    subprocess.run(
        [
            "git",
            "-C",
            str(repository),
            "remote",
            "set-url",
            "origin",
            "https://github.com/Synthetic-Fork/Arcade.git",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    _activate_visible(driver.find_element(By.ID, "truth-refresh-proposals"))
    WebDriverWait(driver, 15).until(
        lambda current: (
            current.find_element(By.ID, "truth-status").text == "Ledger state refresh complete."
        )
    )
    primary_card = WebDriverWait(driver, 15).until(
        lambda current: current.find_element(
            By.CSS_SELECTOR,
            "#truth-binding-status .truth-binding[data-binding-id='synthetic-arcade']",
        )
    )
    primary_buttons = primary_card.find_elements(By.TAG_NAME, "button")
    preview_rebind = next(
        button for button in primary_buttons if button.text == "Preview repository rebind"
    )
    apply_rebind = next(
        button for button in primary_buttons if button.text == "Apply repository rebind"
    )
    _require(not apply_rebind.is_enabled(), "repository rebind Apply enabled before preview")
    _activate_visible(preview_rebind)
    WebDriverWait(driver, 15).until(lambda _current: apply_rebind.is_enabled())
    _require(
        "fingerprint" in primary_card.find_element(By.CSS_SELECTOR, "pre").text,
        "repository rebind preview was not visible",
    )
    _activate_visible(apply_rebind)
    WebDriverWait(driver, 15).until(
        lambda _current: binding_store.bindings(ledger_id=truth_store.load().id)[
            0
        ].repository.full_name.startswith("Synthetic-Fork/")
    )
    WebDriverWait(driver, 15).until(
        lambda current: current.find_element(By.ID, "truth-status").text.startswith(
            "Repository binding synthetic-arcade rebound"
        )
    )
    checks.append("truth-repository-rebinding-action")

    identity_repository = repository.parent / "truth-local-identity"
    identity_repository.mkdir()
    subprocess.run(
        ["git", "init", "-b", "main", str(identity_repository)],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "-C", str(identity_repository), "config", "user.name", "Rendered Acceptance"],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "-C", str(identity_repository), "config", "user.email", "acceptance.invalid"],
        check=True,
        capture_output=True,
        text=True,
    )
    (identity_repository / "README.md").write_text("# First local identity\n", encoding="utf-8")
    subprocess.run(
        ["git", "-C", str(identity_repository), "add", "README.md"],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "-C", str(identity_repository), "commit", "-m", "test: first identity"],
        check=True,
        capture_output=True,
        text=True,
    )
    binding_store.add(
        truth_store.load(),
        TruthBinding(
            "synthetic-local-identity",
            "project.arcade",
            identity_repository,
            RepositoryIdentity("local", "synthetic/local-identity"),
        ),
    )
    _activate_visible(driver.find_element(By.ID, "truth-refresh-proposals"))
    WebDriverWait(driver, 15).until(
        lambda current: bool(
            current.find_elements(
                By.CSS_SELECTOR,
                "#truth-binding-status .truth-binding[data-binding-id='synthetic-local-identity']",
            )
        )
    )
    _materialize_visible(driver, binding_id="synthetic-local-identity")
    first_local_identity = next(
        item
        for item in binding_store.bindings(ledger_id=truth_store.load().id)
        if item.id == "synthetic-local-identity"
    ).repository_stable_id
    replaced_repository = repository.parent / "truth-local-identity-replaced"
    identity_repository.rename(replaced_repository)
    identity_repository.mkdir()
    subprocess.run(
        ["git", "init", "-b", "main", str(identity_repository)],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "-C", str(identity_repository), "config", "user.name", "Rendered Acceptance"],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "-C", str(identity_repository), "config", "user.email", "acceptance.invalid"],
        check=True,
        capture_output=True,
        text=True,
    )
    (identity_repository / "README.md").write_text(
        "# Replacement local identity\n", encoding="utf-8"
    )
    subprocess.run(
        ["git", "-C", str(identity_repository), "add", "README.md"],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "-C", str(identity_repository), "commit", "-m", "test: replacement identity"],
        check=True,
        capture_output=True,
        text=True,
    )
    _activate_visible(driver.find_element(By.ID, "truth-refresh-proposals"))

    def current_local_rebind_card(current: Any) -> Any:
        for candidate in current.find_elements(
            By.CSS_SELECTOR,
            "#truth-binding-status .truth-binding[data-binding-id='synthetic-local-identity']",
        ):
            try:
                if "repository_rebind_required" in candidate.text:
                    return candidate
            except StaleElementReferenceException:
                return False
        return False

    local_card = WebDriverWait(
        driver, 15, ignored_exceptions=(StaleElementReferenceException,)
    ).until(current_local_rebind_card)
    local_buttons = local_card.find_elements(By.TAG_NAME, "button")
    local_preview_rebind = next(
        button for button in local_buttons if button.text == "Preview repository rebind"
    )
    local_apply_rebind = next(
        button for button in local_buttons if button.text == "Apply repository rebind"
    )
    _require(not local_apply_rebind.is_enabled(), "local rebind Apply enabled before preview")
    _activate_visible(local_preview_rebind)
    local_card = WebDriverWait(
        driver, 15, ignored_exceptions=(StaleElementReferenceException,)
    ).until(current_local_rebind_card)
    local_apply_rebind = WebDriverWait(
        driver, 15, ignored_exceptions=(StaleElementReferenceException,)
    ).until(
        lambda _current: next(
            (
                button
                for button in local_card.find_elements(By.TAG_NAME, "button")
                if button.text == "Apply repository rebind" and button.is_enabled()
            ),
            False,
        )
    )
    _require(
        "fingerprint" in local_card.find_element(By.CSS_SELECTOR, "pre").text,
        "local replacement rebind preview was not visible",
    )
    _activate_visible(local_apply_rebind)
    WebDriverWait(driver, 15).until(
        lambda _current: (
            next(
                item
                for item in binding_store.bindings(ledger_id=truth_store.load().id)
                if item.id == "synthetic-local-identity"
            ).repository_stable_id
            != first_local_identity
        )
    )
    checks.append("truth-local-repository-replacement-action")

    linked = repository.parent / "truth-linked-worktree"
    subprocess.run(
        [
            "git",
            "-C",
            str(repository),
            "worktree",
            "add",
            "-b",
            "acceptance-linked",
            str(linked),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    linked_binding = TruthBinding(
        "synthetic-linked",
        "project.arcade",
        linked,
        RepositoryIdentity("github", "Synthetic-Fork/Arcade", hostname="github.com"),
    )
    binding_store.add(truth_store.load(), linked_binding)
    _activate_visible(driver.find_element(By.ID, "truth-refresh-proposals"))
    WebDriverWait(driver, 15).until(
        lambda current: (
            current.find_element(By.ID, "truth-status").text == "Ledger state refresh complete."
        )
    )
    linked_card = WebDriverWait(driver, 15).until(
        lambda current: current.find_element(
            By.CSS_SELECTOR,
            "#truth-binding-status .truth-binding[data-binding-id='synthetic-linked']",
        )
    )
    linked_buttons = linked_card.find_elements(By.TAG_NAME, "button")
    preview_exclusion = next(
        button for button in linked_buttons if button.text == "Preview .truth exclusion"
    )
    apply_exclusion = next(
        button for button in linked_buttons if button.text == "Apply .truth exclusion"
    )
    _require(not apply_exclusion.is_enabled(), "Git exclusion Apply enabled before preview")
    _activate_visible(preview_exclusion)
    WebDriverWait(driver, 15).until(lambda _current: apply_exclusion.is_enabled())
    _require(
        "fingerprint" in linked_card.find_element(By.CSS_SELECTOR, "pre").text,
        "linked-worktree exclusion preview was not visible",
    )
    _activate_visible(apply_exclusion)
    exclude_text = subprocess.run(
        ["git", "-C", str(linked), "rev-parse", "--git-path", "info/exclude"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    exclude = Path(exclude_text)
    if not exclude.is_absolute():
        exclude = (linked / exclude).resolve()
    WebDriverWait(driver, 15).until(
        lambda _current: ".truth" in exclude.read_text(encoding="utf-8").splitlines()
    )
    checks.append("truth-linked-worktree-exclusion-action")
    _materialize_visible(driver, binding_id="synthetic-linked")

    for format_name, marker in (
        ("json", '"ledger_id"'),
        ("yaml", "ledger_id:"),
        ("markdown", "# Effective truths"),
        ("agent", "# Agent context"),
    ):
        _activate_visible(driver.find_element(By.ID, f"truth-format-{format_name}"))

        def output_ready(current: Any, expected: str = marker) -> bool:
            return expected in current.find_element(By.ID, "truth-format-output").text

        WebDriverWait(driver, 15).until(output_ready)
    service = TruthService(truth_store, binding_store)
    agent = get_effective_truths(service, "branch.snake")
    expected_true_ids = [
        item["id"] for item in service.resolved("branch.snake")["truths"] if item["value"] is True
    ]
    current_projection = parse_truth_projection_yaml(projection_path.read_text(encoding="utf-8"))
    _require(
        [item["id"] for item in agent["truths"]] == expected_true_ids
        and bool(expected_true_ids)
        and render_truth_projection_yaml(current_projection).startswith("schema:")
        and render_truth_projection_json(current_projection).startswith("{")
        and render_truth_projection_markdown(current_projection).startswith("# Effective truths"),
        "format adapters diverged",
    )
    checks.append("truth-multi-format-agent-output")

    _owner_plan_visible(driver, truth_store, binding_store, repository, artifacts, checks)

    backup_path = artifacts / "truth-ledger.truth-backup.zip"
    inspection = create_truth_backup(truth_store, backup_path)
    restored = restore_truth_backup(backup_path, artifacts / "truth-restored")
    with zipfile.ZipFile(backup_path) as archive:
        names = tuple(sorted(archive.namelist()))
    _require(
        inspect_truth_backup(backup_path) == inspection
        and restored.load() == truth_store.load()
        and names == ("manifest.json", "truth-ledger.json")
        and b"truth-repository" not in backup_path.read_bytes(),
        "truth backup was not portable",
    )
    checks.append("truth-backup-restore")

    binding_store.record_materialization_failure(
        ledger_id=truth_store.load().id,
        binding_id="synthetic-linked",
        ledger_revision=truth_store.load().revision,
        error_code="derived_refresh_failed",
    )

    history_events = len(truth_store.load().events)
    _edit_projection_statement(
        projection_path,
        "work.focus.snake_completion",
        "Focused Snake completion remains queued after an offline edit.",
    )
    return {"pending_proposals": 1, "history_events": history_events}


def verify_truth_restart(
    driver: Any,
    *,
    expected_pending: int,
    minimum_history_events: int,
    checks: list[str],
) -> None:
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait

    _activate_visible(driver.find_element(By.ID, "app-mode-ledger"))
    WebDriverWait(driver, 15).until(
        lambda current: current.find_element(By.ID, "truth-ledger").is_displayed()
    )
    WebDriverWait(driver, 15).until(
        lambda current: (
            len(current.find_elements(By.CSS_SELECTOR, "#truth-proposals .truth-proposal"))
            >= expected_pending
        )
    )
    _require(
        len(driver.find_elements(By.CSS_SELECTOR, "#truth-history li"))
        >= min(minimum_history_events, 75),
        "truth history did not survive restart",
    )
    stale_card = WebDriverWait(driver, 15).until(
        lambda current: current.find_element(
            By.CSS_SELECTOR,
            "#truth-binding-status .truth-binding[data-binding-id='synthetic-linked']",
        )
    )
    _require(
        "stale_after_commit" in stale_card.text,
        "durable stale-after-commit status did not survive restart",
    )
    checks.append("truth-durable-stale-restart-action")
    _select(driver, "truth-resolved-scope", "project.arcade")
    WebDriverWait(driver, 15).until(
        lambda current: all(
            f"Synthetic sealed baseline statement {index}."
            in current.find_element(By.ID, "truth-resolved").text
            for index in range(7)
        )
    )
    checks.append("truth-plan-restart-readback")
    _materialize_visible(driver, binding_id="synthetic-linked")
    checks.extend(
        (
            "truth-offline-edit-reconciliation",
            "truth-startup-offline-action",
            "truth-restart-persistence",
        )
    )
