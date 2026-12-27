"use strict";

const lifecycleState = {
  workspace: null,
  selected: null,
  preview: null,
  template: null,
  templateText: null,
  templatePreview: null,
};
let lifecycleSearchRequest = 0;
let lifecycleSearchTimer = null;

const lifecycleElement = (id) => document.getElementById(id);

function setLifecycleFeedback(message, isError = false) {
  const node = lifecycleElement("lifecycle-feedback");
  node.textContent = message;
  node.dataset.error = String(isError);
}

async function lifecycleApi(route, options = {}) {
  const response = await fetch(route, options);
  const mediaType = response.headers.get("content-type") || "";
  const body = mediaType.includes("json") ? await response.json() : await response.blob();
  if (!response.ok) {
    const message = body && body.error ? body.error : `Request failed (${response.status})`;
    throw new Error(message);
  }
  return body;
}

function jsonRequest(payload) {
  return {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  };
}

function appendOption(select, value, label) {
  const option = document.createElement("option");
  option.value = value;
  option.textContent = label;
  select.append(option);
}

function replaceOptions(select, values, selectedValue = "") {
  select.replaceChildren();
  for (const [value, label] of values) appendOption(select, value, label);
  select.value = selectedValue;
}

async function refreshLifecycleWorkspace() {
  const snapshot = await lifecycleApi("/api/state?node_id=human");
  lifecycleState.workspace = snapshot.workspace;
  const parents = snapshot.workspace.nodes
    .filter((node) => !node.archived)
    .map((node) => [node.id, node.title]);
  replaceOptions(lifecycleElement("template-import-parent"), parents, "projects");
  return snapshot.workspace;
}

function selectedDocument() {
  const workspace = lifecycleState.workspace;
  const selected = lifecycleState.selected;
  if (!workspace || !selected) return null;
  if (selected.entity_type === "node") {
    return workspace.nodes.find((item) => item.id === selected.entity_id) || null;
  }
  if (selected.entity_type === "measure") {
    return workspace.attributes.find((item) => item.id === selected.entity_id) || null;
  }
  return workspace.questions.find((item) => item.id === selected.entity_id) || null;
}

function showSelectedEntity(result) {
  lifecycleState.selected = result;
  lifecycleState.preview = null;
  lifecycleElement("apply-lifecycle-preview").disabled = true;
  lifecycleElement("selected-entity-type").textContent = result.entity_type;
  lifecycleElement("selected-entity-title").textContent = result.title;
  for (const id of ["selected-node-form", "selected-measure-form", "selected-question-form"]) {
    lifecycleElement(id).hidden = true;
  }
  const documentValue = selectedDocument();
  if (!documentValue) return;
  if (result.entity_type === "node") {
    const form = lifecycleElement("selected-node-form");
    form.hidden = false;
    lifecycleElement("selected-node-title").value = documentValue.title;
    lifecycleElement("selected-node-description").value = documentValue.description;
    lifecycleElement("selected-node-order").value = String(documentValue.order);
    const legalParents = lifecycleState.workspace.nodes
      .filter((node) => !node.archived && node.id !== documentValue.id)
      .map((node) => [node.id, node.title]);
    replaceOptions(lifecycleElement("selected-node-parent"), legalParents, documentValue.parent_id || "");
    lifecycleElement("archive-node").hidden = documentValue.archived;
    lifecycleElement("restore-node").hidden = !documentValue.archived;
  } else if (result.entity_type === "measure") {
    lifecycleElement("selected-measure-form").hidden = false;
    lifecycleElement("selected-measure-title").value = documentValue.title;
    lifecycleElement("selected-measure-description").value = documentValue.description;
    lifecycleElement("selected-measure-group").value = documentValue.group;
    lifecycleElement("archive-measure").hidden = Boolean(documentValue.archived);
    lifecycleElement("restore-measure").hidden = !documentValue.archived;
  } else {
    lifecycleElement("selected-question-form").hidden = false;
    lifecycleElement("selected-question-text").value = documentValue.text;
    lifecycleElement("selected-question-description").value = documentValue.description;
    lifecycleElement("selected-question-order").value = String(documentValue.order);
    lifecycleElement("archive-question").hidden = !documentValue.active;
    lifecycleElement("restore-question").hidden = documentValue.active;
  }
}

function renderSearchResults(payload) {
  const container = lifecycleElement("search-results");
  container.replaceChildren();
  if (!payload.results.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "No matching local definitions.";
    container.append(empty);
    return;
  }
  for (const result of payload.results) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "lifecycle-result secondary";
    button.textContent = `${result.entity_type}: ${result.title}${result.archived ? " (archived)" : ""}`;
    button.addEventListener("click", () => showSelectedEntity(result));
    container.append(button);
  }
}

