"use strict";

if (typeof document !== "undefined") {
(() => {
  const byId = (id) => document.getElementById(id);
  let state = null;
  let resolved = null;
  let pending = null;
  let previewGeneration = 0;
  let applying = false;

  function element(tag, className = "", text = "") {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  }

  function status(message, isError = false) {
    const node = byId("truth-status");
    node.textContent = message;
    node.dataset.state = isError ? "error" : "ok";
  }

  async function api(path, options = {}) {
    const response = await fetch(path, {
      ...options,
      headers: {
        ...(options.body ? { "Content-Type": "application/json" } : {}),
        ...(options.headers || {}),
      },
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || `Truth request failed (${response.status})`);
    return payload;
  }

  function operation(kind, fields = {}) {
    return {
      kind,
      operation_id: crypto.randomUUID().replaceAll("-", ""),
      truth_id: null,
      scope_id: null,
      target_event_id: null,
      payload: null,
      ...fields,
    };
  }

  function fillSelect(node, items, selected = "") {
    const retained = selected || node.value;
    node.replaceChildren();
    for (const item of items) {
      const option = element("option", "", item.label);
      option.value = item.value;
      option.selected = item.value === retained;
      node.append(option);
    }
    if (!node.value && node.options.length) node.selectedIndex = 0;
  }

  const scopeLabel = (scope) => `${scope.kind} · ${scope.title} · ${scope.id}`;
  const activeScopes = () => state.scopes.filter((scope) => !scope.archived);
  const activeTruths = () => state.truths.filter((truth) => !truth.archived);
  const selectedScope = () => state.scopes.find((scope) => scope.id === byId("truth-selected-scope").value);
  const selectedTruth = () => state.truths.find((truth) => truth.id === byId("truth-selected-definition").value);

  function hydrateScope() {
    const scope = selectedScope();
    if (!scope) return;
    byId("truth-selected-scope-title").value = scope.title;
    byId("truth-selected-scope-parent").value = scope.parent_id || "";
    byId("truth-selected-scope-order").value = String(scope.order);
    byId("truth-scope-archive").disabled = scope.kind === "global";
  }

  function hydrateTruth() {
    const truth = selectedTruth();
    if (!truth) return;
    byId("truth-selected-statement").value = truth.statement;
    byId("truth-selected-context").value = truth.context.join("\n");
    byId("truth-selected-domain").value = truth.domain_path.join(".");
    byId("truth-selected-order").value = String(truth.order);
    byId("truth-selected-default-control").value = truth.default_change_control;
  }

  function renderState(materialization) {
    const scopes = activeScopes();
    const truths = activeTruths();
    const scopeItems = scopes.map((scope) => ({ value: scope.id, label: scopeLabel(scope) }));
    const truthItems = truths.map((truth) => ({ value: truth.id, label: truth.id }));
    for (const id of ["truth-scope-parent", "truth-assignment-scope", "truth-resolved-scope", "truth-selected-scope", "truth-selected-scope-parent"]) fillSelect(byId(id), scopeItems);
    for (const id of ["truth-assignment-truth", "truth-selected-definition"]) fillSelect(byId(id), truthItems);
    hydrateScope();
    hydrateTruth();
    renderPlanRows();
    const tree = byId("truth-scope-tree");
    tree.replaceChildren();
    for (const scope of scopes) {
      const item = element("li");
      item.dataset.scopeKind = scope.kind;
      const button = element("button", "secondary", scopeLabel(scope));
      button.type = "button";
      button.addEventListener("click", () => {
        byId("truth-selected-scope").value = scope.id;
        byId("truth-resolved-scope").value = scope.id;
        hydrateScope();
        refreshResolved().catch(reportError);
      });
      item.append(button);
      tree.append(item);
    }
    const bindings = materialization.bindings || [];
    const bindingStatus = byId("truth-binding-status");
    bindingStatus.replaceChildren();
    if (!bindings.length) bindingStatus.append(element("p", "", "No repository binding is configured. Canonical authoring remains available."));
    for (const binding of bindings) {
      const card = element("article", "truth-binding");
      card.dataset.bindingId = binding.id;
      card.append(element("p", "", `${binding.id}: ${binding.state?.reconciliation_status || "not_run"} · ${binding.state?.status || "failed"} · revision ${binding.state?.ledger_revision ?? "none"}`));
      const output = element("pre", "truth-binding-preview", "No binding preview.");
      const actions = element("div", "truth-actions");
      const previewRebind = element("button", "secondary", "Preview repository rebind");
      const applyRebind = element("button", "", "Apply repository rebind");
      const previewExclusion = element("button", "secondary", "Preview .truth exclusion");
      const applyExclusion = element("button", "", "Apply .truth exclusion");
      const previewMaterialization = element("button", "secondary", "Preview rematerialization");
      previewMaterialization.dataset.truthAction = "preview-materialization";
      const previewDiscard = element("button", "danger", "Preview discard working change");
      const applyMaterialization = element("button", "", "Apply exact rematerialization");
      for (const button of [previewRebind, applyRebind, previewExclusion, applyExclusion, previewMaterialization, previewDiscard, applyMaterialization]) button.type = "button";
      applyRebind.disabled = applyExclusion.disabled = applyMaterialization.disabled = true;
      let rebind = null;
      let exclusion = null;
      let materializationDecision = null;
      previewRebind.addEventListener("click", async () => {
        try {
          rebind = await api("/api/truth/binding/rebind/preview", { method: "POST", body: JSON.stringify({ binding_id: binding.id }) });
          exclusion = null;
          applyExclusion.disabled = true;
          applyRebind.disabled = false;
          output.textContent = `Repository rebind preview. No local binding bytes change until Apply.\n${JSON.stringify(rebind, null, 2)}`;
        } catch (error) { reportError(error); }
      });
      applyRebind.addEventListener("click", async () => {
        if (!rebind) return;
        try {
          status(`Applying repository binding ${binding.id} rebind...`);
          await api("/api/truth/binding/rebind/apply", { method: "POST", body: JSON.stringify({ binding_id: binding.id, expected_binding_revision: rebind.expected_binding_revision, fingerprint: rebind.fingerprint }) });
          rebind = null;
          applyRebind.disabled = true;
          await refresh();
          status(`Repository binding ${binding.id} rebound from its exact preview.`);
        } catch (error) { reportError(error); }
      });
      previewExclusion.addEventListener("click", async () => {
        try {
          exclusion = await api("/api/truth/binding/exclusion/preview", { method: "POST", body: JSON.stringify({ binding_id: binding.id }) });
          rebind = null;
          applyRebind.disabled = true;
          applyExclusion.disabled = false;
          output.textContent = `Git exclusion preview. Only the resolved Git metadata exclude file may change.\n${JSON.stringify(exclusion, null, 2)}`;
        } catch (error) { reportError(error); }
      });
      applyExclusion.addEventListener("click", async () => {
        if (!exclusion) return;
        try {
          const result = await api("/api/truth/binding/exclusion/apply", { method: "POST", body: JSON.stringify({ binding_id: binding.id, fingerprint: exclusion.fingerprint }) });
          exclusion = null;
          applyExclusion.disabled = true;
          output.textContent = `Git exclusion ${result.status}.`;
          status(`Git exclusion for ${binding.id}: ${result.status}.`);
        } catch (error) { reportError(error); }
      });
      const requestMaterializationPreview = async (discardWorkingChange) => {
        materializationDecision = await api("/api/truth/materialize/preview", { method: "POST", body: JSON.stringify({ binding_id: binding.id, discard_working_change: discardWorkingChange }) });
        applyMaterialization.disabled = !materializationDecision.can_apply;
        output.textContent = `${discardWorkingChange ? "Discard working change and rematerialize" : "Rematerialize"} preview. Classification: ${materializationDecision.classification}. ${materializationDecision.files_replaced.length ? "The exact derived .truth file listed below will be replaced." : "No generated bytes need replacement."}\nTechnical details (IDs and hashes):\n${JSON.stringify(materializationDecision, null, 2)}`;
      };
      previewMaterialization.addEventListener("click", () => requestMaterializationPreview(false).catch(reportError));
      previewDiscard.addEventListener("click", () => requestMaterializationPreview(true).catch(reportError));
      applyMaterialization.addEventListener("click", async () => {
        if (!materializationDecision) return;
        try {
          const request = { binding_id: binding.id, expected_revision: materializationDecision.expected_revision, fingerprint: materializationDecision.fingerprint, discard_working_change: materializationDecision.discard_working_change };
          if (materializationDecision.requires_owner_authorization) request.owner_token = await ownerToken({ kind: "materialization", binding_id: binding.id, expected_revision: materializationDecision.expected_revision, fingerprint: materializationDecision.fingerprint });
          const result = await api("/api/truth/materialize", { method: "POST", body: JSON.stringify(request) });
          materializationDecision = null;
          applyMaterialization.disabled = true;
          await refresh();
          status(`Projection rematerialization: ${result.materialization}.`);
        } catch (error) { reportError(error); }
      });
      actions.append(previewRebind, applyRebind, previewExclusion, applyExclusion, previewMaterialization, previewDiscard, applyMaterialization);
      card.append(actions, output);
      bindingStatus.append(card);
    }
  }

  function renderResolved() {
    const container = byId("truth-resolved");
    container.replaceChildren();
    const active = resolved.truths.filter((truth) => truth.value === true);
    if (!active.length) container.append(element("p", "muted", "No effective true assertions. Empty context is valid."));
    for (const truth of active) {
      const card = element("article", "truth-block");
      card.dataset.control = truth.change_control;
      card.append(element("strong", "", truth.statement));
      for (const context of truth.context) card.append(element("small", "", context));
      const provenance = element("details");
      provenance.append(element("summary", "", "Resolved provenance"));
      provenance.append(element("pre", "", JSON.stringify({ id: truth.id, domain_path: truth.domain_path, origin_scope_id: truth.origin_scope_id, change_control: truth.change_control, established_revision: truth.established_revision, blocked_override_scope_ids: truth.blocked_override_scope_ids }, null, 2)));
      card.append(provenance);
      container.append(card);
    }
  }

  async function refreshResolved() {
    const scopeId = byId("truth-resolved-scope").value;
    if (!scopeId) return;
    resolved = await api(`/api/truth/resolved?scope_id=${encodeURIComponent(scopeId)}`);
    renderResolved();
  }

  function invalidatePreview(message = "Draft changed. Create a new exact preview before Apply.") {
    previewGeneration += 1;
    byId("truth-plan-apply").disabled = true;
    byId("truth-plan-review-panel").hidden = true;
    if (!pending) return;
    pending = null;
    byId("truth-apply").disabled = true;
    byId("truth-preview").textContent = message;
    status(message);
  }

  function previewSummary(preview) {
    const container = byId("truth-preview");
    container.replaceChildren();
    container.append(element("p", "", preview.requires_owner_authorization
      ? "This exact change affects owner-controlled canonical state and requires a one-time local browser confirmation."
      : "This exact change is ready for an explicit Apply."));
    const rows = [
      ["Revision", `${preview.expected_revision} → ${preview.candidate_revision}`],
      ["Assignment impact", preview.active_assignment_changes.join(", ") || "none"],
      ["Effective additions", preview.effective_context_additions.join(", ") || "none"],
      ["Effective removals", preview.effective_context_removals.join(", ") || "none"],
      ["Backup", preview.backup_recommended ? "recommended" : "optional"],
    ];
    for (const [label, value] of rows) {
      const row = element("div", "truth-impact");
      row.append(element("strong", "", label), element("p", "", value));
      container.append(row);
    }
    byId("truth-preview-technical").textContent = JSON.stringify({ ledger_id: preview.ledger_id, expected_revision: preview.expected_revision, fingerprint: preview.fingerprint, operation: preview.operation, projection_scope_ids: preview.projection_scope_ids, warnings: preview.warnings }, null, 2);
    byId("truth-apply").disabled = false;
  }

  async function requestPreview(nextOperation) {
    invalidatePreview();
    const generation = previewGeneration;
    const preview = await api("/api/truth/preview", { method: "POST", body: JSON.stringify({ operation: nextOperation }) });
    if (generation !== previewGeneration) return;
    pending = { operation: preview.operation, preview };
    previewSummary(preview);
    status("Preview is current. Canonical bytes remain unchanged until Apply.");
  }

  function renderProposalReview(container, preview) {
    container.replaceChildren();
    container.append(element("p", "truth-proposal-impact", preview.plain_language_impact || "Select or refresh the exact proposal preview to inspect its scope-qualified impact."));
    const labels = { statement: "Statement", context: "Context", change_control: "Change control", origin_scope: "Origin scope", value: "Value", domain_path: "Domain", order: "Order" };
    for (const item of preview.review_changes || []) {
      const change = element("section", "truth-review-change");
      change.dataset.scopeId = item.scope_id;
      change.dataset.truthId = item.truth_id;
      change.append(element("h4", "", `Affected scope: ${item.scope_id} · Truth: ${item.truth_id}`));
      const fields = element("dl");
      for (const [field, label] of Object.entries(labels)) {
        if (!Object.hasOwn(item.changes, field)) continue;
        fields.append(element("dt", "", label));
        for (const [side, heading] of [["before", "Before"], ["after", "After"]]) {
          const value = item.changes[field][side];
          const row = element("dd");
          row.append(element("strong", "muted", heading));
          if (Array.isArray(value) && value.length) {
            const list = element("ul");
            for (const text of value) list.append(element("li", "truth-review-text", text));
            row.append(list);
          } else {
            const text = value === null ? (field === "value" ? "Unset" : "Not present")
              : Array.isArray(value) ? "No context"
                : field === "change_control" ? ({ owner_only: "Owner only", scope_override: "Scope override", editable: "Editable" }[value] || value)
                  : field === "value" ? (value ? "True" : "False") : value;
            row.append(element("p", "truth-review-text", text));
          }
          fields.append(row);
        }
      }
      change.append(fields);
      if (!Object.keys(item.changes).length) change.append(element("p", "", "Definition details changed. Inspect the technical evidence on the proposal card."));
      container.append(change);
    }
  }

  async function ownerToken(challengeRequest, review = null) {
    const challenge = await api("/api/truth/owner/challenge", { method: "POST", body: JSON.stringify(challengeRequest) });
    const dialog = byId("truth-owner-dialog");
    const form = byId("truth-owner-form");
    const reviewRegion = byId("truth-owner-review");
    reviewRegion.replaceChildren();
    reviewRegion.hidden = !review;
    if (review) {
      if (review.plan?.operations) renderPlanReview(reviewRegion, review);
      else renderProposalReview(reviewRegion, review);
    }
    byId("truth-owner-phrase").textContent = challenge.confirmation_text;
    byId("truth-owner-input").value = "";
    dialog.showModal();
    if (review) reviewRegion.focus();
    const confirmationText = await new Promise((resolve, reject) => {
      form.onsubmit = (event) => {
        event.preventDefault();
        dialog.close();
        resolve(byId("truth-owner-input").value);
      };
      byId("truth-owner-cancel").onclick = () => {
        dialog.close();
        reject(new Error("Owner confirmation was cancelled."));
      };
      dialog.oncancel = (event) => {
        event.preventDefault();
        dialog.close();
        reject(new Error("Owner confirmation was cancelled."));
      };
    });
    const confirmed = await api("/api/truth/owner/confirm", { method: "POST", body: JSON.stringify({ challenge_id: challenge.challenge_id, confirmation_text: confirmationText }) });
    return confirmed.owner_token;
  }

  async function applyPending() {
    if (!pending || applying) return;
    const selected = pending;
    applying = true;
    byId("truth-apply").disabled = byId("truth-plan-apply").disabled = true;
    try {
    status("Applying the exact canonical preview...");
    const isPlan = Boolean(selected.plan);
    const request = isPlan ? { plan: selected.plan, fingerprint: selected.preview.fingerprint }
      : { operation: selected.operation, expected_revision: selected.preview.expected_revision, fingerprint: selected.preview.fingerprint };
    if (selected.preview.requires_owner_authorization) request.owner_token = await ownerToken({ kind: isPlan ? "plan" : "operation", ...request }, isPlan ? selected.preview : null);
    const result = await api(isPlan ? "/api/truth/plan/apply" : "/api/truth/apply", { method: "POST", body: JSON.stringify(request) });
    pending = null;
    byId("truth-plan-review-panel").hidden = true;
    byId("truth-apply").disabled = true;
    byId("truth-preview").textContent = "Applied. Create another exact preview for the next mutation.";
    await refresh();
    status(`Canonical ledger revision ${result.revision} committed. Materialization: ${result.materialization}.`);
    } finally {
      applying = false;
      byId("truth-apply").disabled = !pending;
      byId("truth-plan-apply").disabled = !pending?.plan;
    }
  }

  function renderPlanRows() {
    const scopes = activeScopes().map((scope) => ({ value: scope.id, label: scopeLabel(scope) }));
    fillSelect(byId("truth-plan-default-scope"), scopes);
    const container = byId("truth-plan-rows");
    container.replaceChildren();
    byId("truth-plan-select-all").checked = false;
    for (const truth of activeTruths()) {
      const row = element("div", "truth-plan-row");
      row.dataset.truthId = truth.id;
      const label = element("label", "truth-plan-select");
      const selected = element("input");
      selected.type = "checkbox";
      selected.dataset.planSelect = "true";
      label.append(selected, element("span", "", truth.statement));
      const scopeLabelNode = element("label", "", "Scope");
      const scope = element("select");
      scope.dataset.planScope = "true";
      fillSelect(scope, scopes, byId("truth-plan-default-scope").value);
      scopeLabelNode.append(scope);
      const valueLabel = element("label", "", "Assignment");
      const value = element("select");
      value.dataset.planValue = "true";
      fillSelect(value, ["true", "false", "unset"].map((item) => ({ value: item, label: item[0].toUpperCase() + item.slice(1) })));
      valueLabel.append(value);
      row.append(label, element("small", "muted", `${truth.id} · default control: ${truth.default_change_control.replaceAll("_", " ")}`), scopeLabelNode, valueLabel);
      container.append(row);
    }
  }

  async function requestPlanPreview(plan) {
    invalidatePreview();
    const generation = previewGeneration;
    const preview = await api("/api/truth/plan/preview", { method: "POST", body: JSON.stringify({ plan }) });
    if (generation !== previewGeneration) return;
    pending = { plan: preview.plan, preview };
    previewSummary(preview);
    byId("truth-preview-technical").textContent = JSON.stringify(preview, null, 2);
    renderPlanReview(byId("truth-plan-review"), preview);
    byId("truth-plan-review-panel").hidden = false;
    byId("truth-plan-apply").disabled = false;
    byId("truth-plan-review-panel").scrollIntoView({ block: "start" });
    status(`Review all ${plan.operations.length} changes. The whole plan applies once.`);
  }

  function renderPlanReview(container, preview) {
    container.replaceChildren();
    container.append(element("p", "", `${preview.plan.operations.length} changes · revision ${preview.expected_revision} → ${preview.candidate_revision} · ${preview.requires_owner_authorization ? "one owner confirmation required" : "explicit Apply required"}.`));
    const valueText = (value) => value === null ? "Not present" : typeof value === "boolean" ? (value ? "True" : "False") : String(value).replaceAll("owner_only", "Owner only").replaceAll("scope_override", "Scope override");
    function record(parent, value, prefix = "") {
      if (value !== null && typeof value === "object") {
        if (!Object.keys(value).length) parent.append(element("p", "", `${prefix}: None`));
        for (const [key, child] of Object.entries(value)) record(parent, child, prefix ? `${prefix} / ${key.replaceAll("_", " ")}` : key.replaceAll("_", " "));
      } else parent.append(element("p", "truth-review-text", `${prefix ? `${prefix}: ` : ""}${valueText(value)}`));
    }
    for (const change of preview.operation_changes) {
      const section = element("section", "truth-plan-change");
      section.dataset.planStep = change.step;
      const action = change.kind.replaceAll("_", " ");
      section.append(element("h4", "", `${change.step}. ${action[0].toUpperCase() + action.slice(1)} · ${change.truth_id || change.scope_id || "history event"}`));
      if (change.statement) section.append(element("p", "truth-review-text", change.statement));
      for (const text of change.context) section.append(element("p", "truth-review-text", text));
      if (change.scope_id) section.append(element("p", "", `Scope: ${change.scope_id}`));
      if (change.before?.entity === "assignment" || change.after?.entity === "assignment"
          || ["assign_true", "assign_false", "unset_assignment", "reaffirm"].includes(change.kind)) {
        const describe = (item) => item ? `${valueText(item.value)} · ${valueText(item.change_control)}` : "Unset (inherit)";
        section.append(element("p", "", `Local assignment before: ${describe(change.before?.record)}`));
        section.append(element("p", "", `Local assignment after: ${describe(change.after?.record)}`));
      } else {
        section.append(element("strong", "", "Before"));
        record(section, change.before?.record ?? null);
        section.append(element("strong", "", "After"));
        record(section, change.after?.record ?? null);
      }
      container.append(section);
    }
    container.append(element("h4", "", "Final resolved context"));
    const resolvedReview = element("div");
    renderProposalReview(resolvedReview, preview);
    container.append(resolvedReview, element("p", "", `Projection refresh after commit: ${preview.projection_binding_ids.join(", ") || "No configured bindings"}. Target scopes: ${preview.projection_scope_ids.join(", ") || "none"}.`));
    const details = element("details");
    details.append(element("summary", "", "Exact plan and fingerprint"), element("pre", "truth-review-text", JSON.stringify({ plan: preview.plan, fingerprint: preview.fingerprint, operation_changes: preview.operation_changes }, null, 2)));
    container.append(details);
  }

  function renderProposals(document) {
    const container = byId("truth-proposals");
    container.replaceChildren();
    const proposals = document.proposals.filter((proposal) => proposal.status === "pending");
    if (!proposals.length) container.append(element("p", "muted", "No pending proposals."));
    for (const proposal of proposals) {
      const card = element("article", "truth-proposal");
      let decision = proposal.decision;
      card.append(element("strong", "", `${proposal.plan.steps.length} exact step(s) · ${proposal.origin}`));
      card.append(element("p", "", `Targets ${proposal.truth_id || "multiple truths"} at base revision ${proposal.base_revision}. Decision status: ${decision.status}.`));
      const review = element("div", "truth-proposal-review");
      renderProposalReview(review, decision);
      card.append(review);
      const details = element("details");
      details.append(element("summary", "", "Inspect exact plan and technical evidence"));
      details.append(element("pre", "", JSON.stringify({ id: proposal.id, projection_hash: proposal.projection_hash, plan: proposal.plan, before: proposal.before, after: proposal.after }, null, 2)));
      card.append(details);
      let choice = null;
      const selectedPlan = element("pre", "truth-selected-plan", "Select a decision to preview its exact canonical plan.");
      if (proposal.plan.withdrawal_choices.length) {
        const label = element("label", "", "Withdrawal decision");
        choice = element("select");
        const blank = element("option", "", "Select a decision");
        blank.value = "";
        choice.append(blank);
        for (const value of proposal.plan.withdrawal_choices) {
          const option = element("option", "", value === "false" ? "Set false" : value === "unset" ? "Unset / inherit" : value === "archive" ? "Archive truth" : "Reject proposal");
          option.value = value;
          choice.append(option);
        }
        label.append(choice);
        card.append(label);
      }
      card.append(selectedPlan);
      const actions = element("div", "truth-proposal-actions");
      const accept = element("button", "", "Accept exact plan");
      const reject = element("button", "secondary", "Reject and restore projection");
      const applyReject = element("button", "danger", "Apply exact rejection");
      accept.type = reject.type = applyReject.type = "button";
      applyReject.disabled = true;
      let rejectionDecision = null;
      accept.disabled = decision.status !== "ready" || Boolean(choice);
      if (choice) {
        choice.addEventListener("change", async () => {
          decision = { status: "selection_required" };
          renderProposalReview(review, decision);
          accept.disabled = true;
          selectedPlan.textContent = "Select a decision to preview its exact canonical plan.";
          if (!choice.value) return;
          try {
            const preview = await api("/api/truth/proposal/preview", { method: "POST", body: JSON.stringify({ proposal_id: proposal.id, withdrawal_choice: choice.value }) });
            if (choice.value !== preview.selected_withdrawal_choice) return;
            decision = { ...preview, status: "ready" };
            renderProposalReview(review, decision);
            selectedPlan.textContent = `Selected ${choice.value}. ${preview.plan.steps.length} exact canonical step(s).\n${JSON.stringify({ affected_truth_ids: preview.affected_truth_ids, affected_scope_ids: preview.affected_scope_ids, affected_assignment_ids: preview.affected_assignment_ids, effective_context_additions: preview.effective_context_additions, effective_context_removals: preview.effective_context_removals, backup_recommended: preview.backup_recommended, requires_owner_authorization: preview.requires_owner_authorization, fingerprint: preview.fingerprint, plan: preview.plan }, null, 2)}`;
            accept.disabled = false;
          } catch (error) { reportError(error); }
        });
      }
      accept.addEventListener("click", async () => {
        try {
          if (choice && (!choice.value || decision.status !== "ready")) return;
          status("Applying the exact proposal...");
          const request = { proposal_id: proposal.id, expected_revision: decision.expected_revision, fingerprint: decision.fingerprint, ...(choice ? { withdrawal_choice: choice.value } : {}) };
          if (decision.requires_owner_authorization) request.owner_token = await ownerToken({ kind: "proposal", proposal_id: proposal.id, expected_revision: decision.expected_revision, fingerprint: decision.fingerprint, ...(choice ? { withdrawal_choice: choice.value } : {}) }, decision);
          const result = await api("/api/truth/proposal/accept", { method: "POST", body: JSON.stringify(request) });
          await refresh();
          status(`Proposal accepted. Materialization: ${result.materialization}.`);
        } catch (error) { reportError(error); }
      });
      reject.addEventListener("click", async () => {
        try {
          rejectionDecision = await api("/api/truth/proposal/reject/preview", { method: "POST", body: JSON.stringify({ proposal_id: proposal.id }) });
          applyReject.disabled = false;
          selectedPlan.textContent = `Reject proposal ${proposal.id}. The exact unchanged working copy will be restored to canonical generated bytes.\n${JSON.stringify(rejectionDecision, null, 2)}`;
          status("Exact proposal rejection preview is ready.");
        } catch (error) { reportError(error); }
      });
      applyReject.addEventListener("click", async () => {
        if (!rejectionDecision) return;
        try {
          status("Rejecting the exact proposal and restoring derived state...");
          const result = await api("/api/truth/proposal/reject", { method: "POST", body: JSON.stringify({ proposal_id: proposal.id, expected_revision: rejectionDecision.expected_revision, fingerprint: rejectionDecision.fingerprint }) });
          rejectionDecision = null;
          applyReject.disabled = true;
          await refresh();
          status(`Proposal rejected. Materialization: ${result.materialization}.`);
        } catch (error) { reportError(error); }
      });
      actions.append(accept, reject, applyReject);
      card.append(actions);
      container.append(card);
    }
    for (const proposal of document.proposals.filter((item) => item.status !== "pending").slice(-10).reverse()) {
      const decided = element("article", "truth-proposal-decided");
      decided.dataset.proposalStatus = proposal.status;
      decided.append(element("strong", "", `${proposal.status}: ${proposal.id}`));
      decided.append(element("p", "muted", `${proposal.plan.steps.length} exact step(s) retained in canonical history.`));
      container.append(decided);
    }
  }

  function renderHistory(history) {
    const list = byId("truth-history");
    list.replaceChildren();
    for (const event of [...history.events].reverse().slice(0, 75)) {
      const item = element("li");
      item.append(element("strong", "", `${event.kind} · revision ${event.revision}`));
      item.append(element("small", "muted", ` ${event.occurred_at}`));
      if (event.before || event.after) {
        const details = element("details");
        details.append(element("summary", "", "Exact before and after"));
        details.append(element("pre", "", JSON.stringify({ before: event.before, after: event.after }, null, 2)));
        item.append(details);
      }
      if (event.operation && (event.before || event.after) && event.kind !== "truth_reverted") {
        const revert = element("button", "secondary", "Preview exact revert");
        revert.type = "button";
        revert.addEventListener("click", () => requestPreview(operation("revert", { target_event_id: event.id })).catch(reportError));
        item.append(revert);
      }
      list.append(item);
    }
  }

  async function refresh() {
    invalidatePreview();
    const [nextState, proposals, history, materialization] = await Promise.all([
      api("/api/truth/state"), api("/api/truth/proposals"), api("/api/truth/history"), api("/api/truth/materialization"),
    ]);
    state = nextState;
    renderState(materialization);
    renderProposals(proposals);
    renderHistory(history);
    status(`Ledger ${state.ledger_id} · revision ${state.revision} · ${materialization.configured ? "bindings configured" : "no bindings configured"}`);
    await refreshResolved();
  }

  function reportError(error) {
    status(error instanceof Error ? error.message : "Truth operation failed.", true);
  }

  function resolvedDocument(format) {
    const truths = resolved ? resolved.truths.filter((truth) => truth.value === true) : [];
    const document = { schema: "nobodyworld.truth/resolved-ui-v1", ledger_id: resolved?.ledger_id, ledger_revision: resolved?.ledger_revision, target_scope_id: resolved?.target_scope_id, scope_chain: resolved?.scope_chain, instructions: ["Every listed statement is established true context.", "owner_only changes require a proposal and trusted owner confirmation."], truths };
    if (format === "json") return JSON.stringify(document, null, 2);
    if (format === "markdown") return ["# Effective truths", "", `Ledger revision: ${document.ledger_revision}`, "", ...truths.map((truth) => `- **${truth.id}** — ${truth.statement}\n  - Scope: ${truth.origin_scope_id}; control: ${truth.change_control}; revision: ${truth.established_revision}`)].join("\n");
    if (format === "agent") return ["# Agent context", ...document.instructions.map((line) => `- ${line}`), "", ...truths.map((truth) => `[${truth.id}] ${truth.statement}`)].join("\n");
    const output = [`schema: ${document.schema}`, `ledger_id: ${document.ledger_id}`, `ledger_revision: ${document.ledger_revision}`, `target_scope_id: ${document.target_scope_id}`, "truths:"];
    for (const truth of truths) output.push(`  - id: ${truth.id}`, `    statement: ${JSON.stringify(truth.statement)}`, `    origin_scope_id: ${truth.origin_scope_id}`, `    change_control: ${truth.change_control}`, `    established_revision: ${truth.established_revision}`);
    return output.join("\n");
  }

  const lines = (value) => value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  const domains = (value) => value.split(".").map((part) => part.trim()).filter(Boolean);

  function bind() {
    byId("truth-plan-form").addEventListener("submit", (event) => {
      event.preventDefault();
      const operations = [...byId("truth-plan-rows").children].filter((row) => row.querySelector("[data-plan-select]").checked).map((row) => {
        const value = row.querySelector("[data-plan-value]").value;
        return operation(value === "unset" ? "unset_assignment" : `assign_${value}`, { truth_id: row.dataset.truthId, scope_id: row.querySelector("[data-plan-scope]").value });
      });
      requestPlanPreview({ plan_id: `plan.${crypto.randomUUID()}`, expected_revision: state.revision, operations }).catch(reportError);
    });
    byId("truth-plan-select-all").addEventListener("change", (event) => {
      [...byId("truth-plan-rows").querySelectorAll("[data-plan-select]")].forEach((input, index) => { input.checked = event.target.checked && index < 100; });
    });
    byId("truth-plan-default-scope").addEventListener("change", (event) => {
      for (const scope of byId("truth-plan-rows").querySelectorAll("[data-plan-scope]")) scope.value = event.target.value;
    });
    byId("truth-plan-import-form").addEventListener("submit", (event) => {
      event.preventDefault();
      try { requestPlanPreview(JSON.parse(byId("truth-plan-json").value)).catch(reportError); }
      catch { invalidatePreview(); reportError(new Error("Enter a valid plan JSON object.")); }
    });
    byId("truth-plan-apply").addEventListener("click", () => applyPending().catch(reportError));
    byId("app-mode-ledger").addEventListener("click", () => refresh().catch(reportError));
    byId("truth-resolved-scope").addEventListener("change", () => refreshResolved().catch(reportError));
    byId("truth-selected-scope").addEventListener("change", hydrateScope);
    byId("truth-selected-definition").addEventListener("change", hydrateTruth);
    byId("truth-scope-form").addEventListener("submit", (event) => {
      event.preventDefault();
      const kind = byId("truth-scope-kind").value;
      requestPreview(operation("create_scope", { scope_id: byId("truth-scope-id").value.trim(), payload: { kind, parent_id: byId("truth-scope-parent").value, title: byId("truth-scope-title").value.trim(), order: 0, ...(kind === "branch" && byId("truth-scope-ref").value.trim() ? { ref: byId("truth-scope-ref").value.trim() } : {}) } })).catch(reportError);
    });
    byId("truth-scope-maintenance-form").addEventListener("submit", (event) => {
      event.preventDefault();
      const scope = selectedScope();
      if (!scope) return;
      const parent = byId("truth-selected-scope-parent").value;
      requestPreview(operation(parent !== (scope.parent_id || "") ? "rescope" : "update_scope", { scope_id: scope.id, payload: parent !== (scope.parent_id || "") ? { parent_id: parent } : { title: byId("truth-selected-scope-title").value.trim(), order: Number(byId("truth-selected-scope-order").value) } })).catch(reportError);
    });
    byId("truth-scope-archive").addEventListener("click", () => { const scope = selectedScope(); if (scope) requestPreview(operation("archive_scope", { scope_id: scope.id })).catch(reportError); });
    byId("truth-definition-form").addEventListener("submit", (event) => {
      event.preventDefault();
      requestPreview(operation("create_truth", { truth_id: byId("truth-id").value.trim(), payload: { statement: byId("truth-statement").value.trim(), context: lines(byId("truth-context").value), domain_path: domains(byId("truth-domain").value), order: 0, default_change_control: byId("truth-default-control").value } })).catch(reportError);
    });
    byId("truth-definition-maintenance-form").addEventListener("submit", (event) => {
      event.preventDefault();
      const truth = selectedTruth();
      if (!truth) return;
      requestPreview(operation("update_truth", { truth_id: truth.id, payload: { statement: byId("truth-selected-statement").value.trim(), context: lines(byId("truth-selected-context").value), domain_path: domains(byId("truth-selected-domain").value), order: Number(byId("truth-selected-order").value), default_change_control: byId("truth-selected-default-control").value } })).catch(reportError);
    });
    byId("truth-definition-archive").addEventListener("click", () => { const truth = selectedTruth(); if (truth) requestPreview(operation("archive_truth", { truth_id: truth.id })).catch(reportError); });
    byId("truth-assignment-form").addEventListener("submit", (event) => {
      event.preventDefault();
      const value = document.querySelector('input[name="truth-value"]:checked').value;
      requestPreview(operation(value === "unset" ? "unset_assignment" : `assign_${value}`, { truth_id: byId("truth-assignment-truth").value, scope_id: byId("truth-assignment-scope").value })).catch(reportError);
    });
    byId("truth-change-control").addEventListener("click", () => requestPreview(operation("change_control", { truth_id: byId("truth-assignment-truth").value, scope_id: byId("truth-assignment-scope").value, payload: { change_control: byId("truth-assignment-control").value } })).catch(reportError));
    byId("truth-reaffirm").addEventListener("click", () => requestPreview(operation("reaffirm", { truth_id: byId("truth-assignment-truth").value, scope_id: byId("truth-assignment-scope").value })).catch(reportError));
    byId("truth-apply").addEventListener("click", () => applyPending().catch(reportError));
    byId("truth-sync").addEventListener("click", async () => {
      try {
        status("Reconciling the exact working copy...");
        const result = await api("/api/truth/sync", { method: "POST", body: "{}" });
        await refresh();
        status(`Reconciliation complete. Materialization: ${result.materialization}.`);
      } catch (error) { reportError(error); }
    });
    byId("truth-materialize").addEventListener("click", async () => {
      const first = document.querySelector('[data-truth-action="preview-materialization"]');
      if (first) {
        first.focus();
        first.click();
      } else status("No repository binding is configured for rematerialization.");
    });
    byId("truth-refresh-proposals").addEventListener("click", async () => {
      try {
        status("Refreshing Ledger state...");
        await refresh();
        status("Ledger state refresh complete.");
      } catch (error) { reportError(error); }
    });
    for (const format of ["json", "yaml", "markdown", "agent"]) byId(`truth-format-${format}`).addEventListener("click", () => { const output = byId("truth-format-output"); output.textContent = resolvedDocument(format); output.hidden = false; });
    byId("truth-ledger").addEventListener("input", (event) => { if (!event.target.closest("#truth-owner-dialog")) invalidatePreview(); });
    if (new URLSearchParams(window.location.hash.replace(/^#/, "")).get("mode") === "ledger") refresh().catch(reportError);
  }

  bind();
})();
}
