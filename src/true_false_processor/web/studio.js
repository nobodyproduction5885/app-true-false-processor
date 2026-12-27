"use strict";

if (typeof document !== "undefined") {
(() => {
  const MODE_NAMES = ["answer", "review", "insights", "follow-through", "history", "studio", "ledger"];
  const STUDIO_TABS = ["structure", "measures", "questions", "quality", "setup", "reuse"];
  const STUDIO_ID_PATTERN = /^[a-z0-9][a-z0-9_-]{0,63}$/;
  const STUDIO_FORM_ERRORS = {
    "studio-node-form": "studio-node-errors",
    "studio-measure-form": "studio-measure-errors",
    "studio-question-form": "studio-question-errors",
  };
  const STUDIO_FIELD_CONTROLS = {
    "node.id": "studio-node-id",
    "node.kind": "studio-node-kind",
    "node.title": "studio-node-title",
    "node.parent_id": "studio-node-parent",
    "node.order": "studio-node-order",
    "measure.id": "studio-measure-id",
    "measure.title": "studio-measure-title",
    "measure.concept_id": "studio-measure-concept-id",
    "measure.group": "studio-measure-group",
    "measure.order": "studio-measure-order",
    "measure.attribute_class": "studio-measure-class",
    "measure.subject_scope": "studio-measure-scope",
    "measure.low_label": "studio-measure-low-label",
    "measure.high_label": "studio-measure-high-label",
    "question.id": "studio-question-id",
    "question.node_id": "studio-question-node",
    "question.text": "studio-question-text",
    "question.order": "studio-question-order",
    "question.subject_scope": "studio-question-scope",
    "question.temporal_class": "studio-question-temporal-class",
    "question.review_cadence_days": "studio-question-cadence",
    "question.contributions": "studio-contribution-add",
  };
  const ui = {};
  let state = null;
  let selected = null;
  let pending = null;
  let contributions = [];
  let selectedQuestionIds = new Set();
  let setupPack = null;
  let setupPreview = null;
  let localTemplate = null;
  let localTemplatePreview = null;
  let localPack = null;
  let localPackPreview = null;
  let localPackPreviewBindings = {};
  let studioRefreshRequest = 0;
  let templateFileIntent = 0;
  let packFileIntent = 0;
  let currentWorkspaceNodeId = null;
  let pendingMainNodeRestore = null;

  function byId(id) {
    return document.getElementById(id);
  }

  function element(tag, className = "", text = "") {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== "") node.textContent = text;
    return node;
  }

  function required(id) {
    const node = byId(id);
    if (!node) throw new Error(`Studio control is missing: ${id}`);
    return node;
  }

  async function api(path, options = {}) {
    const response = await fetch(path, {
      ...options,
      headers: {
        ...(options.body ? { "Content-Type": "application/json" } : {}),
        ...(options.headers || {}),
      },
    });
    const mediaType = response.headers.get("content-type") || "";
    const payload = mediaType.includes("json") ? await response.json() : await response.blob();
    if (!response.ok) {
      const message = payload && payload.error ? payload.error : `Studio request failed (${response.status})`;
      const error = new Error(message);
      if (payload && typeof payload === "object") error.studioDiagnostic = payload;
      throw error;
    }
    return payload;
  }

  function jsonRequest(payload) {
    return {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    };
  }

  function setFeedback(message, isError = false) {
    const node = required("studio-feedback");
    node.textContent = message;
    node.dataset.state = isError ? "error" : "ok";
  }

  function setDraftStatus(message) {
    required("studio-draft-status").textContent = message;
  }

  function modeFromHash() {
    const value = new URLSearchParams(window.location.hash.replace(/^#/, "")).get("mode");
    return MODE_NAMES.includes(value) ? value : "answer";
  }

  function hashParameters() {
    return new URLSearchParams(window.location.hash.replace(/^#/, ""));
  }

  function selectedFromHash() {
    const parameters = hashParameters();
    const type = parameters.get("studio_type");
    const id = parameters.get("studio_id");
    return ["node", "measure", "question"].includes(type) && id ? { type, id } : null;
  }

  function writeHash(parameters, historyEntry) {
    const next = `#${parameters.toString()}`;
    if (next === window.location.hash) return;
    const method = historyEntry ? "pushState" : "replaceState";
    window.history[method]({}, "", next);
  }

  function setMode(mode, { historyEntry = true } = {}) {
    if (!MODE_NAMES.includes(mode)) return;
    for (const name of MODE_NAMES) {
      const button = byId(`app-mode-${name}`);
      if (button) button.setAttribute("aria-current", name === mode ? "page" : "false");
    }
    for (const panel of document.querySelectorAll("[data-app-mode-panel]")) {
      panel.hidden = !panel.dataset.appModePanel.split(/\s+/).includes(mode);
    }
    document.body.dataset.appMode = mode;
    const parameters = hashParameters();
    parameters.set("mode", mode);
    if (currentWorkspaceNodeId) parameters.set("node", currentWorkspaceNodeId);
    writeHash(parameters, historyEntry);
    if (mode === "studio") refreshStudio().catch(reportError);
  }

  function bindModeNavigation() {
    for (const mode of MODE_NAMES) {
      const button = byId(`app-mode-${mode}`);
      if (!button) continue;
      button.addEventListener("click", () => setMode(mode));
    }
    window.addEventListener("popstate", () => {
      pendingMainNodeRestore = hashParameters().get("node");
      selected = null;
      setMode(modeFromHash(), { historyEntry: false });
      const requestedTab = hashParameters().get("studio_tab");
      selectTab(STUDIO_TABS.includes(requestedTab) ? requestedTab : "structure", {
        historyEntry: false,
      });
      restoreMainContext();
    });
    document.addEventListener("workspace-state-rendered", (event) => {
      if (!event.detail || !event.detail.nodeId) return;
      currentWorkspaceNodeId = String(event.detail.nodeId);
      if (pendingMainNodeRestore && pendingMainNodeRestore !== currentWorkspaceNodeId) {
        restoreMainContext();
        return;
      }
      pendingMainNodeRestore = null;
      const parameters = hashParameters();
      parameters.set("node", currentWorkspaceNodeId);
      writeHash(parameters, false);
    });
    pendingMainNodeRestore = hashParameters().get("node");
    setMode(modeFromHash(), { historyEntry: false });
  }

  function reportError(error) {
    const preview = byId("studio-preview");
    if (preview && preview.dataset.requestState === "pending") {
      pending = null;
      preview.dataset.requestState = "error";
      preview.removeAttribute("data-workspace-revision");
      preview.removeAttribute("data-preview-fingerprint");
      const summary = byId("studio-preview-summary");
      const advanced = byId("studio-preview-advanced");
      const advancedContent = byId("studio-preview-advanced-content");
      if (summary) summary.textContent = "Studio preview request was rejected. Persisted state is unchanged.";
      if (advanced) advanced.open = false;
      if (advancedContent) advancedContent.replaceChildren();
      const apply = byId("studio-preview-apply");
      if (apply) apply.disabled = true;
    }
    const diagnostic = error && error.studioDiagnostic;
    const field = diagnostic && typeof diagnostic.field === "string" ? diagnostic.field : "";
    const message = diagnostic && typeof diagnostic.message === "string" ? diagnostic.message : "";
    const controlId = STUDIO_FIELD_CONTROLS[field];
    const control = controlId ? byId(controlId) : null;
    if (control && message && message.length <= 180
      && /^studio_[a-z_]+$/.test(String(diagnostic.code || ""))
      && diagnostic.classification === "blocker") {
      const form = control.closest("form");
      if (form) showFormErrors(form.id, [{ control, message }]);
      setFeedback(message, true);
      return;
    }
    console.error(error);
    setFeedback(error && error.message ? error.message : "Studio operation failed.", true);
  }

  function errorRegionForForm(formId) {
    return required(STUDIO_FORM_ERRORS[formId]);
  }

  function clearFormErrors(formId) {
    const form = required(formId);
    const region = errorRegionForForm(formId);
    region.replaceChildren();
    region.hidden = true;
    for (const control of form.querySelectorAll('[aria-invalid="true"]')) {
      control.removeAttribute("aria-invalid");
      if (control.dataset.studioDescriptionSaved === "true") {
        if (control.dataset.studioBaseDescription) {
          control.setAttribute("aria-describedby", control.dataset.studioBaseDescription);
        } else {
          control.removeAttribute("aria-describedby");
        }
        delete control.dataset.studioDescriptionSaved;
        delete control.dataset.studioBaseDescription;
      }
    }
  }

  function showFormErrors(formId, errors) {
    clearFormErrors(formId);
    invalidatePendingPreview("Correct the highlighted fields, then preview again. Persisted workspace is unchanged.");
    const region = errorRegionForForm(formId);
    const unique = [];
    const seen = new Set();
    for (const error of errors) {
      const key = `${error.control.id}:${error.message}`;
      if (seen.has(key)) continue;
      seen.add(key);
      unique.push(error);
    }
    const list = document.createElement("ul");
    for (const error of unique) {
      const item = document.createElement("li");
      item.textContent = error.message;
      list.append(item);
      error.control.setAttribute("aria-invalid", "true");
      if (error.control.dataset.studioDescriptionSaved !== "true") {
        error.control.dataset.studioDescriptionSaved = "true";
        error.control.dataset.studioBaseDescription = error.control.getAttribute("aria-describedby") || "";
      }
      const descriptions = new Set(
        `${error.control.dataset.studioBaseDescription || ""} ${region.id}`.trim().split(/\s+/).filter(Boolean),
      );
      error.control.setAttribute("aria-describedby", [...descriptions].join(" "));
    }
    region.append(element("p", "", "Correct these fields before preview:"), list);
    region.hidden = false;
    required("studio-preview-apply").disabled = true;
    if (unique.length) unique[0].control.focus();
    return false;
  }

  function addFieldError(errors, controlId, message) {
    errors.push({ control: required(controlId), message });
  }

  function validIntegerControl(control, { minimum = null, maximum = null } = {}) {
    const value = control.value.trim();
    if (!/^-?\d+$/.test(value)) return false;
    const number = Number(value);
    return Number.isSafeInteger(number)
      && (minimum === null || number >= minimum)
      && (maximum === null || number <= maximum);
  }

  function validateOptionalId(errors, controlId) {
    const value = required(controlId).value.trim();
    if (value && !STUDIO_ID_PATTERN.test(value)) {
      addFieldError(
        errors,
        controlId,
        "Use 1-64 lowercase letters, numbers, underscores, or hyphens; start with a letter or number.",
      );
    }
  }

  function titleCase(value) {
    return String(value || "").replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
  }

  function replaceOptions(select, entries, selectedValue = "") {
    select.replaceChildren();
    for (const [value, label] of entries) {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = label;
      select.append(option);
    }
    if ([...select.options].some((option) => option.value === selectedValue)) {
      select.value = selectedValue;
    }
  }

  function workspace() {
    return state && state.workspace ? state.workspace : null;
  }

  function nodeById(id) {
    return workspace() ? workspace().nodes.find((item) => item.id === id) : null;
  }

  function measureById(id) {
    return workspace() ? workspace().attributes.find((item) => item.id === id) : null;
  }

  function questionById(id) {
    return workspace() ? workspace().questions.find((item) => item.id === id) : null;
  }

  function lifecycleScopeSummary(operation) {
    if (!operation || !operation.kind) return "";
    let sourceNode = null;
    let destinationNode = null;
    if (operation.kind === "update_node" && operation.changes && operation.changes.parent_id) {
      const target = nodeById(operation.target_id);
      sourceNode = target ? nodeById(target.parent_id) : null;
      destinationNode = nodeById(operation.changes.parent_id);
    } else if (operation.kind === "update_question" && operation.changes && operation.changes.node_id) {
      const target = questionById(operation.target_id);
      sourceNode = target ? nodeById(target.node_id) : null;
      destinationNode = nodeById(operation.changes.node_id);
    } else if (operation.kind === "clone_subtree" && operation.options && operation.options.parent_id) {
      destinationNode = nodeById(operation.options.parent_id);
      return destinationNode
        ? `Cloned definitions will participate in the ${destinationNode.title} scorecard area; that destination and its ancestors are bound to this preview.`
        : "The clone destination scorecard area and its ancestors are bound to this preview.";
    }
    if (!sourceNode || !destinationNode || sourceNode.id === destinationNode.id) return "";
    return `Scorecard participation changes from ${sourceNode.title} to ${destinationNode.title}; both areas and their ancestors are bound to this preview.`;
  }

  function orderedHierarchyIds() {
    if (!workspace()) return [];
    const children = new Map();
    for (const node of workspace().nodes) {
      const key = node.parent_id || "__root__";
      if (!children.has(key)) children.set(key, []);
      children.get(key).push(node);
    }
    for (const values of children.values()) {
      values.sort((left, right) => Number(left.order || 0) - Number(right.order || 0) || left.title.localeCompare(right.title));
    }
    const result = [];
    const visit = (id) => {
      result.push(id);
      for (const child of children.get(id) || []) visit(child.id);
    };
    visit(workspace().human_id);
    return result;
  }

  function annotateMainHierarchy() {
    const buttons = [...document.querySelectorAll("#hierarchy .tree-node")];
    const ids = orderedHierarchyIds();
    buttons.forEach((button, index) => {
      if (ids[index]) button.dataset.nodeId = ids[index];
    });
  }

  function restoreMainContext() {
    if (!pendingMainNodeRestore || !workspace() || pendingMainNodeRestore === currentWorkspaceNodeId) return;
    annotateMainHierarchy();
    const button = [...document.querySelectorAll("#hierarchy .tree-node")]
      .find((item) => item.dataset.nodeId === pendingMainNodeRestore);
    if (button) button.click();
  }

  function nodeDepth(nodeId) {
    const seen = new Set();
    let depth = 0;
    let current = nodeById(nodeId);
    while (current && current.parent_id && !seen.has(current.id)) {
      seen.add(current.id);
      depth += 1;
      current = nodeById(current.parent_id);
    }
    return depth;
  }

  function renderTree() {
    const container = required("studio-tree");
    if (!workspace()) {
      container.textContent = "Loading hierarchy…";
      return;
    }
    const nodes = [...workspace().nodes].sort((left, right) => {
      const depthOrder = nodeDepth(left.id) - nodeDepth(right.id);
      if (depthOrder) return depthOrder;
      const parentOrder = String(left.parent_id || "").localeCompare(String(right.parent_id || ""));
      if (parentOrder) return parentOrder;
      return Number(left.order || 0) - Number(right.order || 0) || left.id.localeCompare(right.id);
    });
    const fragment = document.createDocumentFragment();
    for (const node of nodes) {
      const button = element("button", "secondary");
      button.type = "button";
      button.dataset.entityType = "node";
      button.dataset.entityId = node.id;
      button.setAttribute("aria-current", selected && selected.type === "node" && selected.id === node.id ? "true" : "false");
      button.style.paddingInlineStart = `${0.75 + nodeDepth(node.id) * 1.1}rem`;
      button.textContent = `${node.title} · ${titleCase(node.kind)}${node.archived ? " · archived" : ""}`;
      button.addEventListener("click", () => selectEntity("node", node.id));
      fragment.append(button);
    }
    container.replaceChildren(fragment);
  }

  function archivedState(type, value) {
    return type === "question" ? !value.active : Boolean(value.archived);
  }

  function searchableText(type, value) {
    const fields = type === "node"
      ? [value.id, value.kind, value.title, value.description, value.parent_id]
      : type === "measure"
        ? [value.id, value.title, value.description, value.concept_id, value.group, value.attribute_class, value.subject_scope]
        : [value.id, value.text, value.description, value.node_id, value.subject_scope, value.temporal_class, ...(value.tags || [])];
    return fields.filter((item) => item != null).join(" ").toLocaleLowerCase();
  }

  function renderDefinitionSearch() {
    if (!workspace()) return;
    const query = required("studio-search").value.trim().toLocaleLowerCase();
    const typeFilter = required("studio-filter-type").value;
    const stateFilter = required("studio-filter-state").value;
    const definitions = [
      ...workspace().nodes.map((value) => ({ type: "node", value })),
      ...workspace().attributes.map((value) => ({ type: "measure", value })),
      ...workspace().questions.map((value) => ({ type: "question", value })),
    ].filter(({ type, value }) => {
      if (typeFilter && type !== typeFilter) return false;
      const archived = archivedState(type, value);
      if (stateFilter === "live" && archived) return false;
      if (stateFilter === "archived" && !archived) return false;
      return !query || searchableText(type, value).includes(query);
    }).sort((left, right) => left.type.localeCompare(right.type) || left.value.id.localeCompare(right.value.id));

    const fragment = document.createDocumentFragment();
    for (const { type, value } of definitions) {
      const button = element("button", "studio-result secondary");
      button.type = "button";
      button.dataset.entityType = type;
      button.dataset.entityId = value.id;
      button.textContent = `${titleCase(type)} · ${value.title || value.text || value.id} · ${archivedState(type, value) ? "archived" : "live"}`;
      button.addEventListener("click", () => selectEntity(type, value.id));
      fragment.append(button);
    }
    if (!definitions.length) fragment.append(element("p", "muted", "No matching local definitions."));
    required("studio-search-results").replaceChildren(fragment);
    required("studio-search-summary").textContent = `${definitions.length} matching definition${definitions.length === 1 ? "" : "s"}, sorted by type and ID.`;
  }

  function populateDefinitionOptions() {
    if (!workspace()) return;
    const liveNodes = workspace().nodes.filter((item) => !item.archived);
    const parentEntries = [["", "Choose parent"], ...liveNodes.map((item) => [item.id, `${item.title} (${item.kind})`])];
    replaceOptions(required("studio-node-parent"), parentEntries, required("studio-node-parent").value);
    replaceOptions(required("studio-question-node"), [["", "Choose node"], ...liveNodes.map((item) => [item.id, item.title])], required("studio-question-node").value);
    replaceOptions(required("studio-bulk-target-node"), [["", "Choose destination"], ...liveNodes.map((item) => [item.id, item.title])], required("studio-bulk-target-node").value);
    const currentTemplateParent = required("studio-template-parent").value || (liveNodes.some((item) => item.id === "projects") ? "projects" : liveNodes[0]?.id || "");
    replaceOptions(required("studio-template-parent"), liveNodes.map((item) => [item.id, `${item.title} (${item.kind})`]), currentTemplateParent);
  }

  function clearSelection() {
    selected = null;
    required("studio-selected-entity").textContent = "No existing definition selected.";
    renderTree();
  }

  function selectEntity(type, id, { historyEntry = true, revealTab = true } = {}) {
    selected = { type, id };
    const documentValue = type === "node" ? nodeById(id) : type === "measure" ? measureById(id) : questionById(id);
    if (!documentValue) return;
    required("studio-selected-entity").textContent = `${titleCase(type)}: ${documentValue.title || documentValue.text || id} · ${id}`;
    if (type === "node") fillNodeForm(documentValue);
    if (type === "measure") fillMeasureForm(documentValue);
    if (type === "question") fillQuestionForm(documentValue);
    const entityTab = type === "node" ? "structure" : type === "measure" ? "measures" : "questions";
    if (revealTab) selectTab(entityTab, { historyEntry: false, updateHash: false });
    renderTree();
    const parameters = hashParameters();
    parameters.set("mode", "studio");
    parameters.set("studio_type", type);
    parameters.set("studio_id", id);
    if (revealTab) parameters.set("studio_tab", entityTab);
    writeHash(parameters, historyEntry);
  }

  function configureIdControl(controlId, existing) {
    const control = required(controlId);
    const details = control.closest("[data-studio-advanced-id]");
    control.readOnly = existing;
    if (details) {
      details.open = false;
      const summary = details.querySelector("summary");
      if (summary) summary.textContent = existing
        ? "Advanced: durable technical ID (read-only)"
        : "Advanced: durable technical ID (optional)";
      const help = byId(`${controlId}-help`);
      if (help) help.textContent = existing
        ? "This durable technical reference is read-only. Ordinary edits preserve it."
        : "Leave blank to generate an ID from the authored title or question. A manual ID becomes a durable technical reference and cannot be changed after creation.";
    }
  }

  function setControlDisabled(controlId, disabled) {
    const control = required(controlId);
    if (control.dataset.studioTabDisabled === "true") {
      control.dataset.studioWasDisabled = disabled ? "true" : "false";
      control.disabled = true;
    } else {
      control.disabled = disabled;
    }
  }

  function fillNodeForm(node) {
    required("studio-node-id").value = node.id;
    configureIdControl("studio-node-id", true);
    required("studio-node-kind").value = node.kind;
    setControlDisabled("studio-node-kind", true);
    required("studio-node-title").value = node.title;
    required("studio-node-description").value = node.description || "";
    required("studio-node-parent").value = node.parent_id || "";
    required("studio-node-order").value = String(node.order || 0);
    required("studio-node-archive").hidden = Boolean(node.archived);
    required("studio-node-restore").hidden = !node.archived;
    required("studio-node-clone").hidden = !["project", "category"].includes(node.kind);
  }

  function fillMeasureForm(measure) {
    required("studio-measure-id").value = measure.id;
    configureIdControl("studio-measure-id", true);
    required("studio-measure-title").value = measure.title;
    required("studio-measure-description").value = measure.description || "";
    required("studio-measure-concept-id").value = measure.concept_id || measure.id;
    required("studio-measure-group").value = measure.group || "";
    required("studio-measure-order").value = String(measure.order || 0);
    required("studio-measure-class").value = measure.attribute_class;
    required("studio-measure-scope").value = measure.subject_scope;
    required("studio-measure-low-label").value = measure.low_label;
    required("studio-measure-high-label").value = measure.high_label;
    required("studio-measure-archive").hidden = Boolean(measure.archived);
    required("studio-measure-restore").hidden = !measure.archived;
  }

  function fillQuestionForm(question) {
    required("studio-question-id").value = question.id;
    configureIdControl("studio-question-id", true);
    required("studio-question-node").value = question.node_id;
    required("studio-question-text").value = question.text;
    required("studio-question-description").value = question.description || "";
    required("studio-question-tags").value = (question.tags || []).join(", ");
    required("studio-question-order").value = String(question.order || 0);
    required("studio-question-scope").value = question.subject_scope;
    required("studio-question-temporal-class").value = question.temporal_class;
    required("studio-question-cadence").value = question.review_cadence_days == null ? "" : String(question.review_cadence_days);
    required("studio-question-true-label").value = question.true_answer_text || "";
    required("studio-question-false-label").value = question.false_answer_text || "";
    contributions = (question.contributions || []).map((item) => ({ ...item }));
    required("studio-question-duplicate-id").value = `${question.id}_copy`;
    required("studio-question-archive").hidden = !question.active;
    required("studio-question-restore").hidden = question.active;
    renderContributions();
  }

  function clearForms({ revealStructure = false, clearHistorySelection = false } = {}) {
    selected = null;
    for (const id of ["studio-node-id", "studio-measure-id", "studio-question-id"]) {
      configureIdControl(id, false);
      required(id).value = "";
    }
    setControlDisabled("studio-node-kind", false);
    required("studio-node-kind").value = "category";
    for (const id of [
      "studio-node-title", "studio-node-description", "studio-measure-title", "studio-measure-description",
      "studio-measure-concept-id", "studio-measure-group", "studio-measure-low-label", "studio-measure-high-label",
      "studio-question-text", "studio-question-description", "studio-question-tags", "studio-question-true-label",
      "studio-question-false-label",
    ]) required(id).value = "";
    required("studio-node-order").value = "0";
    required("studio-measure-order").value = "0";
    required("studio-question-order").value = "0";
    required("studio-question-cadence").value = "";
    contributions = [];
    renderContributions();
    for (const formId of ["studio-node-form", "studio-measure-form", "studio-question-form"]) {
      clearFormErrors(formId);
    }
    clearPending();
    clearSelection();
    if (revealStructure) selectTab("structure", { updateHash: false });
    if (clearHistorySelection) {
      const parameters = hashParameters();
      parameters.set("mode", "studio");
      parameters.set("studio_tab", "structure");
      parameters.delete("studio_type");
      parameters.delete("studio_id");
      writeHash(parameters, true);
    }
  }

  function contributionTemplate(index = contributions.length) {
    const projectMeasure = workspace() ? workspace().attributes.find((item) => !item.archived) : null;
    return {
      attribute_id: projectMeasure ? projectMeasure.id : "",
      true_points: index === 0 ? 2 : 1,
      false_points: index === 0 ? -2 : -1,
      role: index === 0 ? "primary" : "secondary",
      rationale: "",
      true_explanation: "",
      false_explanation: "",
    };
  }

  function contributionInput(label, field, value, type = "text") {
    const wrapper = document.createElement("label");
    wrapper.textContent = label;
    const input = document.createElement("input");
    input.type = type;
    input.dataset.field = field;
    input.value = String(value ?? "");
    if (type === "number") input.step = "0.5";
    wrapper.append(input);
    return wrapper;
  }

  function contributionSelect(label, field, entries, value) {
    const wrapper = document.createElement("label");
    wrapper.textContent = label;
    const select = document.createElement("select");
    select.dataset.field = field;
    for (const [optionValue, optionLabel] of entries) {
      const option = document.createElement("option");
      option.value = optionValue;
      option.textContent = optionLabel;
      select.append(option);
    }
    select.value = String(value ?? "");
    wrapper.append(select);
    return wrapper;
  }

  function renderContributions() {
    const container = required("studio-question-contributions");
    const fragment = document.createDocumentFragment();
    contributions.forEach((contribution, index) => {
      const card = element("article", "studio-contribution");
      card.dataset.contributionIndex = String(index);
      const heading = element("div", "studio-contribution-heading");
      heading.append(element("strong", "", `Contribution ${index + 1}`));
      const remove = element("button", "secondary", "Remove");
      remove.type = "button";
      remove.addEventListener("click", () => {
        syncContributionsFromDom();
        contributions.splice(index, 1);
        renderContributions();
        renderLiveMeaningPreview();
      });
      heading.append(remove);
      card.append(heading);
      const measureEntries = [["", "Choose measure"], ...(workspace() ? workspace().attributes.filter((item) => !item.archived).map((item) => [item.id, `${item.title} · ${item.subject_scope} · ${item.attribute_class}`]) : [])];
      card.append(
        contributionSelect("Measure", "attribute_id", measureEntries, contribution.attribute_id),
        contributionSelect("Role", "role", [["primary", "Primary"], ["secondary", "Secondary"]], contribution.role),
        contributionInput("True points", "true_points", contribution.true_points, "number"),
        contributionInput("False points", "false_points", contribution.false_points, "number"),
        contributionInput("Rationale", "rationale", contribution.rationale),
        contributionInput("True explanation", "true_explanation", contribution.true_explanation),
        contributionInput("False explanation", "false_explanation", contribution.false_explanation),
      );
      for (const input of card.querySelectorAll("input, select")) {
        input.id = `studio-question-contribution-${index}-${input.dataset.field}`;
        input.addEventListener("input", renderLiveMeaningPreview);
        input.addEventListener("change", renderLiveMeaningPreview);
      }
      fragment.append(card);
    });
    if (!contributions.length) fragment.append(element("p", "muted", "No contributions yet. Add an explicit primary contribution for normal new questions."));
    container.replaceChildren(fragment);
  }

  function syncContributionsFromDom() {
    const cards = [...required("studio-question-contributions").querySelectorAll("[data-contribution-index]")];
    if (!cards.length) return;
    contributions = cards.map((card) => {
      const read = (field) => card.querySelector(`[data-field='${field}']`).value;
      return {
        attribute_id: read("attribute_id"),
        true_points: Number(read("true_points")),
        false_points: Number(read("false_points")),
        role: read("role"),
        rationale: read("rationale").trim(),
        true_explanation: read("true_explanation").trim(),
        false_explanation: read("false_explanation").trim(),
      };
    });
  }

  function tagsFromInput(value) {
    return [...new Set(String(value || "").split(",").map((item) => item.trim()).filter(Boolean))];
  }

  function requiredScopeForNode(nodeId) {
    let current = nodeById(nodeId);
    const visited = new Set();
    while (current && !visited.has(current.id)) {
      if (current.kind === "project") return "project";
      if (current.id === "portfolio_review") return "portfolio";
      if (current.id === "personal_profile") return "person";
      visited.add(current.id);
      current = current.parent_id ? nodeById(current.parent_id) : null;
    }
    return null;
  }

  function validateNodeForm() {
    const formId = "studio-node-form";
    clearFormErrors(formId);
    const errors = [];
    const kind = required("studio-node-kind").value;
    const title = required("studio-node-title").value.trim();
    const parent = nodeById(required("studio-node-parent").value);
    const allowedParents = {
      domain: new Set(["human", "domain"]),
      project: new Set(["human", "domain"]),
      category: new Set(["human", "domain", "project", "category"]),
    };
    validateOptionalId(errors, "studio-node-id");
    if (!allowedParents[kind]) addFieldError(errors, "studio-node-kind", "Choose a supported structure kind.");
    if (!title) addFieldError(errors, "studio-node-title", "Enter a title.");
    if (!parent || parent.archived || !allowedParents[kind]?.has(parent.kind)) {
      addFieldError(errors, "studio-node-parent", "Choose a legal parent.");
    }
    if (selected && selected.type === "node" && parent) {
      let current = parent;
      const visited = new Set();
      while (current && !visited.has(current.id)) {
        if (current.id === selected.id) {
          addFieldError(errors, "studio-node-parent", "Choose a parent outside this definition's descendants.");
          break;
        }
        visited.add(current.id);
        current = current.parent_id ? nodeById(current.parent_id) : null;
      }
    }
    if (!validIntegerControl(required("studio-node-order"))) {
      addFieldError(errors, "studio-node-order", "Enter a whole-number order.");
    }
    return errors.length ? showFormErrors(formId, errors) : true;
  }

  function validateMeasureForm() {
    const formId = "studio-measure-form";
    clearFormErrors(formId);
    const errors = [];
    const classScope = {
      operating_capacity: "person",
      personal_disposition: "person",
      project_health: "project",
      portfolio_fit: "portfolio",
      relationship_fit: "relationship",
    };
    const attributeClass = required("studio-measure-class").value;
    const subjectScope = required("studio-measure-scope").value;
    validateOptionalId(errors, "studio-measure-id");
    if (!required("studio-measure-title").value.trim()) addFieldError(errors, "studio-measure-title", "Enter a title.");
    if (!STUDIO_ID_PATTERN.test(required("studio-measure-concept-id").value.trim())) {
      addFieldError(errors, "studio-measure-concept-id", "Enter a concept family ID using lowercase letters, numbers, underscores, or hyphens.");
    }
    if (!required("studio-measure-group").value.trim()) addFieldError(errors, "studio-measure-group", "Enter a display group.");
    if (!classScope[attributeClass]) addFieldError(errors, "studio-measure-class", "Choose a supported measure class.");
    if (classScope[attributeClass] !== subjectScope) {
      addFieldError(errors, "studio-measure-scope", "Choose the subject scope that matches the measure class.");
    }
    if (!required("studio-measure-low-label").value.trim()) addFieldError(errors, "studio-measure-low-label", "Enter the low-end meaning.");
    if (!required("studio-measure-high-label").value.trim()) addFieldError(errors, "studio-measure-high-label", "Enter the high-end meaning.");
    if (!validIntegerControl(required("studio-measure-order"))) {
      addFieldError(errors, "studio-measure-order", "Enter a whole-number order.");
    }
    return errors.length ? showFormErrors(formId, errors) : true;
  }

  function validateQuestionForm() {
    const formId = "studio-question-form";
    clearFormErrors(formId);
    const errors = [];
    const destination = nodeById(required("studio-question-node").value);
    const subjectScope = required("studio-question-scope").value;
    const temporalClass = required("studio-question-temporal-class").value;
    const supportedScopes = new Set(["person", "project", "portfolio", "relationship"]);
    const supportedTemporalClasses = new Set(["current_state", "current_habit", "persistent_tendency", "periodic_review", "milestone", "event_observation"]);
    const classScopes = {
      operating_capacity: "person",
      personal_disposition: "person",
      project_health: "project",
      portfolio_fit: "portfolio",
      relationship_fit: "relationship",
    };
    validateOptionalId(errors, "studio-question-id");
    if (!destination || destination.archived) addFieldError(errors, "studio-question-node", "Choose a destination node.");
    if (!required("studio-question-text").value.trim()) addFieldError(errors, "studio-question-text", "Enter a question.");
    if (!supportedScopes.has(subjectScope)) addFieldError(errors, "studio-question-scope", "Choose a subject scope.");
    const requiredScope = destination ? requiredScopeForNode(destination.id) : null;
    if (requiredScope && requiredScope !== subjectScope) {
      addFieldError(errors, "studio-question-scope", "Choose the subject scope that matches the destination.");
    }
    if (!supportedTemporalClasses.has(temporalClass)) addFieldError(errors, "studio-question-temporal-class", "Choose a temporal class.");
    if (!validIntegerControl(required("studio-question-order"))) {
      addFieldError(errors, "studio-question-order", "Enter a whole-number order.");
    }
    const cadence = required("studio-question-cadence");
    if (cadence.value.trim() && !validIntegerControl(cadence, { minimum: 1, maximum: 3650 })) {
      addFieldError(errors, "studio-question-cadence", "Enter a whole-number cadence from 1 to 3650 days, or leave it blank.");
    }

    const seenMeasures = new Set();
    for (const card of required("studio-question-contributions").querySelectorAll("[data-contribution-index]")) {
      const measureControl = card.querySelector("[data-field='attribute_id']");
      const roleControl = card.querySelector("[data-field='role']");
      const trueControl = card.querySelector("[data-field='true_points']");
      const falseControl = card.querySelector("[data-field='false_points']");
      const measure = measureById(measureControl.value);
      if (!measure || measure.archived) {
        errors.push({ control: measureControl, message: "Choose an available measure for this contribution." });
      } else if (measure.subject_scope !== subjectScope || classScopes[measure.attribute_class] !== subjectScope) {
        errors.push({ control: measureControl, message: "Choose a measure whose scope matches the question." });
      }
      if (measureControl.value && seenMeasures.has(measureControl.value)) {
        errors.push({ control: measureControl, message: "Choose each measure only once per question." });
      }
      if (measureControl.value) seenMeasures.add(measureControl.value);
      if (!["primary", "secondary"].includes(roleControl.value)) {
        errors.push({ control: roleControl, message: "Choose a primary or secondary contribution role." });
      }
      for (const control of [trueControl, falseControl]) {
        if (!control.value.trim() || !Number.isFinite(Number(control.value))) {
          errors.push({ control, message: "Enter finite True and False points for each contribution." });
        }
      }
    }
    return errors.length ? showFormErrors(formId, errors) : true;
  }

  function nodeDraft() {
    return {
      id: required("studio-node-id").value.trim(),
      kind: required("studio-node-kind").value,
      title: required("studio-node-title").value.trim(),
      description: required("studio-node-description").value.trim(),
      parent_id: required("studio-node-parent").value,
      order: Number(required("studio-node-order").value || 0),
    };
  }

  function measureDraft() {
    return {
      id: required("studio-measure-id").value.trim(),
      title: required("studio-measure-title").value.trim(),
      description: required("studio-measure-description").value.trim(),
      concept_id: required("studio-measure-concept-id").value.trim(),
      group: required("studio-measure-group").value.trim(),
      order: Number(required("studio-measure-order").value || 0),
      attribute_class: required("studio-measure-class").value,
      subject_scope: required("studio-measure-scope").value,
      low_label: required("studio-measure-low-label").value.trim(),
      high_label: required("studio-measure-high-label").value.trim(),
    };
  }

  function questionDraft() {
    syncContributionsFromDom();
    return {
      id: required("studio-question-id").value.trim(),
      node_id: required("studio-question-node").value,
      text: required("studio-question-text").value.trim(),
      description: required("studio-question-description").value.trim(),
      tags: tagsFromInput(required("studio-question-tags").value),
      order: Number(required("studio-question-order").value || 0),
      active: selected && selected.type === "question" ? Boolean(questionById(selected.id).active) : true,
      subject_scope: required("studio-question-scope").value,
      temporal_class: required("studio-question-temporal-class").value,
      review_cadence_days: required("studio-question-cadence").value === "" ? null : Number(required("studio-question-cadence").value),
      true_answer_text: required("studio-question-true-label").value.trim(),
      false_answer_text: required("studio-question-false-label").value.trim(),
      contributions: contributions.map((item) => ({ ...item })),
    };
  }

  function studioOperation(kind, payload, targetIds = []) {
    return { kind, target_ids: targetIds, payload, options: {} };
  }

  function lifecycleOperation(kind, targetId, changes = {}, options = {}) {
    return { operation_version: "1.0", kind, target_id: targetId, changes, options };
  }

  function renderLiveMeaningPreview() {
    const container = required("studio-live-meaning-preview");
    if (!workspace()) return;
    syncContributionsFromDom();
    const rows = [];
    const draft = questionDraft();
    rows.push("Hypothetical Studio draft — persisted workspace truth is unchanged.");
    rows.push(`Scope: ${titleCase(draft.subject_scope)} · temporal class: ${titleCase(draft.temporal_class)}${draft.review_cadence_days ? ` · cadence ${draft.review_cadence_days} days` : ""}`);
    if (!draft.contributions.length) rows.push("No score contribution configured.");
    for (const contribution of draft.contributions) {
      const measure = measureById(contribution.attribute_id);
      rows.push(`${titleCase(contribution.role)} → ${measure ? measure.title : contribution.attribute_id || "unselected measure"}: True ${contribution.true_points}; False ${contribution.false_points}. ${contribution.rationale || "Rationale missing."}`);
    }
    const primaryCount = draft.contributions.filter((item) => item.role === "primary").length;
    if (primaryCount !== 1) rows.push(`Authoring warning: expected one primary contribution; found ${primaryCount}.`);
    const duplicates = draft.contributions.map((item) => item.attribute_id).filter((value, index, all) => value && all.indexOf(value) !== index);
    if (duplicates.length) rows.push(`Authoring error: duplicate measure target ${duplicates[0]}.`);
    container.replaceChildren(...rows.map((row) => element("p", "", row)));
    setDraftStatus("Draft changed locally. Preview before apply; no persisted definition has changed.");
  }

  function validateStudioPreview(preview, operation) {
    const operationKind = operation && operation.kind;
    const fingerprint = preview && preview.fingerprint;
    const previewOperationKind = preview && preview.operation && preview.operation.kind;
    if (!preview || preview.hypothetical !== true || !Number.isInteger(preview.workspace_revision)
      || preview.workspace_revision < 1 || !/^[A-F0-9]{64}$/.test(fingerprint || "")
      || previewOperationKind !== operationKind || !Number.isInteger(preview.responses_revision)
      || !Array.isArray(preview.affected_question_ids)
      || !Array.isArray(preview.affected_follow_through_record_ids)
      || !Array.isArray(preview.affected_snapshot_ids)
      || !Array.isArray(preview.installed_pack_impacts)
      || !Array.isArray(preview.changed_definition_ids)) {
      throw new Error("Studio preview response was incomplete or did not match the submitted operation.");
    }
    const requestedTargets = [...(operation.target_ids || [])].sort();
    const previewTargets = [...(preview.operation.target_ids || [])].sort();
    if (JSON.stringify(requestedTargets) !== JSON.stringify(previewTargets)) {
      throw new Error("Studio preview response did not match the selected definitions.");
    }
    const expectedId = operation && operation.payload && operation.payload.id;
    const createdIds = operationKind === "create_node" ? preview.created_node_ids
      : operationKind === "create_measure" ? preview.created_measure_ids
        : operationKind === "create_question" ? preview.created_question_ids : null;
    const expectedMode = expectedId && String(expectedId).trim() ? "manual" : "automatic";
    if (createdIds !== null && (!Array.isArray(createdIds) || createdIds.length !== 1
      || !STUDIO_ID_PATTERN.test(createdIds[0])
      || (expectedMode === "manual" && !createdIds.includes(expectedId))
      || preview.operation.id_mode !== expectedMode)) {
      throw new Error("Studio preview response omitted the definition requested for creation.");
    }
  }

  function beginStudioPreview(operation) {
    pending = null;
    const container = required("studio-preview");
    container.dataset.requestState = "pending";
    container.dataset.operationKind = operation.kind || "";
    container.removeAttribute("data-workspace-revision");
    container.removeAttribute("data-preview-fingerprint");
    required("studio-preview-summary").textContent = "Requesting a hypothetical Studio preview. Persisted state is unchanged.";
    required("studio-preview-advanced-content").replaceChildren();
    required("studio-preview-advanced").open = false;
    required("studio-preview-apply").disabled = true;
    setDraftStatus("Studio preview request pending. Apply remains unavailable until the exact preview is validated.");
  }

  function renderPreview(preview, source, operation = null) {
    const container = required("studio-preview");
    const createdNodes = preview.created_node_ids || [];
    const createdMeasures = preview.created_measure_ids || [];
    const createdQuestions = preview.created_question_ids || [];
    const affectedNodes = preview.affected_node_ids || [];
    const affectedMeasures = preview.affected_measure_ids || [];
    const affectedQuestions = preview.affected_question_ids || [];
    const answeredQuestions = preview.current_answered_question_ids || preview.current_response_question_ids || [];
    const answerEvents = preview.answer_event_count ?? preview.historical_event_count ?? 0;
    const reviewSessions = preview.review_session_count ?? preview.historical_session_count ?? 0;
    const reviewQueues = preview.affected_review_queues || [];
    const scorecardScopes = preview.affected_scorecard_scope_ids || preview.affected_scorecard_node_ids || [];
    const followRecords = preview.affected_follow_through_record_ids || [];
    const followEvents = preview.affected_follow_through_event_count || 0;
    const snapshots = preview.affected_snapshot_ids || [];
    const packImpacts = preview.installed_pack_impacts || [];
    const blockerCodes = preview.structural_blocker_codes || [];
    const summaryLines = ["Hypothetical Studio preview; persisted state is unchanged."];
    if (createdNodes.length || createdMeasures.length || createdQuestions.length) {
      summaryLines.push(`Definitions to create: ${createdNodes.length} node(s), ${createdMeasures.length} measure(s), and ${createdQuestions.length} question(s).`);
      const exactCreatedIds = [...createdNodes, ...createdMeasures, ...createdQuestions];
      const idMode = preview.operation && preview.operation.id_mode === "manual" ? "manual override" : "generated automatically";
      summaryLines.push(`Definition ID to create (${idMode}): ${exactCreatedIds.join(", ")}.`);
      summaryLines.push("New definitions have no prior answers, answer events, review sessions, snapshots, provenance, or follow-through history.");
    }
    if (affectedNodes.length || affectedMeasures.length || affectedQuestions.length) {
      summaryLines.push(`Definitions affected: ${affectedNodes.length} node(s), ${affectedMeasures.length} measure(s), and ${affectedQuestions.length} question(s).`);
    }
    const scopeSummary = lifecycleScopeSummary(operation);
    if (scopeSummary) summaryLines.push(scopeSummary);
    summaryLines.push(`${answeredQuestions.length} currently answered question(s) affected; ${answerEvents} historical answer event(s) and ${reviewSessions} review session(s) remain preserved.`);
    summaryLines.push(`${reviewQueues.length} review queue state(s) and ${scorecardScopes.length} scorecard area(s) may reflect the definition change.`);
    summaryLines.push(`${followRecords.length} linked follow-through record(s) and ${followEvents} follow-through event(s) remain preserved.`);
    summaryLines.push(`${snapshots.length} relevant immutable snapshot(s) remain preserved.`);
    if (packImpacts.length) {
      const divergenceCount = packImpacts.filter((item) => item.status_before !== item.expected_status_after || item.expected_status_after === "user-diverged").length;
      summaryLines.push(`${packImpacts.length} installed-pack provenance record(s) are affected; ${divergenceCount} are expected to report local divergence.`);
      summaryLines.push("Installed definitions will not be overwritten or updated automatically.");
    } else {
      summaryLines.push("No installed-pack provenance record is affected.");
    }
    summaryLines.push(preview.backup_recommended ? "A complete backup is recommended before apply." : "A backup is not specifically required for this operation.");
    summaryLines.push(preview.reversible_by_restore ? "Archive/restore can reverse the definition state." : "This operation is not represented as reversible by archive/restore.");
    for (const warning of preview.warnings || []) summaryLines.push(`Warning: ${warning}`);
    if (blockerCodes.length) summaryLines.push(`Apply is blocked by ${blockerCodes.length} structural issue(s).`);
    required("studio-preview-summary").replaceChildren(...summaryLines.map((row) => element("p", "", row)));

    const advancedLines = [];
    const ids = (label, values) => advancedLines.push(`${label}: ${(values || []).join(", ") || "none"}`);
    advancedLines.push(`Workspace revision: ${preview.workspace_revision}`);
    advancedLines.push(`Response revision: ${preview.responses_revision ?? "not supplied"}`);
    advancedLines.push(`Follow-through revision: ${preview.follow_through_revision ?? "none"}`);
    advancedLines.push(`Preview fingerprint: ${preview.fingerprint}`);
    ids("Created node IDs", createdNodes);
    ids("Created measure IDs", createdMeasures);
    ids("Created question IDs", createdQuestions);
    ids("Affected node IDs", affectedNodes);
    ids("Affected measure IDs", affectedMeasures);
    ids("Affected question IDs", affectedQuestions);
    ids("Current answered question IDs", answeredQuestions);
    ids("Affected review question IDs", preview.affected_review_question_ids || []);
    ids("Affected scorecard scope IDs", scorecardScopes);
    ids("Follow-through record IDs", followRecords);
    ids("Linked baseline snapshot IDs", preview.linked_baseline_snapshot_ids || []);
    ids("Linked follow-up snapshot IDs", preview.linked_follow_up_snapshot_ids || []);
    ids("Relevant immutable snapshot IDs", snapshots);
    if (preview.snapshot_inventory_fingerprint) advancedLines.push(`Snapshot inventory fingerprint: ${preview.snapshot_inventory_fingerprint}`);
    ids("Pack installation IDs", preview.affected_installed_pack_installation_ids || packImpacts.map((item) => item.installation_id));
    ids("Pack IDs", preview.affected_installed_pack_ids || packImpacts.map((item) => item.pack_id));
    ids("Changed definition IDs", preview.changed_definition_ids || []);
    for (const item of packImpacts) advancedLines.push(`Pack status: ${item.status_before} -> ${item.expected_status_after}`);
    ids("Structural warning codes", preview.structural_warning_codes || []);
    ids("Structural blocker codes", blockerCodes);
    required("studio-preview-advanced-content").replaceChildren(...advancedLines.map((row) => element("p", "", row)));
    required("studio-preview-advanced").open = false;
    container.dataset.requestState = "ready";
    container.dataset.operationKind = operation ? operation.kind : "lifecycle";
    container.dataset.workspaceRevision = String(preview.workspace_revision);
    container.dataset.previewFingerprint = preview.fingerprint;
    required("studio-preview-apply").disabled = blockerCodes.length > 0;
    setDraftStatus("Preview ready. Applying still requires the exact revision and preview fingerprint.");
  }

  async function previewStudio(operation) {
    beginStudioPreview(operation);
    const preview = await api("/api/studio/preview", jsonRequest({ operation }));
    validateStudioPreview(preview, operation);
    pending = { source: "studio", operation, preview };
    renderPreview(preview, "studio", operation);
    return preview;
  }

  async function previewLifecycle(operation) {
    beginStudioPreview(operation);
    const preview = await api("/api/lifecycle/preview", jsonRequest({ operation }));
    if (!preview || !Number.isInteger(preview.workspace_revision)
      || !Number.isInteger(preview.responses_revision)
      || !/^[A-F0-9]{64}$/.test(preview.fingerprint || "")) {
      throw new Error("Lifecycle preview response was incomplete.");
    }
    pending = { source: "lifecycle", operation, preview };
    renderPreview(preview, "lifecycle", operation);
    return preview;
  }

  function clearPending() {
    pending = null;
    const container = required("studio-preview");
    required("studio-preview-summary").textContent = "No pending Studio preview.";
    required("studio-preview-advanced-content").replaceChildren();
    required("studio-preview-advanced").open = false;
    container.dataset.requestState = "idle";
    container.dataset.operationKind = "";
    container.removeAttribute("data-workspace-revision");
    container.removeAttribute("data-preview-fingerprint");
    required("studio-preview-apply").disabled = true;
  }

  function invalidatePendingPreview(message) {
    if (pending || required("studio-preview").dataset.requestState !== "idle") clearPending();
    setDraftStatus(message);
  }

  async function applyPending() {
    if (!pending) return;
    if (pending.source === "studio") {
      await api("/api/studio/apply", jsonRequest({
        operation: pending.operation,
        expected_revision: pending.preview.workspace_revision,
        preview_fingerprint: pending.preview.fingerprint,
      }));
    } else {
      await api("/api/lifecycle/apply", jsonRequest({
        operation: pending.operation,
        expected_revision: pending.preview.workspace_revision,
        preview_fingerprint: pending.preview.fingerprint,
      }));
    }
    clearPending();
    setFeedback("Previewed definition change applied. Refreshing current persisted workspace.");
    await refreshStudio();
    if (typeof window.loadState === "function") window.loadState();
  }

  async function previewNode({ create = false } = {}) {
    if (!validateNodeForm()) return null;
    const draft = nodeDraft();
    if (create || !selected || selected.type !== "node") return previewStudio(studioOperation("create_node", draft));
    const { id, kind: _kind, ...changes } = draft;
    return previewLifecycle(lifecycleOperation("update_node", id, changes));
  }

  async function previewMeasure({ create = false } = {}) {
    if (!validateMeasureForm()) return null;
    const draft = measureDraft();
    if (create || !selected || selected.type !== "measure") return previewStudio(studioOperation("create_measure", draft));
    const current = measureById(selected.id);
    const { id, attribute_class, subject_scope, ...changes } = draft;
    if (current.attribute_class !== attribute_class || current.subject_scope !== subject_scope) {
      throw new Error("Existing measure class and subject scope are immutable in ordinary Studio edits. Create a new measure and deliberately retarget questions instead.");
    }
    return previewLifecycle(lifecycleOperation("update_measure", id, changes));
  }

  async function previewQuestion({ create = false } = {}) {
    if (!validateQuestionForm()) return null;
    const draft = questionDraft();
    if (create || !selected || selected.type !== "question") return previewStudio(studioOperation("create_question", draft));
    const { id, active: _active, ...changes } = draft;
    return previewLifecycle(lifecycleOperation("update_question", id, changes));
  }

  async function archiveSelected(restore = false) {
    if (!selected) throw new Error("Select an existing definition first.");
    const kind = selected.type === "node"
      ? (restore ? "restore_node" : "archive_node")
      : selected.type === "measure"
        ? (restore ? "restore_measure" : "archive_measure")
        : (restore ? "restore_question" : "archive_question");
    return previewLifecycle(lifecycleOperation(kind, selected.id));
  }

  async function cloneSelectedNode() {
    if (!selected || selected.type !== "node") throw new Error("Select a project or category first.");
    const node = nodeById(selected.id);
    if (!["project", "category"].includes(node.kind)) throw new Error("Only project/category subtrees can be cloned.");
    return previewLifecycle(lifecycleOperation("clone_subtree", node.id, {}, { title: `${node.title} Copy` }));
  }

  async function duplicateSelectedQuestion() {
    if (!selected || selected.type !== "question") throw new Error("Select an existing question first.");
    const newId = required("studio-question-duplicate-id").value.trim();
    if (!newId) throw new Error("Enter an explicit ID for the duplicate question.");
    return previewStudio(studioOperation("duplicate_questions", {
      id_map: { [selected.id]: newId },
      node_id: required("studio-question-node").value,
    }, [selected.id]));
  }

  function selectedQuestionArray() {
    return [...selectedQuestionIds].sort();
  }

  function renderQuestionBulkList() {
    const list = required("studio-bulk-list");
    const fragment = document.createDocumentFragment();
    if (!workspace()) return;
    const query = required("studio-bulk-search").value.trim().toLocaleLowerCase();
    const stateFilter = required("studio-bulk-state").value;
    const questions = [...workspace().questions].filter((question) => {
      if (stateFilter === "active" && !question.active) return false;
      if (stateFilter === "inactive" && question.active) return false;
      return !query || searchableText("question", question).includes(query);
    }).sort((left, right) => left.node_id.localeCompare(right.node_id) || Number(left.order || 0) - Number(right.order || 0) || left.id.localeCompare(right.id));
    for (const question of questions) {
      const label = element("label", "studio-checkbox-row");
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.value = question.id;
      checkbox.checked = selectedQuestionIds.has(question.id);
      checkbox.addEventListener("change", () => {
        if (checkbox.checked) selectedQuestionIds.add(question.id);
        else selectedQuestionIds.delete(question.id);
        required("studio-bulk-selected-count").textContent = String(selectedQuestionIds.size);
        invalidatePendingPreview("Bulk selection changed. Preview the exact selection again before apply.");
      });
      label.append(checkbox, document.createTextNode(`${question.text} · ${question.node_id} · ${question.active ? "active" : "inactive / restorable"}`));
      fragment.append(label);
    }
    if (!questions.length) fragment.append(element("p", "muted", "No questions match this local filter."));
    list.replaceChildren(fragment);
    required("studio-bulk-selected-count").textContent = String(selectedQuestionIds.size);
  }

  async function previewBulkMove() {
    const targetIds = selectedQuestionArray();
    if (!targetIds.length) throw new Error("Select at least one question.");
    return previewStudio(studioOperation("bulk_questions_move", { node_id: required("studio-bulk-target-node").value }, targetIds));
  }

  async function previewBulkActive(active) {
    const targetIds = selectedQuestionArray();
    if (!targetIds.length) throw new Error("Select at least one question.");
    return previewStudio(studioOperation("bulk_questions_active", { active }, targetIds));
  }

  async function previewBulkTags() {
    const targetIds = selectedQuestionArray();
    if (!targetIds.length) throw new Error("Select at least one question.");
    const add = tagsFromInput(required("studio-bulk-tags").value);
    const remove = tagsFromInput(required("studio-bulk-remove-tags").value);
    return previewStudio(studioOperation("bulk_questions_tags", { add, remove }, targetIds));
  }

  function renderAudit(audit) {
    required("studio-quality-summary").textContent = `${titleCase(audit.status)} · ${audit.diagnostic_count} structural authoring diagnostic${audit.diagnostic_count === 1 ? "" : "s"}. This does not establish psychometric validity, reliability, fairness, scientific validity, diagnosis, or population norms.`;
    const fragment = document.createDocumentFragment();
    if (!(audit.diagnostics || []).length) fragment.append(element("p", "muted", "No structural authoring warnings in the current persisted workspace."));
    for (const diagnostic of audit.diagnostics || []) {
      const card = element("article", "studio-diagnostic");
      card.dataset.severity = diagnostic.severity;
      const heading = element("div", "studio-diagnostic-heading");
      heading.append(element("strong", "", `${titleCase(diagnostic.severity)} · ${diagnostic.code}`));
      heading.append(element("code", "", diagnostic.subject_id));
      card.append(heading, element("p", "", diagnostic.message));
      fragment.append(card);
    }
    required("studio-quality-results").replaceChildren(fragment);
  }

  function renderReuseSelection() {
    const container = required("studio-reuse-selection");
    if (!workspace()) return;
    const fragment = document.createDocumentFragment();
    for (const node of workspace().nodes) {
      if (node.kind === "human" || node.archived) continue;
      const label = element("label", "studio-checkbox-row");
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.value = node.id;
      checkbox.dataset.nodeId = node.id;
      label.append(checkbox, document.createTextNode(`${node.title} · ${node.kind}`));
      fragment.append(label);
    }
    container.replaceChildren(fragment);
  }

  function selectedReuseNodes() {
    return [...required("studio-reuse-selection").querySelectorAll("input:checked")].map((item) => item.value);
  }

  function downloadBlob(blob, filename) {
    const anchor = document.createElement("a");
    const objectUrl = URL.createObjectURL(blob);
    anchor.href = objectUrl;
    anchor.download = filename;
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    URL.revokeObjectURL(objectUrl);
  }

  async function exportTemplate() {
    const nodeIds = selectedReuseNodes();
    if (nodeIds.length !== 1) throw new Error("Choose exactly one project/category subtree for a reusable template.");
    const response = await fetch("/api/templates/export", jsonRequest({ node_id: nodeIds[0], title: nodeById(nodeIds[0]).title }));
    if (!response.ok) throw new Error((await response.json()).error || "Template export failed");
    downloadBlob(await response.blob(), `template_${nodeIds[0]}.json`);
  }

  async function exportPack() {
    const nodeIds = selectedReuseNodes();
    if (!nodeIds.length) throw new Error("Choose at least one hierarchy subtree for a definition-only pack.");
    const pack = await api("/api/packs/export", jsonRequest({
      node_ids: nodeIds,
      pack_id: "studio_export",
      pack_version: "1.0.0",
      title: "Studio definition export",
      purpose: "Definition-only Studio composition selected explicitly by the workspace author.",
      limitations: ["Structural authoring content only; not psychometric validation."],
    }));
    downloadBlob(new Blob([JSON.stringify(pack, null, 2) + "\n"], { type: "application/json" }), "studio_export.pack.json");
  }

  async function inspectLocalTemplate(file) {
    const intent = ++templateFileIntent;
    const parsed = JSON.parse(await file.text());
    if (intent !== templateFileIntent) return;
    localTemplate = parsed;
    localTemplatePreview = null;
    required("studio-template-apply").disabled = true;
    required("studio-template-preview").disabled = false;
    const nodes = Array.isArray(parsed.nodes) ? parsed.nodes.length : 0;
    const measures = Array.isArray(parsed.attributes) ? parsed.attributes.length : 0;
    const questions = Array.isArray(parsed.questions) ? parsed.questions.length : 0;
    required("studio-template-output").textContent = `${parsed.title || "Untitled local template"} · ${nodes} nodes · ${measures} measures · ${questions} questions. Preview validates structure, mappings, collisions, and the exact current revision.`;
  }

  async function previewLocalTemplate() {
    if (!localTemplate) throw new Error("Choose a local template JSON file first.");
    const preview = await api("/api/templates/import-preview", jsonRequest({
      template: localTemplate,
      parent_id: required("studio-template-parent").value,
    }));
    localTemplatePreview = preview;
    const lines = [
      `${preview.new_node_count || 0} new nodes · ${preview.new_attribute_count || 0} new measures · ${preview.new_question_count || 0} new questions`,
      `Node ID mapping: ${JSON.stringify(preview.node_id_map || {})}`,
      `Measure ID mapping: ${JSON.stringify(preview.attribute_id_map || {})}`,
      `Question ID mapping: ${JSON.stringify(preview.question_id_map || {})}`,
      `Reused measures: ${(preview.reused_attribute_ids || []).join(", ") || "none"}`,
      `Collision warnings: ${(preview.warnings || []).join("; ") || "none"}`,
    ];
    required("studio-template-output").replaceChildren(...lines.map((line) => element("p", "", line)));
    required("studio-template-apply").disabled = false;
  }

  async function applyLocalTemplate() {
    if (!localTemplate || !localTemplatePreview) return;
    await api("/api/templates/import", jsonRequest({
      template: localTemplate,
      parent_id: required("studio-template-parent").value,
      expected_revision: localTemplatePreview.workspace_revision,
      preview_fingerprint: localTemplatePreview.fingerprint,
    }));
    localTemplatePreview = null;
    required("studio-template-apply").disabled = true;
    setFeedback("Template definitions imported with the previewed ID mappings. Personal history was not copied.");
    await refreshStudio();
  }

  async function inspectLocalPack(file) {
    const intent = ++packFileIntent;
    const parsed = JSON.parse(await file.text());
    const [inspection, audit] = await Promise.all([
      api("/api/packs/inspect", jsonRequest({ pack: parsed })),
      api("/api/packs/audit", jsonRequest({ pack: parsed })),
    ]);
    if (intent !== packFileIntent) return;
    localPack = inspection.pack;
    localPackPreview = null;
    localPackPreviewBindings = {};
    required("studio-pack-preview").disabled = false;
    required("studio-pack-apply").disabled = true;
    const findings = (audit.findings || []).map((item) => `${item.code}: ${item.message}`);
    const quality = localPack.quality || {};
    const lines = [
      `${localPack.title} · ${quality.node_count || 0} nodes · ${quality.measure_count || 0} measures · ${quality.question_count || 0} questions`,
      `Structural audit: ${audit.status || "complete"}; ${findings.length} finding${findings.length === 1 ? "" : "s"}.`,
      ...findings,
      "Definitions only; no answers, history, credentials, or local paths will be installed.",
    ];
    required("studio-pack-output").replaceChildren(...lines.map((line) => element("p", "", line)));
  }

  function bindingsForLocalPack(pack) {
    const parentId = required("studio-template-parent").value;
    const bindings = {};
    for (const component of pack.components || []) {
      const binding = {};
      if (component.target_role === "selected") binding.parent_id = parentId;
      if (component.parameterized) binding.root_title = component.title || "Imported project";
      if (Object.keys(binding).length) bindings[component.component_id] = binding;
    }
    return bindings;
  }

  async function previewLocalPack() {
    if (!localPack) throw new Error("Choose and inspect a local pack first.");
    const bindings = bindingsForLocalPack(localPack);
    localPackPreview = await api("/api/packs/preview", jsonRequest({
      pack: localPack,
      source_kind: "local",
      bindings,
    }));
    localPackPreviewBindings = bindings;
    const lines = [
      `${localPackPreview.new_node_count || 0} new nodes · ${localPackPreview.new_measure_count || 0} new measures · ${localPackPreview.new_question_count || 0} new questions`,
      `No-op: ${localPackPreview.no_op ? "yes; definitions are already current" : "no"}`,
      `Warnings: ${(localPackPreview.warnings || []).join("; ") || "none"}`,
      "This exact fingerprint and the current workspace/response revisions are required to install.",
    ];
    required("studio-pack-output").replaceChildren(...lines.map((line) => element("p", "", line)));
    required("studio-pack-apply").disabled = false;
  }

  async function applyLocalPack() {
    if (!localPack || !localPackPreview) return;
    await api("/api/packs/install", jsonRequest({
      pack: localPack,
      source_kind: "local",
      bindings: localPackPreviewBindings,
      expected_workspace_revision: state.workspace_revision,
      expected_responses_revision: state.responses_revision,
      preview_fingerprint: localPackPreview.fingerprint,
    }));
    localPackPreview = null;
    localPackPreviewBindings = {};
    required("studio-pack-apply").disabled = true;
    setFeedback("Local pack definitions installed with provenance. Answers and history were not copied.");
    await refreshStudio();
  }

  async function refreshPackStatus() {
    const status = await api("/api/packs/status");
    const records = status.installed_packs || [];
    const lines = records.length
      ? records.map((record) => `${record.pack_id} ${record.pack_version} · ${record.status || "current"}${record.diverged ? " · locally diverged" : ""}`)
      : ["No installed pack provenance yet."];
    required("studio-pack-status").replaceChildren(...lines.map((line) => element("p", "", line)));
  }

  const SETUP_PACKS = {
    standard: "core_meaning_workspace",
    personal: "personal_operating_profile",
    project: "project_health",
    portfolio: "portfolio_fit",
  };

  async function previewSetup() {
    const profile = required("studio-setup-profile").value;
    if (profile === "minimal" || profile === "custom") {
      setupPack = null;
      setupPreview = null;
      required("studio-setup-preview-output").textContent = profile === "minimal"
        ? "Minimal setup contains only the human root and Projects hierarchy. Create that profile when initializing a new workspace; this existing workspace is not destructively reset."
        : "Custom setup uses the Studio forms directly. No pack is installed automatically.";
      required("studio-setup-apply").disabled = true;
      return;
    }
    const catalog = await api("/api/packs");
    const packId = SETUP_PACKS[profile];
    const catalogItem = (catalog.packs || []).find((item) => item.pack_id === packId || (item.pack && item.pack.pack_id === packId));
    if (!catalogItem) throw new Error(`Built-in setup pack is unavailable: ${packId}`);
    setupPack = catalogItem.pack || catalogItem;
    const bindings = {};
    if (profile === "project") {
      for (const component of setupPack.components || []) {
        if (component.parameterized) bindings[component.component_id] = { root_title: "Studio Project" };
      }
    }
    setupPreview = await api("/api/packs/preview", jsonRequest({ pack: setupPack, source_kind: "builtin", bindings }));
    required("studio-setup-preview-output").textContent = `${setupPack.title}: ${setupPreview.new_node_count} nodes, ${setupPreview.new_measure_count} measures, ${setupPreview.new_question_count} questions. Definitions only; no answers or history.`;
    required("studio-setup-apply").disabled = false;
    required("studio-setup-apply").dataset.bindings = JSON.stringify(bindings);
  }

  async function applySetup() {
    if (!setupPack || !setupPreview) return;
    const bindings = JSON.parse(required("studio-setup-apply").dataset.bindings || "{}");
    await api("/api/packs/install", jsonRequest({
      pack: setupPack,
      source_kind: "builtin",
      bindings,
      expected_workspace_revision: state.workspace_revision,
      expected_responses_revision: state.responses_revision,
      preview_fingerprint: setupPreview.fingerprint,
    }));
    setupPreview = null;
    required("studio-setup-apply").disabled = true;
    setFeedback("Guided setup definitions installed locally with pack provenance. No answers or history were copied.");
    await refreshStudio();
  }

  function setTabPanelActive(panel, active) {
    panel.hidden = !active;
    panel.inert = !active;
    for (const control of panel.querySelectorAll("button, input, select, textarea")) {
      if (active) {
        if (control.dataset.studioTabDisabled === "true") {
          control.disabled = control.dataset.studioWasDisabled === "true";
          delete control.dataset.studioTabDisabled;
          delete control.dataset.studioWasDisabled;
        }
      } else {
        if (control.dataset.studioTabDisabled !== "true") {
          control.dataset.studioWasDisabled = control.disabled ? "true" : "false";
          control.dataset.studioTabDisabled = "true";
        }
        if (!control.disabled) control.disabled = true;
      }
    }
  }

  function guardInactiveTabPanel(panel) {
    const observer = new MutationObserver(() => {
      if (panel.hidden) setTabPanelActive(panel, false);
    });
    observer.observe(panel, {
      attributes: true,
      attributeFilter: ["disabled"],
      childList: true,
      subtree: true,
    });
  }

  function selectTab(name, { historyEntry = true, focus = false, updateHash = true } = {}) {
    if (!STUDIO_TABS.includes(name)) return;
    for (const tab of STUDIO_TABS) {
      const button = byId(`studio-tab-${tab}`);
      if (button) {
        button.setAttribute("aria-selected", tab === name ? "true" : "false");
        button.tabIndex = tab === name ? 0 : -1;
      }
      for (const panel of document.querySelectorAll(`[data-studio-tab-panel='${tab}']`)) {
        setTabPanelActive(panel, tab === name);
      }
    }
    if (updateHash) {
      const parameters = hashParameters();
      parameters.set("studio_tab", name);
      writeHash(parameters, historyEntry);
    }
    if (focus) required(`studio-tab-${name}`).focus();
  }

  function bindTabs() {
    for (const panel of document.querySelectorAll("[data-studio-tab-panel]")) {
      guardInactiveTabPanel(panel);
    }
    for (const tab of STUDIO_TABS) {
      const button = byId(`studio-tab-${tab}`);
      if (!button) continue;
      button.addEventListener("click", () => selectTab(tab));
      button.addEventListener("keydown", (event) => {
        const index = STUDIO_TABS.indexOf(tab);
        const nextIndex = event.key === "Home" ? 0
          : event.key === "End" ? STUDIO_TABS.length - 1
            : event.key === "ArrowRight" || event.key === "ArrowDown" ? (index + 1) % STUDIO_TABS.length
              : event.key === "ArrowLeft" || event.key === "ArrowUp" ? (index - 1 + STUDIO_TABS.length) % STUDIO_TABS.length
                : null;
        if (nextIndex === null) return;
        event.preventDefault();
        selectTab(STUDIO_TABS[nextIndex], { focus: true });
      });
    }
    const requested = hashParameters().get("studio_tab");
    selectTab(STUDIO_TABS.includes(requested) ? requested : "structure", { historyEntry: false });
  }

  function bindFormDraftEvents() {
    for (const formId of ["studio-node-form", "studio-measure-form", "studio-question-form"]) {
      const form = required(formId);
      form.addEventListener("input", () => {
        clearFormErrors(formId);
        invalidatePendingPreview("Draft changed locally. Preview before apply; persisted workspace is unchanged.");
        if (formId === "studio-question-form") renderLiveMeaningPreview();
      });
      form.addEventListener("change", () => {
        clearFormErrors(formId);
        invalidatePendingPreview("Draft changed locally. Preview before apply; persisted workspace is unchanged.");
        if (formId === "studio-question-form") renderLiveMeaningPreview();
      });
    }
  }

  function bindEvents() {
    required("studio-new-definition").addEventListener("click", () => clearForms({
      revealStructure: true,
      clearHistorySelection: true,
    }));
    required("studio-node-form").addEventListener("submit", (event) => {
      event.preventDefault();
      previewNode().catch(reportError);
    });
    required("studio-measure-form").addEventListener("submit", (event) => {
      event.preventDefault();
      previewMeasure().catch(reportError);
    });
    required("studio-question-form").addEventListener("submit", (event) => {
      event.preventDefault();
      previewQuestion().catch(reportError);
    });
    required("studio-node-create").addEventListener("click", () => previewNode({ create: true }).catch(reportError));
    required("studio-node-preview").addEventListener("click", () => previewNode().catch(reportError));
    required("studio-measure-create").addEventListener("click", () => previewMeasure({ create: true }).catch(reportError));
    required("studio-measure-preview").addEventListener("click", () => previewMeasure().catch(reportError));
    required("studio-question-create").addEventListener("click", () => previewQuestion({ create: true }).catch(reportError));
    required("studio-question-preview").addEventListener("click", () => previewQuestion().catch(reportError));
    required("studio-contribution-add").addEventListener("click", () => {
      syncContributionsFromDom();
      contributions.push(contributionTemplate());
      renderContributions();
      renderLiveMeaningPreview();
    });
    required("studio-preview-apply").addEventListener("click", () => applyPending().catch(reportError));
    required("studio-preview-cancel").addEventListener("click", () => {
      clearPending();
      setFeedback("Pending preview cancelled. Persisted workspace was not changed.");
    });
    required("studio-node-move-up").addEventListener("click", () => moveSelectedOrder(-10).catch(reportError));
    required("studio-node-move-down").addEventListener("click", () => moveSelectedOrder(10).catch(reportError));
    required("studio-node-archive").addEventListener("click", () => archiveSelected(false).catch(reportError));
    required("studio-node-restore").addEventListener("click", () => archiveSelected(true).catch(reportError));
    required("studio-node-clone").addEventListener("click", () => cloneSelectedNode().catch(reportError));
    required("studio-measure-archive").addEventListener("click", () => archiveSelected(false).catch(reportError));
    required("studio-measure-restore").addEventListener("click", () => archiveSelected(true).catch(reportError));
    required("studio-question-archive").addEventListener("click", () => archiveSelected(false).catch(reportError));
    required("studio-question-restore").addEventListener("click", () => archiveSelected(true).catch(reportError));
    required("studio-question-duplicate").addEventListener("click", () => duplicateSelectedQuestion().catch(reportError));
    required("studio-bulk-move").addEventListener("click", () => previewBulkMove().catch(reportError));
    required("studio-bulk-archive").addEventListener("click", () => previewBulkActive(false).catch(reportError));
    required("studio-bulk-restore").addEventListener("click", () => previewBulkActive(true).catch(reportError));
    for (const id of ["studio-bulk-tags", "studio-bulk-remove-tags"]) {
      required(id).addEventListener("input", () => invalidatePendingPreview("Bulk tag draft changed. Preview again before apply."));
      required(id).addEventListener("change", () => invalidatePendingPreview("Bulk tag draft changed. Preview again before apply."));
      required(id).addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
          event.preventDefault();
          previewBulkTags().catch(reportError);
        }
      });
    }
    required("studio-bulk-target-node").addEventListener("change", () => invalidatePendingPreview("Bulk destination changed. Preview again before apply."));
    required("studio-bulk-tags-apply").addEventListener("click", () => previewBulkTags().catch(reportError));
    required("studio-bulk-search").addEventListener("input", renderQuestionBulkList);
    required("studio-bulk-state").addEventListener("change", renderQuestionBulkList);
    required("studio-search").addEventListener("input", renderDefinitionSearch);
    required("studio-filter-type").addEventListener("change", renderDefinitionSearch);
    required("studio-filter-state").addEventListener("change", renderDefinitionSearch);
    required("studio-setup-preview").addEventListener("click", () => previewSetup().catch(reportError));
    required("studio-setup-apply").addEventListener("click", () => applySetup().catch(reportError));
    required("studio-template-export").addEventListener("click", () => exportTemplate().catch(reportError));
    required("studio-pack-export").addEventListener("click", () => exportPack().catch(reportError));
    required("studio-local-template-file").addEventListener("change", () => {
      const [file] = required("studio-local-template-file").files || [];
      if (file) inspectLocalTemplate(file).catch(reportError);
    });
    required("studio-template-preview").addEventListener("click", () => previewLocalTemplate().catch(reportError));
    required("studio-template-apply").addEventListener("click", () => applyLocalTemplate().catch(reportError));
    required("studio-template-parent").addEventListener("change", () => {
      localTemplatePreview = null;
      localPackPreview = null;
      localPackPreviewBindings = {};
      required("studio-template-apply").disabled = true;
      required("studio-pack-apply").disabled = true;
      if (localTemplate) setDraftStatus("Template destination changed. Preview the mapping again before apply.");
      if (localPack) setDraftStatus("Pack destination changed. Preview the bindings again before apply.");
    });
    required("studio-local-pack-file").addEventListener("change", () => {
      const [file] = required("studio-local-pack-file").files || [];
      if (file) inspectLocalPack(file).catch(reportError);
    });
    required("studio-pack-preview").addEventListener("click", () => previewLocalPack().catch(reportError));
    required("studio-pack-apply").addEventListener("click", () => applyLocalPack().catch(reportError));
  }

  async function moveSelectedOrder(delta) {
    if (!selected || selected.type !== "node") throw new Error("Select a hierarchy node first.");
    const node = nodeById(selected.id);
    const siblings = workspace().nodes.filter((item) => item.parent_id === node.parent_id && item.archived === node.archived)
      .sort((left, right) => Number(left.order || 0) - Number(right.order || 0) || left.id.localeCompare(right.id));
    const index = siblings.findIndex((item) => item.id === node.id);
    const destinationIndex = index + (delta < 0 ? -1 : 1);
    if (index < 0 || destinationIndex < 0 || destinationIndex >= siblings.length) {
      throw new Error(delta < 0 ? "This definition is already first among its siblings." : "This definition is already last among its siblings.");
    }
    const neighbor = siblings[destinationIndex];
    const order = Number(neighbor.order || 0) + (delta < 0 ? -1 : 1);
    return previewLifecycle(lifecycleOperation("update_node", node.id, { order }));
  }

  async function refreshStudio() {
    const request = ++studioRefreshRequest;
    const snapshot = await api("/api/studio/state");
    if (request !== studioRefreshRequest) return;
    state = snapshot;
    selectedQuestionIds = new Set([...selectedQuestionIds].filter((id) => Boolean(questionById(id))));
    annotateMainHierarchy();
    restoreMainContext();
    renderTree();
    populateDefinitionOptions();
    renderDefinitionSearch();
    renderQuestionBulkList();
    renderReuseSelection();
    renderAudit(state.studio_audit);
    const desired = selectedFromHash() || selected;
    if (desired) {
      const exists = desired.type === "node" ? nodeById(desired.id) : desired.type === "measure" ? measureById(desired.id) : questionById(desired.id);
      if (exists) selectEntity(desired.type, desired.id, { historyEntry: false, revealTab: false });
      else clearForms();
    }
    const requestedTab = hashParameters().get("studio_tab");
    selectTab(STUDIO_TABS.includes(requestedTab) ? requestedTab : "structure", {
      historyEntry: false,
      updateHash: false,
    });
    refreshPackStatus().catch(reportError);
    setDraftStatus("Persisted Studio state loaded. Draft changes are local until preview and apply.");
  }

  function initialize() {
    try {
      bindModeNavigation();
      bindTabs();
      bindEvents();
      bindFormDraftEvents();
      clearPending();
      contributions = [contributionTemplate(0)];
      renderContributions();
      refreshStudio().catch(reportError);
    } catch (error) {
      console.error(error);
    }
  }

  document.addEventListener("DOMContentLoaded", initialize, { once: true });
})();
}