async function runLifecycleSearch() {
  const request = ++lifecycleSearchRequest;
  const parameters = new URLSearchParams();
  parameters.set("q", lifecycleElement("workspace-search").value.trim());
  const type = lifecycleElement("search-entity-type").value;
  const archived = lifecycleElement("search-archived-state").value;
  if (type) parameters.append("type", type);
  if (archived) parameters.set("archived", archived);
  try {
    const payload = await lifecycleApi(`/api/search?${parameters.toString()}`);
    if (request === lifecycleSearchRequest) {
      renderSearchResults(payload);
    }
  } catch (error) {
    if (request === lifecycleSearchRequest) {
      setLifecycleFeedback(error.message, true);
    }
  }
}

function renderLifecyclePreview(preview) {
  const lines = [
    `Affected nodes: ${preview.affected_node_ids.join(", ") || "none"}`,
    `Affected questions: ${preview.affected_question_ids.join(", ") || "none"}`,
    `Affected measures: ${preview.affected_measure_ids.join(", ") || "none"}`,
    `Reversible by restore: ${preview.reversible_by_restore ? "yes" : "no"}`,
    `Backup recommended: ${preview.backup_recommended ? "yes" : "no"}`,
  ];
  for (const warning of preview.warnings) lines.push(`Warning: ${warning}`);
  lifecycleElement("lifecycle-preview").textContent = lines.join("\n");
}

async function previewLifecycleOperation(operation) {
  try {
    const preview = await lifecycleApi(
      "/api/lifecycle/preview",
      jsonRequest({ operation }),
    );
    lifecycleState.preview = { operation, preview };
    renderLifecyclePreview(preview);
    lifecycleElement("apply-lifecycle-preview").disabled = false;
    setLifecycleFeedback("Preview ready. Review affected entities before applying.");
  } catch (error) {
    const message = error.message.toLowerCase().includes("active review")
      ? `Active review session blocks this archive: ${error.message}`
      : error.message;
    setLifecycleFeedback(message, true);
  }
}

async function applyLifecyclePreview() {
  const pending = lifecycleState.preview;
  if (!pending) return;
  try {
    await lifecycleApi(
      "/api/lifecycle/apply",
      jsonRequest({
        operation: pending.operation,
        expected_revision: pending.preview.workspace_revision,
        preview_fingerprint: pending.preview.fingerprint,
      }),
    );
    lifecycleState.preview = null;
    lifecycleElement("apply-lifecycle-preview").disabled = true;
    setLifecycleFeedback("Lifecycle change applied and persisted.");
    await refreshLifecycleWorkspace();
    await runLifecycleSearch();
  } catch (error) {
    setLifecycleFeedback(`Stale preview or blocked change: ${error.message}`, true);
  }
}

function lifecycleOperation(kind, changes = {}) {
  return {
    operation_version: "1.0",
    kind,
    target_id: lifecycleState.selected.entity_id,
    changes,
    options: {},
  };
}

function downloadBlob(blob, filename) {
  const link = document.createElement("a");
  const location = URL.createObjectURL(blob);
  link.href = location;
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(location);
}

async function exportTemplate() {
  const selected = lifecycleState.selected;
  if (!selected || selected.entity_type !== "node") {
    setLifecycleFeedback("Select a project or category before exporting a template.", true);
    return;
  }
  try {
    const response = await fetch(
      "/api/templates/export",
      jsonRequest({ node_id: selected.entity_id, title: selected.title }),
    );
    if (!response.ok) {
      const body = await response.json();
      throw new Error(body.error || `Request failed (${response.status})`);
    }
    downloadBlob(await response.blob(), `template_${selected.entity_id}.json`);
    setLifecycleFeedback("Definition-only template downloaded.");
  } catch (error) {
    setLifecycleFeedback(error.message, true);
  }
}

async function loadTemplateFile(event) {
  const file = event.target.files[0];
  if (!file) return;
  try {
    lifecycleState.templateText = await file.text();
    lifecycleState.template = JSON.parse(lifecycleState.templateText);
    lifecycleState.templatePreview = null;
    lifecycleElement("template-inspection").textContent =
      `${lifecycleState.template.title || "Untitled template"}; ` +
      `${(lifecycleState.template.nodes || []).length} nodes; ` +
      `${(lifecycleState.template.questions || []).length} questions.`;
    lifecycleElement("template-import-preview").disabled = false;
    lifecycleElement("template-import-apply").disabled = true;
  } catch (error) {
    setLifecycleFeedback(`Template JSON is invalid: ${error.message}`, true);
  }
}

function templateJsonRequest(extra) {
  if (!lifecycleState.templateText) {
    throw new Error("Choose a local template JSON file first.");
  }
  const fields = Object.entries(extra)
    .map(([key, value]) => `${JSON.stringify(key)}:${JSON.stringify(value)}`)
    .join(",");
  return {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: `{"template":${lifecycleState.templateText},${fields}}`,
  };
}

