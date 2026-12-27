"use strict";

class FollowThroughRevisionLedger {
  constructor(initialRevision = 1) {
    this.globalRevision = this.normalize(initialRevision, 1);
    this.selectedRecordRevision = null;
  }

  normalize(value, fallback) {
    const candidate = Number(value);
    return Number.isSafeInteger(candidate) && candidate > 0 ? candidate : fallback;
  }

  observeGlobal(value) {
    this.globalRevision = Math.max(
      this.globalRevision,
      this.normalize(value, this.globalRevision),
    );
    return this.globalRevision;
  }

  commitSelected(value) {
    const committedRevision = this.normalize(value, this.globalRevision);
    this.observeGlobal(committedRevision);
    this.selectedRecordRevision = committedRevision;
    return committedRevision;
  }

  clearSelected() {
    this.selectedRecordRevision = null;
  }

  selectedExpectedRevision() {
    if (this.selectedRecordRevision === null) {
      throw new Error("The selected record form is not bound to a follow-through revision.");
    }
    return this.selectedRecordRevision;
  }
}

async function prepareFollowThroughSelection({
  recordId,
  loadDetail,
  loadContext,
  isCurrent,
}) {
  const detail = await loadDetail(recordId);
  if (!isCurrent()) return null;
  const nextRecord = detail.record;
  const nextEvents = Array.isArray(detail.events) ? detail.events : [];
  const contextLoaded = await loadContext(nextRecord.node_id);
  if (!contextLoaded || !isCurrent()) return null;
  return {
    record: nextRecord,
    events: nextEvents,
    followThroughRevision: detail.follow_through_revision,
  };
}

function selectedMutationIdentity(revisions, recordId) {
  return {
    expected_revision: revisions.selectedExpectedRevision(),
    record_id: recordId,
  };
}

function followThroughReviewSessionIds(value) {
  const plural = Array.isArray(value && value.linked_review_session_ids)
    ? value.linked_review_session_ids
    : [];
  const fallback = value && value.linked_review_session_id
    ? [value.linked_review_session_id]
    : [];
  return [...new Set((plural.length ? plural : fallback).map(String).filter(Boolean))];
}

function followThroughReviewSessionPayload(ids) {
  return { linked_review_session_ids: [...new Set(ids.map(String).filter(Boolean))] };
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    FollowThroughRevisionLedger,
    followThroughReviewSessionIds,
    followThroughReviewSessionPayload,
    prepareFollowThroughSelection,
    selectedMutationIdentity,
  };
}

