(() => {
  "use strict";

  const ui = {
    catalog: document.querySelector("#pack-catalog"),
    selectedTitle: document.querySelector("#pack-selected-title"),
    selectedPurpose: document.querySelector("#pack-selected-purpose"),
    selectedLimitations: document.querySelector("#pack-selected-limitations"),
    selectedCounts: document.querySelector("#pack-selected-counts"),
    qualitySummary: document.querySelector("#pack-quality-summary"),
    qualityFindings: document.querySelector("#pack-quality-findings"),
    projectTitle: document.querySelector("#pack-project-title"),
    previewButton: document.querySelector("#pack-preview-install"),
    applyButton: document.querySelector("#pack-apply-install"),
    installPreview: document.querySelector("#pack-install-preview"),
    installedStatus: document.querySelector("#installed-pack-status"),
    localFile: document.querySelector("#pack-local-file"),
    localInspection: document.querySelector("#pack-local-inspection"),
    builderNodes: document.querySelector("#pack-builder-nodes"),
    builderId: document.querySelector("#pack-builder-id"),
    builderVersion: document.querySelector("#pack-builder-version"),
    builderTitle: document.querySelector("#pack-builder-title-input"),
    builderPurpose: document.querySelector("#pack-builder-purpose"),
    builderLimitations: document.querySelector("#pack-builder-limitations"),
    builderAudit: document.querySelector("#pack-builder-audit"),
    builderExport: document.querySelector("#pack-builder-export"),
    feedback: document.querySelector("#pack-feedback"),
  };

  let catalog = [];
  let selectedPack = null;
  let selectedSourceKind = "builtin";
  let latestPreview = null;
  let workspaceState = null;

  function element(tag, className = "", text = "") {
    const result = document.createElement(tag);
    if (className) result.className = className;
    if (text) result.textContent = text;
    return result;
  }

  function showFeedback(message, isError = false) {
    ui.feedback.textContent = message;
    ui.feedback.dataset.state = isError ? "error" : "ok";
  }

  async function request(path, options = {}) {
    const response = await fetch(path, {
      headers: options.body ? { "Content-Type": "application/json" } : {},
      ...options,
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "Local pack operation failed");
    return payload;
  }

  function bindingsFor(pack) {
    const bindings = {};
    for (const component of pack.components || []) {
      if (!component.parameterized) continue;
      const title = ui.projectTitle.value.trim();
      if (title) bindings[component.component_id] = { root_title: title };
    }
    return bindings;
  }

  function renderCatalog() {
    const fragment = document.createDocumentFragment();
    for (const item of catalog) {
      const button = element("button", "pack-catalog-item", item.title);
      button.type = "button";
      button.dataset.packId = item.pack_id;
      button.append(element("small", "muted", `${item.question_count} questions · ${item.component_count} components`));
      button.addEventListener("click", () => selectPack(item.pack, "builtin"));
      fragment.append(button);
    }
    if (!catalog.length) fragment.append(element("p", "muted", "No packaged definitions found."));
    ui.catalog.replaceChildren(fragment);
  }

  function renderFindings(audit) {
    const fragment = document.createDocumentFragment();
    const findings = audit.findings || [];
    if (!findings.length) {
      fragment.append(element("p", "muted", "No structural warnings."));
    }
    for (const finding of findings) {
      fragment.append(element("p", "pack-finding", `${finding.code}: ${finding.message}`));
    }
    ui.qualityFindings.replaceChildren(fragment);
  }

  async function selectPack(pack, sourceKind) {
    selectedPack = pack;
    selectedSourceKind = sourceKind;
    latestPreview = null;
    ui.applyButton.disabled = true;
    ui.previewButton.disabled = false;
    delete ui.installPreview.dataset.previewFingerprint;
    ui.selectedTitle.textContent = pack.title;
    ui.selectedPurpose.textContent = pack.purpose;
    ui.selectedCounts.textContent = `${pack.quality.node_count} nodes · ${pack.quality.measure_count} measures · ${pack.quality.question_count} questions`;
    const limitations = document.createDocumentFragment();
    for (const limitation of pack.limitations || []) limitations.append(element("li", "", limitation));
    ui.selectedLimitations.replaceChildren(limitations);
    ui.qualitySummary.textContent = `Structural only · ${pack.quality.primary_contribution_count} primary contributions · ${pack.quality.secondary_contribution_count} secondary contributions · ${pack.quality.reverse_scored_question_count} reverse-scored questions`;
    ui.installPreview.textContent = "Preview before applying. Existing edited definitions are never overwritten.";
    try {
      const audit = await request("/api/packs/audit", {
        method: "POST",
        body: JSON.stringify({ pack }),
      });
      renderFindings(audit);
    } catch (error) {
      renderFindings({ findings: [{ code: "inspection-failed", message: error.message }] });
    }
  }

  function renderPreview(preview) {
    ui.installPreview.dataset.previewFingerprint = preview.fingerprint;
    const rows = [
      `${preview.new_node_count} nodes`,
      `${preview.new_measure_count} measures`,
      `${preview.new_question_count} questions`,
    ];
    if (preview.no_op) rows.push("already current; no definition changes");
    for (const warning of preview.warnings || []) rows.push(warning);
    ui.installPreview.replaceChildren(...rows.map((row) => element("p", "", row)));
  }

  async function previewInstall() {
    if (!selectedPack) return;
    latestPreview = await request("/api/packs/preview", {
      method: "POST",
      body: JSON.stringify({
        pack: selectedPack,
        source_kind: selectedSourceKind,
        bindings: bindingsFor(selectedPack),
      }),
    });
    renderPreview(latestPreview);
    ui.applyButton.disabled = false;
  }

  async function installPack() {
    if (!selectedPack || !latestPreview) return;
    workspaceState = await request("/api/state");
    const result = await request("/api/packs/install", {
      method: "POST",
      body: JSON.stringify({
        pack: selectedPack,
        source_kind: selectedSourceKind,
        bindings: bindingsFor(selectedPack),
        expected_workspace_revision: workspaceState.workspace.revision,
        expected_responses_revision: workspaceState.responses.revision,
        preview_fingerprint: latestPreview.fingerprint,
      }),
    });
    ui.applyButton.disabled = true;
    latestPreview = null;
    showFeedback(result.preview.no_op ? "Pack is already current." : "Pack definitions installed locally.");
    await refreshState();
    if (typeof window.loadState === "function") window.loadState();
  }

  function renderInstalledStatus(status) {
    const fragment = document.createDocumentFragment();
    const installed = status.installed_packs || [];
    if (!installed.length) fragment.append(element("p", "muted", "No installed packs yet."));
    for (const record of installed) {
      const state = record.status || "current";
      fragment.append(element("p", "", `${record.pack_id} ${record.pack_version} · ${state}`));
    }
    ui.installedStatus.replaceChildren(fragment);
  }

  function renderBuilderNodes(workspace) {
    const fragment = document.createDocumentFragment();
    for (const node of workspace.nodes || []) {
      if (node.kind === "human" || node.archived) continue;
      const label = element("label", "pack-node-option");
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.value = node.id;
      checkbox.dataset.nodeId = node.id;
      label.append(checkbox, document.createTextNode(` ${node.title} (${node.kind})`));
      fragment.append(label);
    }
    ui.builderNodes.replaceChildren(fragment);
  }

  function selectedBuilderNodes() {
    return [...ui.builderNodes.querySelectorAll("input:checked")].map((item) => item.value);
  }

  function builderPayload() {
    const nodeIds = selectedBuilderNodes();
    if (!nodeIds.length) throw new Error("Choose at least one non-human hierarchy subtree");
    return {
      node_ids: nodeIds,
      pack_id: ui.builderId.value.trim(),
      pack_version: ui.builderVersion.value.trim(),
      title: ui.builderTitle.value.trim(),
      purpose: ui.builderPurpose.value.trim(),
      limitations: [ui.builderLimitations.value.trim()].filter(Boolean),
    };
  }

  async function auditBuilder() {
    const pack = await request("/api/packs/export", {
      method: "POST",
      body: JSON.stringify(builderPayload()),
    });
    const audit = await request("/api/packs/audit", {
      method: "POST",
      body: JSON.stringify({ pack }),
    });
    showFeedback(`${audit.status}: ${audit.warning_count} structural warnings.`);
  }

  async function exportBuilder() {
    const pack = await request("/api/packs/export", {
      method: "POST",
      body: JSON.stringify(builderPayload()),
    });
    const blob = new Blob([JSON.stringify(pack, null, 2) + "\n"], { type: "application/json" });
    const anchor = document.createElement("a");
    anchor.href = URL.createObjectURL(blob);
    anchor.download = `${pack.pack_id}.pack.json`;
    anchor.click();
    URL.revokeObjectURL(anchor.href);
    showFeedback("Definition-only pack download prepared.");
  }

  async function inspectLocalFile(file) {
    const raw = JSON.parse(await file.text());
    const inspection = await request("/api/packs/inspect", {
      method: "POST",
      body: JSON.stringify({ pack: raw }),
    });
    ui.localInspection.textContent = `Local pack accepted: ${inspection.pack.title}`;
    await selectPack(inspection.pack, "local");
  }

  async function refreshState() {
    const [state, status] = await Promise.all([request("/api/state"), request("/api/packs/status")]);
    workspaceState = state;
    renderBuilderNodes(state.workspace);
    renderInstalledStatus(status);
  }

  async function initialize() {
    try {
      const response = await request("/api/packs");
      catalog = response.packs || [];
      renderCatalog();
      if (catalog.length) await selectPack(catalog[0].pack, "builtin");
      await refreshState();
    } catch (error) {
      showFeedback(error.message, true);
    }
  }

  ui.previewButton.addEventListener("click", () => previewInstall().catch((error) => showFeedback(error.message, true)));
  ui.applyButton.addEventListener("click", () => installPack().catch((error) => showFeedback(error.message, true)));
  ui.builderAudit.addEventListener("click", () => auditBuilder().catch((error) => showFeedback(error.message, true)));
  ui.builderExport.addEventListener("click", () => exportBuilder().catch((error) => showFeedback(error.message, true)));
  ui.localFile.addEventListener("change", () => {
    const [file] = ui.localFile.files || [];
    if (file) inspectLocalFile(file).catch((error) => {
      ui.localInspection.textContent = `Local pack rejected: ${error.message}`;
      showFeedback(error.message, true);
    });
  });

  initialize();
})();