async function previewTemplateImport() {
  try {
    const preview = await lifecycleApi(
      "/api/templates/import-preview",
      templateJsonRequest({
        parent_id: lifecycleElement("template-import-parent").value,
      }),
    );
    lifecycleState.templatePreview = preview;
    const warnings = preview.warnings.length ? preview.warnings.join("; ") : "none";
    lifecycleElement("template-preview-output").textContent =
      `ID mapping: ${JSON.stringify(preview.node_id_map)}\nCollision warnings: ${warnings}`;
    lifecycleElement("template-import-apply").disabled = false;
  } catch (error) {
    setLifecycleFeedback(error.message, true);
  }
}

async function applyTemplateImport() {
  const preview = lifecycleState.templatePreview;
  if (!preview) return;
  try {
    await lifecycleApi(
      "/api/templates/import",
      templateJsonRequest({
        parent_id: lifecycleElement("template-import-parent").value,
        expected_revision: preview.workspace_revision,
        preview_fingerprint: preview.fingerprint,
      }),
    );
    lifecycleElement("template-import-apply").disabled = true;
    setLifecycleFeedback("Template definitions imported with mapped IDs.");
    await refreshLifecycleWorkspace();
    await runLifecycleSearch();
  } catch (error) {
    setLifecycleFeedback(`Stale template preview or import conflict: ${error.message}`, true);
  }
}

async function downloadBackup() {
  try {
    const blob = await lifecycleApi("/api/backup");
    downloadBlob(blob, "workspace.tfp-backup.zip");
    setLifecycleFeedback("Full local backup downloaded. Store it securely; it contains personal data.");
  } catch (error) {
    setLifecycleFeedback(error.message, true);
  }
}

function bindLifecycleEvents() {
  lifecycleElement("workspace-search").addEventListener("input", () => {
    window.clearTimeout(lifecycleSearchTimer);
    lifecycleSearchTimer = window.setTimeout(runLifecycleSearch, 200);
  });
  for (const id of ["search-entity-type", "search-archived-state"]) {
    lifecycleElement(id).addEventListener("change", runLifecycleSearch);
  }
  lifecycleElement("selected-node-form").addEventListener("submit", (event) => {
    event.preventDefault();
    previewLifecycleOperation(lifecycleOperation("update_node", {
      title: lifecycleElement("selected-node-title").value,
      description: lifecycleElement("selected-node-description").value,
      order: Number(lifecycleElement("selected-node-order").value),
      parent_id: lifecycleElement("selected-node-parent").value,
    }));
  });
  lifecycleElement("selected-measure-form").addEventListener("submit", (event) => {
    event.preventDefault();
    previewLifecycleOperation(lifecycleOperation("update_measure", {
      title: lifecycleElement("selected-measure-title").value,
      description: lifecycleElement("selected-measure-description").value,
      group: lifecycleElement("selected-measure-group").value,
    }));
  });
  lifecycleElement("selected-question-form").addEventListener("submit", (event) => {
    event.preventDefault();
    previewLifecycleOperation(lifecycleOperation("update_question", {
      text: lifecycleElement("selected-question-text").value,
      description: lifecycleElement("selected-question-description").value,
      order: Number(lifecycleElement("selected-question-order").value),
    }));
  });
  const operations = {
    "archive-node": "archive_node",
    "restore-node": "restore_node",
    "archive-measure": "archive_measure",
    "restore-measure": "restore_measure",
    "archive-question": "archive_question",
    "restore-question": "restore_question",
  };
  for (const [id, kind] of Object.entries(operations)) {
    lifecycleElement(id).addEventListener("click", () => previewLifecycleOperation(lifecycleOperation(kind)));
  }
  lifecycleElement("apply-lifecycle-preview").addEventListener("click", applyLifecyclePreview);
  lifecycleElement("clone-node").addEventListener("click", async () => {
    const selected = lifecycleState.selected;
    try {
      await lifecycleApi("/api/clone", jsonRequest({
        node_id: selected.entity_id,
        parent_id: selectedDocument().parent_id,
        title: `${selected.title} copy`,
        expected_revision: lifecycleState.workspace.revision,
      }));
      setLifecycleFeedback("Definitions cloned with new IDs; personal history was not copied.");
      await refreshLifecycleWorkspace();
      await runLifecycleSearch();
    } catch (error) {
      setLifecycleFeedback(error.message, true);
    }
  });
  lifecycleElement("template-export").addEventListener("click", exportTemplate);
  lifecycleElement("template-import-file").addEventListener("change", loadTemplateFile);
  lifecycleElement("template-import-preview").addEventListener("click", previewTemplateImport);
  lifecycleElement("template-import-apply").addEventListener("click", applyTemplateImport);
  lifecycleElement("backup-download").addEventListener("click", downloadBackup);
}

document.addEventListener("DOMContentLoaded", async () => {
  bindLifecycleEvents();
  try {
    await refreshLifecycleWorkspace();
    await runLifecycleSearch();
  } catch (error) {
    setLifecycleFeedback(error.message, true);
  }
});