if (typeof document !== "undefined") {
(() => {
  const NON_CAUSALITY_NOTICE = "The measure changed after this follow-through record was created. This observational comparison does not establish causation.";
  const LONGITUDINAL_OVERLAY_TYPES = Object.freeze({
    record_creation: "Record created",
    activation: "Record activated",
    observation: "Observation recorded",
    completion: "Record completed",
    abandonment: "Record abandoned",
    baseline_snapshot: "Baseline snapshot",
    follow_up_snapshot: "Follow-up snapshot",
  });
  const OVERLAY_NON_CAUSALITY_NOTICE = "Temporal annotation only. Its position relative to measure snapshots does not establish causation or effectiveness.";
  const ui = {
    dashboard: document.querySelector("#follow-through-dashboard"),
    summary: document.querySelector("#follow-through-summary"),
    plannedCount: document.querySelector("#follow-through-count-planned"),
    activeCount: document.querySelector("#follow-through-count-active"),
    completedCount: document.querySelector("#follow-through-count-completed"),
    abandonedCount: document.querySelector("#follow-through-count-abandoned"),
    search: document.querySelector("#follow-through-search"),
    statusFilter: document.querySelector("#follow-through-status-filter"),
    typeFilter: document.querySelector("#follow-through-type-filter"),
    nodeFilter: document.querySelector("#follow-through-node-filter"),
    measureFilter: document.querySelector("#follow-through-measure-filter"),
    list: document.querySelector("#follow-through-list"),
    selectedTitle: document.querySelector("#follow-through-selected-title"),
    selectedStatus: document.querySelector("#follow-through-selected-status"),
    selectedLinks: document.querySelector("#follow-through-selected-links"),
    selectedDescription: document.querySelector("#follow-through-selected-description"),
    selectedRationale: document.querySelector("#follow-through-selected-rationale"),
    createForm: document.querySelector("#follow-through-create-form"),
    recordType: document.querySelector("#follow-through-record-type"),
    nodeId: document.querySelector("#follow-through-node-id"),
    title: document.querySelector("#follow-through-title"),
    description: document.querySelector("#follow-through-description"),
    targetDate: document.querySelector("#follow-through-target-date"),
    rationale: document.querySelector("#follow-through-rationale"),
    tags: document.querySelector("#follow-through-tags"),
    confirmCreate: document.querySelector("#follow-through-confirm-create"),
    sourceLinks: document.querySelector("#follow-through-source-links"),
    create: document.querySelector("#follow-through-create"),
    update: document.querySelector("#follow-through-update"),
    clearDraft: document.querySelector("#follow-through-clear-draft"),
    transitionNote: document.querySelector("#follow-through-transition-note"),
    activate: document.querySelector("#follow-through-activate"),
    complete: document.querySelector("#follow-through-complete"),
    abandon: document.querySelector("#follow-through-abandon"),
    observationForm: document.querySelector("#follow-through-observation-form"),
    observation: document.querySelector("#follow-through-observation"),
    observe: document.querySelector("#follow-through-observe"),
    eventTimeline: document.querySelector("#follow-through-event-timeline"),
    saveSnapshot: document.querySelector("#save-snapshot"),
    baselineSnapshot: document.querySelector("#follow-through-baseline-snapshot"),
    followUpSnapshot: document.querySelector("#follow-through-follow-up-snapshot"),
    linkBaseline: document.querySelector("#follow-through-link-baseline"),
    linkFollowUp: document.querySelector("#follow-through-link-follow-up"),
    longitudinalAttribute: document.querySelector("#follow-through-longitudinal-attribute"),
    longitudinalSummary: document.querySelector("#follow-through-longitudinal-summary"),
    measureTimeline: document.querySelector("#follow-through-measure-timeline"),
    definitionWarning: document.querySelector("#follow-through-definition-warning"),
    noncausality: document.querySelector("#follow-through-noncausality"),
    projectMatrix: document.querySelector("#follow-through-project-matrix"),
    refreshMatrix: document.querySelector("#follow-through-refresh-matrix"),
    exportJson: document.querySelector("#follow-through-export-json"),
    exportHtml: document.querySelector("#follow-through-export-html"),
    feedback: document.querySelector("#follow-through-feedback"),
  };

  const revisions = new FollowThroughRevisionLedger(1);
  let records = [];
  let selectedRecord = null;
  let selectedEvents = [];
  let workspaceState = null;
  let snapshots = [];
  let sourceDraft = emptySourceDraft();
  let recordsRequestGeneration = 0;
  let selectionRequestGeneration = 0;
  let workspaceContextRequestGeneration = 0;
  let longitudinalRequestGeneration = 0;
  let matrixRequestGeneration = 0;
  let snapshotRequestGeneration = 0;
  let intentGeneration = 0;

  function invalidateSelectionRequests() {
    intentGeneration += 1;
    recordsRequestGeneration += 1;
    selectionRequestGeneration += 1;
    workspaceContextRequestGeneration += 1;
    longitudinalRequestGeneration += 1;
    matrixRequestGeneration += 1;
    snapshotRequestGeneration += 1;
  }

  function beginMutation() {
    invalidateSelectionRequests();
    return intentGeneration;
  }

  function mutationIsCurrent(requestIntent) {
    return requestIntent === intentGeneration;
  }

  function emptySourceDraft() {
    return {
      nodeId: "",
      attributeIds: [],
      questionIds: [],
      insightId: "",
      reviewSessionIds: [],
      baselineSnapshotId: "",
      sourceKind: "",
    };
  }

  function element(tag, className = "", text = "") {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== "") node.textContent = text;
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
    const contentType = response.headers.get("content-type") || "";
    const payload = contentType.includes("application/json")
      ? await response.json()
      : await response.text();
    if (!response.ok) {
      const message = typeof payload === "object" && payload ? payload.error : payload;
      throw new Error(message || `Request failed (${response.status})`);
    }
    return payload;
  }

  function reportError(error) {
    console.error(error);
    setFeedback(error && error.message ? error.message : "Follow-through request failed.", true);
  }

  function setFeedback(message, isError = false) {
    ui.feedback.textContent = message;
    ui.feedback.classList.toggle("error", isError);
  }

  function titleCase(value) {
    return String(value || "")
      .replaceAll("_", " ")
      .replace(/\b\w/g, (letter) => letter.toUpperCase());
  }

  function timestampText(value) {
    if (!value) return "Not recorded";
    const parsed = new Date(value);
    return Number.isNaN(parsed.getTime()) ? String(value) : parsed.toLocaleString();
  }

  function scoreText(value) {
    return value === null || value === undefined ? "Not scored" : Number(value).toFixed(1);
  }

  function parseTags(value) {
    return [...new Set(String(value || "").split(",").map((item) => item.trim()).filter(Boolean))];
  }

  function nodeTitle(nodeId) {
    const node = workspaceState && workspaceState.workspace
      ? workspaceState.workspace.nodes.find((item) => item.id === nodeId)
      : null;
    return node ? node.title : nodeId;
  }

  function measureTitle(attributeId) {
    const attribute = workspaceState && workspaceState.workspace
      ? workspaceState.workspace.attributes.find((item) => item.id === attributeId)
      : null;
    return attribute ? attribute.title : attributeId;
  }

  function appendOption(select, value, label) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = label;
    select.append(option);
  }

  function populateDefinitionChoices() {
    if (!workspaceState || !workspaceState.workspace) return;
    const selectedNodeFilter = ui.nodeFilter.value;
    const selectedMeasureFilter = ui.measureFilter.value;
    const selectedNode = ui.nodeId.value;
    ui.nodeFilter.replaceChildren();
    appendOption(ui.nodeFilter, "", "All nodes");
    ui.nodeId.replaceChildren();
    for (const node of workspaceState.workspace.nodes) {
      appendOption(ui.nodeFilter, node.id, node.title);
      appendOption(ui.nodeId, node.id, node.title);
    }
    ui.measureFilter.replaceChildren();
    appendOption(ui.measureFilter, "", "All measures");
    for (const attribute of workspaceState.workspace.attributes) {
      appendOption(ui.measureFilter, attribute.id, attribute.title);
    }
    if ([...ui.nodeFilter.options].some((option) => option.value === selectedNodeFilter)) {
      ui.nodeFilter.value = selectedNodeFilter;
    }
    if ([...ui.measureFilter.options].some((option) => option.value === selectedMeasureFilter)) {
      ui.measureFilter.value = selectedMeasureFilter;
    }
    const preferredNode = selectedRecord ? selectedRecord.node_id : (sourceDraft.nodeId || selectedNode);
    if ([...ui.nodeId.options].some((option) => option.value === preferredNode)) {
      ui.nodeId.value = preferredNode;
    }
  }

  function renderCounts() {
    const counts = { planned: 0, active: 0, completed: 0, abandoned: 0 };
    for (const record of records) {
      if (Object.hasOwn(counts, record.status)) counts[record.status] += 1;
    }
    ui.plannedCount.textContent = String(counts.planned);
    ui.activeCount.textContent = String(counts.active);
    ui.completedCount.textContent = String(counts.completed);
    ui.abandonedCount.textContent = String(counts.abandoned);
  }

  function filteredRecords() {
    const search = ui.search.value.trim().toLowerCase();
    const status = ui.statusFilter.value;
    const recordType = ui.typeFilter.value;
    const nodeId = ui.nodeFilter.value;
    const attributeId = ui.measureFilter.value;
    return records.filter((record) => {
      if (status && record.status !== status) return false;
      if (recordType && record.record_type !== recordType) return false;
      if (nodeId && record.node_id !== nodeId) return false;
      if (attributeId && !(record.linked_attribute_ids || []).includes(attributeId)) return false;
      if (!search) return true;
      const searchable = [
        record.id,
        record.title,
        record.description,
        record.rationale,
        record.status,
        record.record_type,
        ...(record.tags || []),
        ...(record.linked_attribute_ids || []),
        ...(record.linked_question_ids || []),
      ].join(" ").toLowerCase();
      return searchable.includes(search);
    });
  }

  function renderList() {
    const visible = filteredRecords();
    if (!visible.length) {
      const message = records.length
        ? "No follow-through records match these filters."
        : "No follow-through records yet. Nothing is created until you deliberately submit the form.";
      ui.list.replaceChildren(element("p", "muted", message));
      return;
    }
    const fragment = document.createDocumentFragment();
    for (const record of visible) {
      const button = element("button", "follow-through-list-item");
      button.type = "button";
      button.setAttribute("role", "listitem");
      button.dataset.recordId = record.id;
      button.setAttribute("aria-current", selectedRecord && selectedRecord.id === record.id ? "true" : "false");
      button.append(
        element("strong", "", record.title),
        element("span", `follow-through-status ${record.status}`, titleCase(record.status)),
        element("small", "", `${titleCase(record.record_type)} · ${nodeTitle(record.node_id)} · Updated ${timestampText(record.updated_at)}`),
      );
      button.addEventListener("click", () => selectRecord(record.id).catch(reportError));
      fragment.append(button);
    }
    ui.list.replaceChildren(fragment);
  }

  function linkChip(text) {
    return element("span", "follow-through-link-chip", text);
  }

  function recordLinkLabels(record) {
    const labels = [`Node: ${nodeTitle(record.node_id)}`];
    for (const attributeId of record.linked_attribute_ids || []) labels.push(`Measure: ${measureTitle(attributeId)}`);
    for (const questionId of record.linked_question_ids || []) labels.push(`Evidence: ${questionId}`);
    if (record.linked_insight_id) labels.push(`Insight: ${record.linked_insight_id}`);
    const reviewSessionIds = followThroughReviewSessionIds(record);
    for (const reviewSessionId of reviewSessionIds) labels.push(`Review: ${reviewSessionId}`);
    if (record.baseline_snapshot_id) labels.push(`Baseline: ${record.baseline_snapshot_id}`);
    if (record.follow_up_snapshot_id) labels.push(`Follow-up: ${record.follow_up_snapshot_id}`);
    return labels;
  }

  function renderSelectedRecord() {
    if (!selectedRecord) {
      ui.selectedTitle.textContent = "Select a record";
      ui.selectedStatus.textContent = "No record selected";
      ui.selectedStatus.className = "follow-through-status";
      ui.selectedDescription.textContent = "";
      ui.selectedRationale.textContent = "";
      ui.selectedLinks.textContent = "Choose a record to inspect its evidence links.";
      for (const control of [ui.update, ui.activate, ui.complete, ui.abandon, ui.observe, ui.exportJson, ui.exportHtml]) control.disabled = true;
      renderEvents();
      renderSnapshots();
      return;
    }
    ui.selectedTitle.textContent = selectedRecord.title;
    ui.selectedStatus.textContent = `${titleCase(selectedRecord.status)} ${titleCase(selectedRecord.record_type)}`;
    ui.selectedStatus.className = `follow-through-status ${selectedRecord.status}`;
    ui.selectedDescription.textContent = selectedRecord.description || "No description recorded.";
    ui.selectedRationale.textContent = selectedRecord.rationale
      ? `Rationale: ${selectedRecord.rationale}`
      : "No rationale recorded.";
    ui.selectedLinks.replaceChildren(...recordLinkLabels(selectedRecord).map(linkChip));
    const open = ["planned", "active"].includes(selectedRecord.status);
    ui.update.disabled = !open;
    ui.activate.disabled = selectedRecord.status !== "planned";
    ui.complete.disabled = !open;
    ui.abandon.disabled = !open;
    ui.observe.disabled = false;
    ui.exportJson.disabled = false;
    ui.exportHtml.disabled = false;
    renderEvents();
    renderSnapshots();
  }

  function renderEvents() {
    if (!selectedRecord) {
      ui.eventTimeline.replaceChildren(element("li", "muted", "Select a record to view its events."));
      return;
    }
    if (!selectedEvents.length) {
      ui.eventTimeline.replaceChildren(element("li", "muted", "No events recorded."));
      return;
    }
    const fragment = document.createDocumentFragment();
    for (const event of selectedEvents) {
      const item = element("li", "follow-through-event");
      const status = event.previous_status && event.current_status && event.previous_status !== event.current_status
        ? ` · ${titleCase(event.previous_status)} → ${titleCase(event.current_status)}`
        : "";
      item.append(
        element("strong", "", `${titleCase(event.kind)}${status}`),
        element("small", "muted", `${timestampText(event.occurred_at)} · ${titleCase(event.origin)} · revision ${event.follow_through_revision}`),
      );
      if (event.note) item.append(element("p", "", event.note));
      if (event.snapshot_id) item.append(element("small", "", `Snapshot ${event.snapshot_id}`));
      if ((event.changed_fields || []).length) item.append(element("small", "", `Changed: ${event.changed_fields.join(", ")}`));
      fragment.append(item);
    }
    ui.eventTimeline.replaceChildren(fragment);
  }

  function renderSourceDraft() {
    const labels = [];
    if (sourceDraft.sourceKind) labels.push(`Source: ${titleCase(sourceDraft.sourceKind)}`);
    if (sourceDraft.nodeId) labels.push(`Node: ${nodeTitle(sourceDraft.nodeId)}`);
    for (const attributeId of sourceDraft.attributeIds) labels.push(`Measure: ${measureTitle(attributeId)}`);
    for (const questionId of sourceDraft.questionIds) labels.push(`Evidence: ${questionId}`);
    if (sourceDraft.insightId) labels.push(`Insight: ${sourceDraft.insightId}`);
    for (const reviewSessionId of sourceDraft.reviewSessionIds) labels.push(`Review: ${reviewSessionId}`);
    if (sourceDraft.baselineSnapshotId) {
      labels.push(`Baseline selected for explicit linking: ${sourceDraft.baselineSnapshotId}`);
    }
    if (!labels.length) {
      ui.sourceLinks.textContent = "No scorecard source linked yet. Use a button beside an insight, measure, evidence row, or snapshot comparison.";
      return;
    }
    ui.sourceLinks.replaceChildren(...labels.map(linkChip));
  }

  function clearHumanFields() {
    ui.title.value = "";
    ui.description.value = "";
    ui.targetDate.value = "";
    ui.rationale.value = "";
    ui.tags.value = "";
    ui.confirmCreate.checked = false;
  }

  function clearDraft({ preserveFeedback = false, refreshContext = true } = {}) {
    invalidateSelectionRequests();
    selectedRecord = null;
    selectedEvents = [];
    revisions.clearSelected();
    sourceDraft = emptySourceDraft();
    ui.recordType.disabled = false;
    ui.nodeId.disabled = false;
    ui.create.disabled = false;
    ui.sourceLinks.dataset.revisionState = "idle";
    ui.recordType.value = "action";
    const defaultNode = workspaceState && workspaceState.scorecard ? workspaceState.scorecard.node_id : "";
    if ([...ui.nodeId.options].some((option) => option.value === defaultNode)) ui.nodeId.value = defaultNode;
    clearHumanFields();
    ui.transitionNote.value = "";
    ui.observation.value = "";
    renderSourceDraft();
    renderSelectedRecord();
    renderList();
    renderLongitudinalEmpty();
    if (!preserveFeedback) setFeedback("Draft cleared. No record was created.");
    if (refreshContext) refreshCurrentContext(defaultNode).catch(reportError);
  }

  function fillFormFromRecord(record) {
    sourceDraft = {
      nodeId: record.node_id,
      attributeIds: [...(record.linked_attribute_ids || [])],
      questionIds: [...(record.linked_question_ids || [])],
      insightId: record.linked_insight_id || "",
      reviewSessionIds: followThroughReviewSessionIds(record),
      baselineSnapshotId: record.baseline_snapshot_id || "",
      sourceKind: "selected record",
    };
    ui.recordType.disabled = true;
    ui.nodeId.disabled = true;
    ui.recordType.value = record.record_type;
    ui.nodeId.value = record.node_id;
    ui.title.value = record.title;
    ui.description.value = record.description || "";
    ui.targetDate.value = record.target_date || "";
    ui.rationale.value = record.rationale || "";
    ui.tags.value = (record.tags || []).join(", ");
    ui.confirmCreate.checked = false;
    renderSourceDraft();
  }

  function populateSnapshotSelect(select, placeholder, selectedValue) {
    select.replaceChildren();
    appendOption(select, "", placeholder);
    for (const snapshot of snapshots) {
      appendOption(select, snapshot.snapshot_id, `${snapshot.label || snapshot.snapshot_id} · ${timestampText(snapshot.created_at)}`);
    }
    if ([...select.options].some((option) => option.value === selectedValue)) select.value = selectedValue;
  }

  function renderSnapshots() {
    const baselineValue = selectedRecord && selectedRecord.baseline_snapshot_id
      ? selectedRecord.baseline_snapshot_id
      : ui.baselineSnapshot.value;
    const followUpValue = selectedRecord && selectedRecord.follow_up_snapshot_id
      ? selectedRecord.follow_up_snapshot_id
      : ui.followUpSnapshot.value;
    populateSnapshotSelect(ui.baselineSnapshot, "Choose baseline", baselineValue);
    populateSnapshotSelect(ui.followUpSnapshot, "Choose follow-up", followUpValue);
    ui.baselineSnapshot.disabled = Boolean(selectedRecord && selectedRecord.baseline_snapshot_id);
    ui.followUpSnapshot.disabled = Boolean(selectedRecord && selectedRecord.follow_up_snapshot_id);
    ui.linkBaseline.disabled = !selectedRecord || Boolean(selectedRecord.baseline_snapshot_id) || !ui.baselineSnapshot.value;
    ui.linkFollowUp.disabled = !selectedRecord || !selectedRecord.baseline_snapshot_id || Boolean(selectedRecord.follow_up_snapshot_id) || !ui.followUpSnapshot.value;
  }

  function renderLongitudinalEmpty() {
    ui.longitudinalAttribute.replaceChildren();
    appendOption(ui.longitudinalAttribute, "", "Choose a linked measure");
    ui.longitudinalSummary.textContent = "Select a record with a linked measure to view its timeline.";
    ui.measureTimeline.replaceChildren();
    ui.definitionWarning.textContent = "";
    ui.definitionWarning.hidden = true;
  }

  function populateLongitudinalAttributes() {
    const current = ui.longitudinalAttribute.value;
    ui.longitudinalAttribute.replaceChildren();
    appendOption(ui.longitudinalAttribute, "", "Choose a linked measure");
    if (!selectedRecord) return;
    for (const attributeId of selectedRecord.linked_attribute_ids || []) {
      appendOption(ui.longitudinalAttribute, attributeId, measureTitle(attributeId));
    }
    if (current && [...ui.longitudinalAttribute.options].some((option) => option.value === current)) {
      ui.longitudinalAttribute.value = current;
    } else if (ui.longitudinalAttribute.options.length > 1) {
      ui.longitudinalAttribute.selectedIndex = 1;
    }
  }

  function renderLongitudinalPoint(point) {
    const row = element("article", "follow-through-point");
    row.dataset.timestamp = point.created_at || "";
    const copy = element("div", "follow-through-point-copy");
    copy.append(
      element("strong", "", point.snapshot_label || point.snapshot_id),
      element("small", "muted", `${timestampText(point.created_at)} · Score ${scoreText(point.normalized_score)} · ${Number(point.completeness || 0).toFixed(1)}% complete`),
    );
    const track = element("div", "follow-through-point-track");
    const fill = element("div", "follow-through-point-fill");
    const width = point.normalized_score === null || point.normalized_score === undefined
      ? 0
      : Math.max(0, Math.min(100, Number(point.normalized_score)));
    fill.style.width = `${width}%`;
    track.append(fill);
    row.append(copy, track);
    return row;
  }

  function overlayTimestamp(overlay) {
    return overlay.occurred_at || overlay.snapshot_created_at || overlay.created_at || "";
  }

  function renderLongitudinalOverlay(overlay) {
    const label = LONGITUDINAL_OVERLAY_TYPES[overlay.overlay_type];
    if (!label) return null;
    const annotation = element(
      "article",
      `follow-through-overlay follow-through-overlay-${overlay.overlay_type}`,
    );
    annotation.dataset.overlayType = overlay.overlay_type;
    annotation.dataset.timestamp = overlayTimestamp(overlay);
    annotation.setAttribute("role", "note");
    annotation.setAttribute("aria-label", `${label} temporal annotation`);
    const heading = element("div", "follow-through-overlay-heading");
    const time = element("time", "muted", timestampText(overlayTimestamp(overlay)));
    if (overlayTimestamp(overlay)) time.setAttribute("datetime", overlayTimestamp(overlay));
    heading.append(
      element("strong", "", label),
      time,
    );
    const identity = [overlay.record_title, overlay.record_id].filter(Boolean).join(" · ");
    annotation.append(heading);
    if (identity) annotation.append(element("p", "", identity));
    if (overlay.note) annotation.append(element("p", "", overlay.note));
    if (overlay.snapshot_id) {
      annotation.append(element("small", "follow-through-overlay-reference", `Snapshot ${overlay.snapshot_id}`));
    }
    annotation.append(element("small", "follow-through-overlay-boundary", OVERLAY_NON_CAUSALITY_NOTICE));
    return annotation;
  }

  function renderTemporalStream(points, overlays) {
    const stream = element("section", "follow-through-temporal-stream");
    stream.setAttribute("aria-label", "Measure snapshots and follow-through temporal annotations");
    const entries = [
      ...points.map((point, index) => ({
        kind: "point",
        timestamp: point.created_at || "",
        index,
        value: point,
      })),
      ...overlays
        .filter((overlay) => Object.hasOwn(LONGITUDINAL_OVERLAY_TYPES, overlay.overlay_type))
        .map((overlay, index) => ({
          kind: "overlay",
          timestamp: overlayTimestamp(overlay),
          index,
          value: overlay,
        })),
    ].sort((left, right) => {
      const timeOrder = String(left.timestamp).localeCompare(String(right.timestamp));
      if (timeOrder) return timeOrder;
      if (left.kind !== right.kind) return left.kind === "point" ? -1 : 1;
      if (left.kind === "overlay") {
        const revisionOrder = Number(left.value.follow_through_revision || 0)
          - Number(right.value.follow_through_revision || 0);
        if (revisionOrder) return revisionOrder;
        const eventOrder = String(left.value.event_id || "").localeCompare(String(right.value.event_id || ""));
        if (eventOrder) return eventOrder;
        const typeOrder = String(left.value.overlay_type || "").localeCompare(String(right.value.overlay_type || ""));
        if (typeOrder) return typeOrder;
      }
      return left.index - right.index;
    });
    for (const entry of entries) {
      const rendered = entry.kind === "point"
        ? renderLongitudinalPoint(entry.value)
        : renderLongitudinalOverlay(entry.value);
      if (rendered) stream.append(rendered);
    }
    return stream;
  }

  function renderLongitudinal(payload) {
    const series = payload.series || payload;
    const points = Array.isArray(series.points) ? series.points : [];
    const comparisons = Array.isArray(series.comparisons) ? series.comparisons : [];
    const overlays = Array.isArray(series.overlays) ? series.overlays : [];
    const recognizedOverlays = overlays.filter((overlay) => Object.hasOwn(LONGITUDINAL_OVERLAY_TYPES, overlay.overlay_type));
    ui.longitudinalSummary.textContent = `${series.title || measureTitle(series.attribute_id)} · ${titleCase(series.overall_direction || "insufficient_comparable_evidence")} · ${points.length} snapshot point${points.length === 1 ? "" : "s"} · ${series.comparable_point_count || 0} comparable · ${recognizedOverlays.length} temporal annotation${recognizedOverlays.length === 1 ? "" : "s"}`;
    const fragment = document.createDocumentFragment();
    if (points.length || recognizedOverlays.length) {
      fragment.append(renderTemporalStream(points, recognizedOverlays));
    }
    for (const comparison of comparisons) {
      const delta = comparison.score_delta === null || comparison.score_delta === undefined
        ? "Score not comparable"
        : `Score ${Number(comparison.score_delta) >= 0 ? "+" : ""}${Number(comparison.score_delta).toFixed(1)}`;
      const card = element("article", "follow-through-comparison");
      card.append(
        element("strong", "", `${comparison.previous_snapshot_id} → ${comparison.current_snapshot_id}`),
        element("p", "", `${titleCase(comparison.direction)} · ${delta}`),
        element("small", "muted", comparison.reason || "Deterministic snapshot comparison."),
      );
      if (comparison.notice) card.append(element("p", "follow-through-noncausality", comparison.notice));
      fragment.append(card);
    }
    if (!points.length) fragment.append(element("p", "muted", "No snapshots contain this linked measure yet."));
    ui.measureTimeline.replaceChildren(fragment);
    const incompatible = comparisons.find((item) => item.comparable === false);
    ui.definitionWarning.hidden = !incompatible;
    ui.definitionWarning.textContent = incompatible
      ? `Comparison refused: ${incompatible.reason || "The measure definition changed between snapshots."}`
      : "";
    ui.noncausality.textContent = series.notice || NON_CAUSALITY_NOTICE;
  }

  async function loadLongitudinal() {
    const requestGeneration = ++longitudinalRequestGeneration;
    populateLongitudinalAttributes();
    const attributeId = ui.longitudinalAttribute.value;
    const recordId = selectedRecord ? selectedRecord.id : "";
    if (!selectedRecord || !attributeId) {
      if (requestGeneration === longitudinalRequestGeneration) renderLongitudinalEmpty();
      return;
    }
    let payload;
    try {
      payload = await api(`/api/follow-through/longitudinal?record_id=${encodeURIComponent(selectedRecord.id)}&attribute_id=${encodeURIComponent(attributeId)}`);
    } catch (error) {
      if (requestGeneration === longitudinalRequestGeneration) throw error;
      return;
    }
    if (
      requestGeneration !== longitudinalRequestGeneration
      || !selectedRecord
      || selectedRecord.id !== recordId
      || ui.longitudinalAttribute.value !== attributeId
    ) return;
    renderLongitudinal(payload);
  }

  function isProjectAttribute(attributeId) {
    return Boolean(
      attributeId
      && workspaceState
      && workspaceState.workspace
      && workspaceState.workspace.attributes.some(
        (item) => item.id === attributeId && item.subject_scope === "project",
      )
    );
  }

  function projectAttributeId() {
    if (!workspaceState || !workspaceState.workspace) return "";
    if (isProjectAttribute(ui.measureFilter.value)) return ui.measureFilter.value;
    if (isProjectAttribute(ui.longitudinalAttribute.value)) return ui.longitudinalAttribute.value;
    const projectMeasure = workspaceState.workspace.attributes.find((item) => item.subject_scope === "project");
    return projectMeasure ? projectMeasure.id : "";
  }

  function renderMatrix(payload) {
    const matrix = payload.matrix || payload;
    const rows = Array.isArray(matrix.rows) ? matrix.rows : [];
    const workspaceRevision = payload.workspace_revision ?? "";
    const responsesRevision = payload.responses_revision ?? "";
    ui.projectMatrix.dataset.workspaceRevision = String(workspaceRevision);
    ui.projectMatrix.dataset.responsesRevision = String(responsesRevision);
    if (!rows.length) {
      ui.projectMatrix.replaceChildren(element("p", "muted", "No scoped project measures are available for this matrix."));
      return;
    }
    const table = element("table");
    table.dataset.workspaceRevision = String(workspaceRevision);
    table.dataset.responsesRevision = String(responsesRevision);
    const caption = element("caption", "", matrix.notice || "Project values remain separate; no combined score is produced.");
    const head = document.createElement("thead");
    const headRow = document.createElement("tr");
    for (const label of ["Measure", "Project", "Score", "Complete", "Freshness", "Due", "Unanswered", "Evidence", "Comparable"]) {
      headRow.append(element("th", "", label));
    }
    head.append(headRow);
    const body = document.createElement("tbody");
    for (const row of rows) {
      for (const cell of row.cells || []) {
        const bodyRow = document.createElement("tr");
        bodyRow.dataset.attributeId = String(row.attribute_id || cell.attribute_id || "");
        bodyRow.dataset.nodeId = String(cell.node_id || "");
        bodyRow.dataset.comparable = cell.comparable ? "true" : "false";
        bodyRow.dataset.definitionSha256 = String(cell.definition_sha256 || "");
        bodyRow.dataset.score = cell.normalized_score === null || cell.normalized_score === undefined
          ? ""
          : String(cell.normalized_score);
        bodyRow.dataset.completeness = cell.completeness === null || cell.completeness === undefined
          ? ""
          : String(cell.completeness);
        bodyRow.dataset.freshness = cell.freshness === null || cell.freshness === undefined
          ? ""
          : String(cell.freshness);
        bodyRow.dataset.incompatibilityReason = String(cell.incompatibility_reason || "");
        bodyRow.append(
          element("td", "", row.title || row.attribute_id),
          element("td", "", cell.node_title || cell.node_id),
          element("td", "", scoreText(cell.normalized_score)),
          element("td", "", `${Number(cell.completeness || 0).toFixed(1)}%`),
          element("td", "", cell.freshness === null || cell.freshness === undefined ? "Not available" : `${Number(cell.freshness).toFixed(1)}%`),
          element("td", "", String(cell.due_count || 0)),
          element("td", "", String(cell.unanswered_count || 0)),
          element("td", "", String(cell.evidence_count || 0)),
          element("td", "", cell.comparable ? "Yes" : (cell.incompatibility_reason || "No")),
        );
        body.append(bodyRow);
      }
    }
    table.append(caption, head, body);
    ui.projectMatrix.replaceChildren(table);
  }

  async function waitForNewSnapshot(previousIds, attempts = 30) {
    const requestGeneration = ++snapshotRequestGeneration;
    const recordId = selectedRecord ? selectedRecord.id : "";
    const nodeId = selectedRecord
      ? selectedRecord.node_id
      : (workspaceState && workspaceState.scorecard ? workspaceState.scorecard.node_id : "");
    if (!nodeId) return;
    for (let attempt = 0; attempt < attempts; attempt += 1) {
      await new Promise((resolve) => window.setTimeout(resolve, 100));
      let history;
      try {
        history = await api(`/api/history?node_id=${encodeURIComponent(nodeId)}`);
      } catch (error) {
        if (requestGeneration === snapshotRequestGeneration) throw error;
        return;
      }
      const currentNodeId = selectedRecord
        ? selectedRecord.node_id
        : (workspaceState && workspaceState.scorecard ? workspaceState.scorecard.node_id : "");
      if (
        requestGeneration !== snapshotRequestGeneration
        || currentNodeId !== nodeId
        || (selectedRecord ? selectedRecord.id : "") !== recordId
      ) return;
      const nextSnapshots = Array.isArray(history.snapshots) ? history.snapshots : [];
      const added = nextSnapshots.find((snapshot) => !previousIds.has(snapshot.snapshot_id));
      if (added) {
        snapshots = nextSnapshots;
        renderSnapshots();
        await Promise.all([loadLongitudinal(), loadMatrix()]);
        return;
      }
    }
  }

  async function loadMatrix() {
    const requestGeneration = ++matrixRequestGeneration;
    const attributeId = projectAttributeId();
    const suffix = attributeId ? `?attribute_id=${encodeURIComponent(attributeId)}` : "";
    let payload;
    try {
      payload = await api(`/api/follow-through/project-matrix${suffix}`);
    } catch (error) {
      if (requestGeneration === matrixRequestGeneration) throw error;
      return;
    }
    if (
      requestGeneration !== matrixRequestGeneration
      || projectAttributeId() !== attributeId
    ) return;
    renderMatrix(payload);
  }

  async function loadWorkspaceContext(nodeId = "") {
    const requestGeneration = ++workspaceContextRequestGeneration;
    const suffix = nodeId ? `?node_id=${encodeURIComponent(nodeId)}` : "";
    let nextWorkspaceState;
    let history;
    try {
      nextWorkspaceState = await api(`/api/state${suffix}`);
      if (requestGeneration !== workspaceContextRequestGeneration) return false;
      const historyNode = nodeId || nextWorkspaceState.scorecard.node_id;
      history = await api(`/api/history?node_id=${encodeURIComponent(historyNode)}`);
    } catch (error) {
      if (requestGeneration === workspaceContextRequestGeneration) throw error;
      return false;
    }
    if (requestGeneration !== workspaceContextRequestGeneration) return false;
    const previousNodeId = workspaceState && workspaceState.scorecard
      ? workspaceState.scorecard.node_id
      : "";
    if (previousNodeId && previousNodeId !== nextWorkspaceState.scorecard.node_id) {
      snapshotRequestGeneration += 1;
    }
    workspaceState = nextWorkspaceState;
    populateDefinitionChoices();
    snapshots = Array.isArray(history.snapshots) ? history.snapshots : [];
    renderSnapshots();
    return true;
  }

  async function refreshCurrentContext(nodeId = "") {
    const refreshIntent = intentGeneration;
    await Promise.all([
      loadWorkspaceContext(nodeId),
      loadRecords("", { selectAfterLoad: false }),
    ]);
    if (refreshIntent === intentGeneration) await loadMatrix();
  }

  async function finishMutation(result, requestIntent) {
    revisions.observeGlobal(result.follow_through_revision);
    if (mutationIsCurrent(requestIntent)) return true;
    try {
      await loadRecords("", { selectAfterLoad: false });
    } catch (_error) {
      // A stale completion must not replace newer feedback with a background refresh error.
    }
    return false;
  }

  async function loadRecords(preferredRecordId = "", { selectAfterLoad = true } = {}) {
    const requestGeneration = ++recordsRequestGeneration;
    let payload;
    try {
      payload = await api("/api/follow-through");
    } catch (error) {
      if (requestGeneration === recordsRequestGeneration) throw error;
      return false;
    }
    if (requestGeneration !== recordsRequestGeneration) return false;
    revisions.observeGlobal(payload.follow_through_revision);
    records = Array.isArray(payload.records) ? payload.records : [];
    renderCounts();
    renderList();
    if (!selectAfterLoad) return true;
    const targetId = preferredRecordId || (selectedRecord ? selectedRecord.id : "");
    if (targetId && records.some((record) => record.id === targetId)) {
      await selectRecord(targetId);
    } else if (selectedRecord) {
      clearDraft({ preserveFeedback: true, refreshContext: false });
    }
    return true;
  }

  async function selectRecord(recordId) {
    invalidateSelectionRequests();
    const requestGeneration = selectionRequestGeneration;
    let prepared;
    try {
      prepared = await prepareFollowThroughSelection({
        recordId,
        loadDetail: (targetId) => api(`/api/follow-through/record?record_id=${encodeURIComponent(targetId)}`),
        loadContext: (nodeId) => loadWorkspaceContext(nodeId),
        isCurrent: () => requestGeneration === selectionRequestGeneration,
      });
    } catch (error) {
      if (requestGeneration === selectionRequestGeneration) throw error;
      return;
    }
    if (!prepared || requestGeneration !== selectionRequestGeneration) return;
    selectedRecord = prepared.record;
    selectedEvents = prepared.events;
    revisions.commitSelected(prepared.followThroughRevision);
    fillFormFromRecord(selectedRecord);
    renderSelectedRecord();
    renderList();
    await Promise.all([loadLongitudinal(), loadMatrix()]);
  }

  function createPayload() {
    const payload = {
      expected_revision: revisions.globalRevision,
      record_type: ui.recordType.value,
      node_id: ui.nodeId.value,
      title: ui.title.value.trim(),
      description: ui.description.value.trim(),
      linked_attribute_ids: [...sourceDraft.attributeIds],
      linked_question_ids: [...sourceDraft.questionIds],
      rationale: ui.rationale.value.trim(),
      tags: parseTags(ui.tags.value),
    };
    if (ui.targetDate.value) payload.target_date = ui.targetDate.value;
    if (sourceDraft.insightId) payload.linked_insight_id = sourceDraft.insightId;
    if (sourceDraft.reviewSessionIds.length) {
      Object.assign(payload, followThroughReviewSessionPayload(sourceDraft.reviewSessionIds));
    }
    return payload;
  }

  async function createRecord(event) {
    event.preventDefault();
    if (selectedRecord) throw new Error("Clear the selected record before creating a new one.");
    if (ui.sourceLinks.dataset.revisionState === "pending") {
      throw new Error("Wait for the linked source revision to finish refreshing.");
    }
    if (ui.sourceLinks.dataset.revisionState === "error") {
      throw new Error("Refresh the linked source before creating this record.");
    }
    if (!ui.confirmCreate.checked) throw new Error("Confirm that you deliberately chose and authored this record.");
    const pendingBaselineSnapshotId = sourceDraft.baselineSnapshotId;
    const payload = createPayload();
    const requestIntent = beginMutation();
    let result;
    try {
      result = await api("/api/follow-through/create", {
        method: "POST",
        body: JSON.stringify(payload),
      });
    } catch (error) {
      if (mutationIsCurrent(requestIntent)) throw error;
      return;
    }
    if (!(await finishMutation(result, requestIntent))) return;
    setFeedback(`Created planned ${titleCase(result.record.record_type)}: ${result.record.title}`);
    await loadRecords(result.record.id);
    if (
      pendingBaselineSnapshotId
      && snapshots.some((snapshot) => snapshot.snapshot_id === pendingBaselineSnapshotId)
    ) {
      ui.baselineSnapshot.value = pendingBaselineSnapshotId;
      renderSnapshots();
      setFeedback(
        `Created planned ${titleCase(result.record.record_type)}. The comparison baseline is selected; use Link baseline to append the explicit snapshot-link event.`,
      );
    }
  }

  async function updateRecord() {
    if (!selectedRecord) throw new Error("Select a record to update.");
    const recordId = selectedRecord.id;
    const payload = {
      ...selectedMutationIdentity(revisions, recordId),
      changes: {
        title: ui.title.value.trim(),
        description: ui.description.value.trim(),
        target_date: ui.targetDate.value || null,
        linked_attribute_ids: [...sourceDraft.attributeIds],
        linked_question_ids: [...sourceDraft.questionIds],
        linked_insight_id: sourceDraft.insightId || null,
        ...followThroughReviewSessionPayload(sourceDraft.reviewSessionIds),
        rationale: ui.rationale.value.trim(),
        tags: parseTags(ui.tags.value),
      },
    };
    const requestIntent = beginMutation();
    let result;
    try {
      result = await api("/api/follow-through/update", {
        method: "POST",
        body: JSON.stringify(payload),
      });
    } catch (error) {
      if (mutationIsCurrent(requestIntent)) throw error;
      return;
    }
    if (!(await finishMutation(result, requestIntent))) return;
    setFeedback(`Updated ${result.record.title}.`);
    await loadRecords(recordId);
  }

  async function transition(kind) {
    if (!selectedRecord) throw new Error("Select a record first.");
    const recordId = selectedRecord.id;
    const note = ui.transitionNote.value.trim();
    if (["complete", "abandon"].includes(kind) && !note) {
      throw new Error("Write a resolution note before completing or abandoning a record.");
    }
    const payload = { ...selectedMutationIdentity(revisions, recordId), note };
    const requestIntent = beginMutation();
    let result;
    try {
      result = await api(`/api/follow-through/${kind}`, {
        method: "POST",
        body: JSON.stringify(payload),
      });
    } catch (error) {
      if (mutationIsCurrent(requestIntent)) throw error;
      return;
    }
    if (!(await finishMutation(result, requestIntent))) return;
    ui.transitionNote.value = "";
    setFeedback(`${titleCase(result.event.kind)}: ${result.record.title}`);
    await loadRecords(recordId);
  }

  async function addObservation(event) {
    event.preventDefault();
    if (!selectedRecord) throw new Error("Select a record first.");
    const recordId = selectedRecord.id;
    const note = ui.observation.value.trim();
    if (!note) throw new Error("Write an observation before adding it.");
    const payload = { ...selectedMutationIdentity(revisions, recordId), note };
    const requestIntent = beginMutation();
    let result;
    try {
      result = await api("/api/follow-through/observe", {
        method: "POST",
        body: JSON.stringify(payload),
      });
    } catch (error) {
      if (mutationIsCurrent(requestIntent)) throw error;
      return;
    }
    if (!(await finishMutation(result, requestIntent))) return;
    ui.observation.value = "";
    setFeedback("Observation added to the append-only timeline.");
    await loadRecords(recordId);
  }

  async function linkSnapshot(slot) {
    if (!selectedRecord) throw new Error("Select a record first.");
    const recordId = selectedRecord.id;
    const select = slot === "baseline" ? ui.baselineSnapshot : ui.followUpSnapshot;
    if (!select.value) throw new Error(`Choose a ${slot === "baseline" ? "baseline" : "follow-up"} snapshot.`);
    const snapshotId = select.value;
    const payload = {
      ...selectedMutationIdentity(revisions, recordId),
      snapshot_id: snapshotId,
      slot,
      note: ui.transitionNote.value.trim(),
    };
    const requestIntent = beginMutation();
    let result;
    try {
      result = await api("/api/follow-through/link-snapshot", {
        method: "POST",
        body: JSON.stringify(payload),
      });
    } catch (error) {
      if (mutationIsCurrent(requestIntent)) throw error;
      return;
    }
    if (!(await finishMutation(result, requestIntent))) return;
    setFeedback(`Linked ${slot === "baseline" ? "baseline" : "follow-up"} snapshot ${snapshotId}.`);
    await loadRecords(recordId);
  }

  function normalizeSourceDetail(detail) {
    const attributeIds = Array.isArray(detail.attributeIds)
      ? detail.attributeIds
      : (detail.attributeId ? [detail.attributeId] : []);
    const questionIds = Array.isArray(detail.questionIds)
      ? detail.questionIds
      : (detail.questionId ? [detail.questionId] : []);
    const reviewSessionIds = Array.isArray(detail.reviewSessionIds)
      ? detail.reviewSessionIds
      : (detail.reviewSessionId ? [detail.reviewSessionId] : []);
    return {
      nodeId: String(detail.nodeId || (workspaceState && workspaceState.scorecard ? workspaceState.scorecard.node_id : "")),
      attributeIds: [...new Set(attributeIds.map(String).filter(Boolean))],
      questionIds: [...new Set(questionIds.map(String).filter(Boolean))],
      insightId: String(detail.insightId || ""),
      reviewSessionIds: [...new Set(reviewSessionIds.map(String).filter(Boolean))],
      baselineSnapshotId: String(detail.baselineSnapshotId || ""),
      sourceKind: String(detail.sourceKind || "scorecard"),
    };
  }

  async function prefillFromSource(detail) {
    invalidateSelectionRequests();
    const prefillIntent = intentGeneration;
    selectedRecord = null;
    selectedEvents = [];
    revisions.clearSelected();
    sourceDraft = normalizeSourceDetail(detail || {});
    ui.recordType.disabled = false;
    ui.nodeId.disabled = false;
    ui.recordType.value = "action";
    if ([...ui.nodeId.options].some((option) => option.value === sourceDraft.nodeId)) ui.nodeId.value = sourceDraft.nodeId;
    clearHumanFields();
    ui.create.disabled = true;
    ui.sourceLinks.dataset.revisionState = "pending";
    renderSourceDraft();
    renderSelectedRecord();
    renderList();
    renderLongitudinalEmpty();
    setFeedback(`Linked ${titleCase(sourceDraft.sourceKind)} source. Refreshing its current revision before creation.`);
    ui.title.focus();
    ui.dashboard.scrollIntoView({ behavior: "smooth", block: "start" });
    let recordsLoaded;
    try {
      recordsLoaded = await loadRecords("", { selectAfterLoad: false });
      if (!recordsLoaded && prefillIntent === intentGeneration) {
        recordsLoaded = await loadRecords("", { selectAfterLoad: false });
      }
    } catch (error) {
      if (prefillIntent === intentGeneration) {
        ui.sourceLinks.dataset.revisionState = "error";
        ui.create.disabled = true;
      }
      throw error;
    }
    if (!recordsLoaded || prefillIntent !== intentGeneration) return;
    ui.sourceLinks.dataset.revisionState = "ready";
    ui.create.disabled = false;
    setFeedback(`Linked ${titleCase(sourceDraft.sourceKind)} source. Author the title, description, and rationale yourself.`);
  }

  function exportSelected(format) {
    if (!selectedRecord) return;
    window.location.assign(`/api/follow-through/export?record_id=${encodeURIComponent(selectedRecord.id)}&format=${encodeURIComponent(format)}`);
  }

  for (const control of [ui.search, ui.statusFilter, ui.typeFilter, ui.nodeFilter, ui.measureFilter]) {
    const filter = () => {
      renderList();
      if (control === ui.measureFilter) loadMatrix().catch(reportError);
    };
    control.addEventListener("input", filter);
    control.addEventListener("change", filter);
  }
  ui.createForm.addEventListener("submit", (event) => createRecord(event).catch(reportError));
  ui.update.addEventListener("click", () => updateRecord().catch(reportError));
  ui.clearDraft.addEventListener("click", () => clearDraft());
  ui.activate.addEventListener("click", () => transition("activate").catch(reportError));
  ui.complete.addEventListener("click", () => transition("complete").catch(reportError));
  ui.abandon.addEventListener("click", () => transition("abandon").catch(reportError));
  ui.observationForm.addEventListener("submit", (event) => addObservation(event).catch(reportError));
  ui.baselineSnapshot.addEventListener("change", renderSnapshots);
  ui.followUpSnapshot.addEventListener("change", renderSnapshots);
  ui.linkBaseline.addEventListener("click", () => linkSnapshot("baseline").catch(reportError));
  ui.linkFollowUp.addEventListener("click", () => linkSnapshot("follow_up").catch(reportError));
  ui.longitudinalAttribute.addEventListener("change", () => Promise.all([loadLongitudinal(), loadMatrix()]).catch(reportError));
  ui.refreshMatrix.addEventListener("click", () => loadMatrix().catch(reportError));
  ui.exportJson.addEventListener("click", () => exportSelected("json"));
  ui.exportHtml.addEventListener("click", () => exportSelected("html"));
  if (ui.saveSnapshot) {
    ui.saveSnapshot.addEventListener("click", () => {
      const previousIds = new Set(snapshots.map((snapshot) => snapshot.snapshot_id));
      waitForNewSnapshot(previousIds).catch(reportError);
    });
  }

  document.addEventListener("follow-through:prefill", (event) => {
    prefillFromSource(event.detail || {}).catch(reportError);
  });
  document.addEventListener("workspace-state-rendered", (event) => {
    const nodeId = selectedRecord ? selectedRecord.node_id : String((event.detail && event.detail.nodeId) || "");
    loadWorkspaceContext(nodeId).then(() => loadMatrix()).catch(reportError);
  });
  const refresh = document.querySelector("#refresh");
  if (refresh) refresh.addEventListener("click", () => loadRecords().catch(reportError));

  async function start() {
    const startupIntent = intentGeneration;
    const recordsLoaded = await loadRecords("", { selectAfterLoad: false });
    if (!recordsLoaded || startupIntent !== intentGeneration) return;
    let contextLoaded = await loadWorkspaceContext();
    if (!contextLoaded && startupIntent === intentGeneration) {
      contextLoaded = await loadWorkspaceContext();
    }
    if (!contextLoaded || startupIntent !== intentGeneration) return;
    renderSelectedRecord();
    renderSourceDraft();
    renderLongitudinalEmpty();
    await loadMatrix();
    if (startupIntent === intentGeneration && records.length) await selectRecord(records[0].id);
  }

  start().catch(reportError);
})();
}
