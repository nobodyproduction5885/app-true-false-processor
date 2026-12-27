"use strict";

const ui = {
  workspaceTitle: document.querySelector("#workspace-title"),
  hierarchy: document.querySelector("#hierarchy"),
  scopePath: document.querySelector("#scope-path"),
  scopeTitle: document.querySelector("#scope-title"),
  progress: document.querySelector("#progress"),
  progressFill: document.querySelector("#progress-fill"),
  questionPosition: document.querySelector("#question-position"),
  questionText: document.querySelector("#question-text"),
  questionDescription: document.querySelector("#question-description"),
  questionSemantics: document.querySelector("#question-semantics"),
  questionPreviousAnswer: document.querySelector("#question-previous-answer"),
  questionReviewStatus: document.querySelector("#question-review-status"),
  questionLastReviewed: document.querySelector("#question-last-reviewed"),
  questionDue: document.querySelector("#question-due"),
  responseHistory: document.querySelector("#response-history"),
  answerTrue: document.querySelector("#answer-true"),
  answerFalse: document.querySelector("#answer-false"),
  answerClear: document.querySelector("#answer-clear"),
  previousQuestion: document.querySelector("#previous-question"),
  nextQuestion: document.querySelector("#next-question"),
  scoreTitle: document.querySelector("#score-title"),
  scoreCompleteness: document.querySelector("#score-completeness"),
  scoreReviewSummary: document.querySelector("#score-review-summary"),
  insights: document.querySelector("#insights"),
  conceptGroups: document.querySelector("#concept-groups"),
  radar: document.querySelector("#radar"),
  bars: document.querySelector("#attribute-bars"),
  evidence: document.querySelector("#evidence"),
  recentReviewEvidence: document.querySelector("#recent-review-evidence"),
  reviewFreshness: document.querySelector("#review-freshness"),
  reviewDueCount: document.querySelector("#review-due-count"),
  reviewUnansweredCount: document.querySelector("#review-unanswered-count"),
  reviewCurrentCount: document.querySelector("#review-current-count"),
  reviewUntrackedCount: document.querySelector("#review-untracked-count"),
  reviewUnscheduledCount: document.querySelector("#review-unscheduled-count"),
  reviewNextDue: document.querySelector("#review-next-due"),
  reviewMostOverdue: document.querySelector("#review-most-overdue"),
  activeReview: document.querySelector("#active-review"),
  activeReviewTitle: document.querySelector("#active-review-title"),
  activeReviewMode: document.querySelector("#active-review-mode"),
  activeReviewProgress: document.querySelector("#active-review-progress"),
  sessionReviewedCount: document.querySelector("#session-reviewed-count"),
  sessionRemainingCount: document.querySelector("#session-remaining-count"),
  sessionChangedCount: document.querySelector("#session-changed-count"),
  sessionReaffirmedCount: document.querySelector("#session-reaffirmed-count"),
  sessionClearedCount: document.querySelector("#session-cleared-count"),
  reviewFeedback: document.querySelector("#review-feedback"),
  reviewCompletionSummary: document.querySelector("#review-completion-summary"),
  recentReviewSessions: document.querySelector("#recent-review-sessions"),
  startReviewDue: document.querySelector("#start-review-due"),
  startReviewUnanswered: document.querySelector("#start-review-unanswered"),
  startReviewCombined: document.querySelector("#start-review-combined"),
  startReviewFull: document.querySelector("#start-review-full"),
  completeReview: document.querySelector("#complete-review"),
  abandonReview: document.querySelector("#abandon-review"),
  categoryParent: document.querySelector("#category-parent"),
  questionNode: document.querySelector("#question-node"),
  questionAttribute: document.querySelector("#question-attribute"),
  snapshotSelect: document.querySelector("#snapshot-select"),
  snapshotComparison: document.querySelector("#snapshot-comparison"),
  toast: document.querySelector("#toast"),
};

let state = null;
let selectedNodeId = "human";
let questionIndex = 0;
let questionHistory = { question_id: null, events: [] };
let lastAnswerEvent = null;
let lastClosedSession = null;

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
    const message = typeof payload === "object" ? payload.error : payload;
    throw new Error(message || `Request failed (${response.status})`);
  }
  return payload;
}

function showToast(message) {
  ui.toast.textContent = message;
  ui.toast.classList.add("show");
  window.setTimeout(() => ui.toast.classList.remove("show"), 2600);
}

function element(tag, className = "", text = "") {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

function sha256Hex(value) {
  const constants = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
  ];
  const hash = new Uint32Array([
    0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
    0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
  ]);
  const bytes = new TextEncoder().encode(value);
  const paddedLength = Math.ceil((bytes.length + 9) / 64) * 64;
  const padded = new Uint8Array(paddedLength);
  padded.set(bytes);
  padded[bytes.length] = 0x80;
  const view = new DataView(padded.buffer);
  const bitLength = bytes.length * 8;
  view.setUint32(paddedLength - 8, Math.floor(bitLength / 0x100000000));
  view.setUint32(paddedLength - 4, bitLength >>> 0);
  const rotateRight = (word, count) => (word >>> count) | (word << (32 - count));
  const words = new Uint32Array(64);
  for (let offset = 0; offset < paddedLength; offset += 64) {
    for (let index = 0; index < 16; index += 1) {
      words[index] = view.getUint32(offset + index * 4);
    }
    for (let index = 16; index < 64; index += 1) {
      const prior15 = words[index - 15];
      const prior2 = words[index - 2];
      const sigma0 = rotateRight(prior15, 7) ^ rotateRight(prior15, 18) ^ (prior15 >>> 3);
      const sigma1 = rotateRight(prior2, 17) ^ rotateRight(prior2, 19) ^ (prior2 >>> 10);
      words[index] = (words[index - 16] + sigma0 + words[index - 7] + sigma1) >>> 0;
    }
    let [a, b, c, d, e, f, g, h] = hash;
    for (let index = 0; index < 64; index += 1) {
      const sum1 = rotateRight(e, 6) ^ rotateRight(e, 11) ^ rotateRight(e, 25);
      const choice = (e & f) ^ (~e & g);
      const temporary1 = (h + sum1 + choice + constants[index] + words[index]) >>> 0;
      const sum0 = rotateRight(a, 2) ^ rotateRight(a, 13) ^ rotateRight(a, 22);
      const majority = (a & b) ^ (a & c) ^ (b & c);
      const temporary2 = (sum0 + majority) >>> 0;
      h = g;
      g = f;
      f = e;
      e = (d + temporary1) >>> 0;
      d = c;
      c = b;
      b = a;
      a = (temporary1 + temporary2) >>> 0;
    }
    hash[0] = (hash[0] + a) >>> 0;
    hash[1] = (hash[1] + b) >>> 0;
    hash[2] = (hash[2] + c) >>> 0;
    hash[3] = (hash[3] + d) >>> 0;
    hash[4] = (hash[4] + e) >>> 0;
    hash[5] = (hash[5] + f) >>> 0;
    hash[6] = (hash[6] + g) >>> 0;
    hash[7] = (hash[7] + h) >>> 0;
  }
  return [...hash].map((word) => word.toString(16).padStart(8, "0")).join("");
}

function deterministicInsightReference(insight) {
  const kind = String(insight.kind || "").toLowerCase();
  const attributeIds = [...(insight.attribute_ids || [])].map((item) => String(item).toLowerCase()).sort();
  const questionIds = [...(insight.evidence_ids || [])].map((item) => String(item).toLowerCase()).sort();
  const attribute = attributeIds.length === 1 ? attributeIds[0] : "none";
  const questions = questionIds.length ? questionIds.join(",") : "none";
  const reference = `insight:${kind}:${attribute}:${questions}`;
  if (reference.length <= 256) return reference;
  return `insight:${kind}:${attribute}:sha256_${sha256Hex(reference)}`;
}

function followThroughSourceButton(label, detail) {
  const button = element("button", "secondary follow-through-source-button", label);
  button.type = "button";
  button.dataset.sourceKind = detail.sourceKind;
  if (detail.attributeId) button.dataset.attributeId = detail.attributeId;
  if (detail.questionId) button.dataset.questionId = detail.questionId;
  if (detail.insightId) button.dataset.insightId = detail.insightId;
  button.addEventListener("click", () => {
    document.dispatchEvent(new CustomEvent("follow-through:prefill", { detail }));
  });
  return button;
}

function titleCase(value) {
  return String(value || "").replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function reviewModeTitle(value) {
  return value === "due_or_unanswered" ? "Combined" : titleCase(value);
}

function timestampText(value) {
  if (!value) return "Not recorded";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? String(value) : parsed.toLocaleString();
}

function freshnessText(value) {
  return value === null || value === undefined ? "Not available" : `${Number(value).toFixed(1)}%`;
}

function activeSession() {
  return state ? state.active_review_session : null;
}

function displayedQuestions() {
  const session = activeSession();
  if (!session) return scopedQuestions();
  const questions = new Map(state.workspace.questions.map((question) => [question.id, question]));
  return session.question_ids.map((questionId) => questions.get(questionId)).filter(Boolean);
}

function reviewStateForQuestion(questionId) {
  const reviews = [state.review, state.sessionReview].filter(Boolean);
  for (const review of reviews) {
    const match = (review.questions || []).find((item) => item.question_id === questionId);
    if (match) return match;
  }
  return null;
}

function nodeMap() {
  return new Map(state.workspace.nodes.map((node) => [node.id, node]));
}

function childrenByParent() {
  const children = new Map();
  for (const node of state.workspace.nodes) {
    const key = node.parent_id || "__root__";
    if (!children.has(key)) children.set(key, []);
    children.get(key).push(node);
  }
  for (const list of children.values()) {
    list.sort((a, b) => a.order - b.order || a.title.localeCompare(b.title));
  }
  return children;
}

function nodeOrder() {
  const children = childrenByParent();
  const order = new Map();
  let index = 0;
  function visit(nodeId) {
    order.set(nodeId, index++);
    for (const child of children.get(nodeId) || []) visit(child.id);
  }
  visit(state.workspace.human_id);
  return order;
}

function descendantIds(rootId) {
  const children = childrenByParent();
  const result = new Set();
  const stack = [rootId];
  while (stack.length) {
    const current = stack.pop();
    if (result.has(current)) continue;
    result.add(current);
    for (const child of children.get(current) || []) {
      if (!child.archived) stack.push(child.id);
    }
  }
  return result;
}

function scopedQuestions() {
  const ids = descendantIds(selectedNodeId);
  const order = nodeOrder();
  return state.workspace.questions
    .filter((question) => question.active && ids.has(question.node_id))
    .sort((a, b) => {
      const nodeDifference = (order.get(a.node_id) || 0) - (order.get(b.node_id) || 0);
      return nodeDifference || a.order - b.order || a.id.localeCompare(b.id);
    });
}

function renderHierarchy() {
  const children = childrenByParent();
  const nodes = nodeMap();
  const fragment = document.createDocumentFragment();

  function append(nodeId, depth) {
    const node = nodes.get(nodeId);
    const button = document.createElement("button");
    button.type = "button";
    button.className = `tree-node${node.id === selectedNodeId ? " active" : ""}`;
    button.style.paddingLeft = `${0.65 + depth * 1.05}rem`;
    const title = element("span", "", node.title);
    const meta = element("small", "", node.kind);
    button.append(title, meta);
    button.addEventListener("click", () => selectNode(node.id).catch(reportError));
    fragment.append(button);
    for (const child of children.get(node.id) || []) append(child.id, depth + 1);
  }

  append(state.workspace.human_id, 0);
  ui.hierarchy.replaceChildren(fragment);
}

function populateSelect(select, items, selectedValue) {
  const fragment = document.createDocumentFragment();
  for (const item of items) {
    const option = document.createElement("option");
    option.value = item.id;
    option.textContent = item.title;
    if (item.id === selectedValue) option.selected = true;
    fragment.append(option);
  }
  select.replaceChildren(fragment);
}

function scopeForNode(nodeId) {
  const nodes = nodeMap();
  const original = nodes.get(nodeId);
  if (!original) return null;
  let current = original;
  while (current.parent_id !== null) {
    if (current.kind === "project") return "project";
    if (current.id === "portfolio_review") return "portfolio";
    if (current.id === "personal_profile") return "person";
    current = nodes.get(current.parent_id);
  }
  return null;
}

function renderQuestionMeasures() {
  const scope = scopeForNode(ui.questionNode.value);
  const measures = scope
    ? state.workspace.attributes.filter(
        (attribute) => !attribute.archived && attribute.subject_scope === scope,
      )
    : state.workspace.attributes.filter((attribute) => !attribute.archived);
  populateSelect(ui.questionAttribute, measures, null);
}

function renderForms() {
  const activeNodes = state.workspace.nodes.filter((node) => !node.archived);
  populateSelect(ui.categoryParent, activeNodes, selectedNodeId);
  populateSelect(ui.questionNode, activeNodes, selectedNodeId);
  renderQuestionMeasures();
}

function renderQuestion() {
  const questions = displayedQuestions();
  if (questionIndex >= questions.length) questionIndex = Math.max(0, questions.length - 1);
  const session = activeSession();
  const answered = questions.filter((question) => (
    (state.responses.values[question.id] || "unanswered") !== "unanswered"
  )).length;
  const reviewed = session ? session.reviewed_question_ids.length : answered;
  ui.progress.textContent = session
    ? `${reviewed} of ${questions.length} reviewed`
    : `${answered} of ${questions.length} answered`;
  ui.progressFill.style.width = questions.length ? `${(reviewed / questions.length) * 100}%` : "0%";

  if (!questions.length) {
    ui.questionPosition.textContent = session ? "This review queue is empty" : "No questions in this scope";
    ui.questionText.textContent = session
      ? "Complete or abandon this review session."
      : "Add a scoped question or select another node.";
    delete ui.questionText.dataset.questionId;
    ui.questionDescription.textContent = "";
    ui.questionSemantics.textContent = "";
    ui.questionPreviousAnswer.textContent = "";
    ui.questionReviewStatus.textContent = "";
    ui.questionLastReviewed.textContent = "";
    ui.questionDue.textContent = "";
    for (const button of [ui.answerTrue, ui.answerFalse, ui.answerClear]) button.disabled = true;
    ui.previousQuestion.disabled = true;
    ui.nextQuestion.disabled = true;
    ui.responseHistory.replaceChildren(element("p", "muted", "No answer history."));
    return;
  }

  const question = questions[questionIndex];
  const answer = state.responses.values[question.id] || "unanswered";
  const review = reviewStateForQuestion(question.id);
  const sourceNode = nodeMap().get(question.node_id);
  ui.questionPosition.textContent = `${session ? "Review item" : "Question"} ${questionIndex + 1} of ${questions.length} · ${sourceNode.title}`;
  ui.questionText.dataset.questionId = question.id;
  ui.questionText.textContent = question.text;
  ui.questionDescription.textContent = question.description || "";
  ui.questionSemantics.textContent = `${(question.subject_scope || "legacy").replaceAll("_", " ")} · ${(question.temporal_class || "legacy unspecified").replaceAll("_", " ")}${question.review_cadence_days ? ` · review about every ${question.review_cadence_days} days` : ""}`;
  ui.questionPreviousAnswer.textContent = `Previous current answer: ${titleCase(answer)}`;
  ui.questionReviewStatus.textContent = `Review state: ${titleCase(review?.status || "untracked")}`;
  ui.questionLastReviewed.textContent = `Last reviewed: ${timestampText(review?.last_reviewed_at)}`;
  ui.questionDue.textContent = review?.due_at
    ? `Due: ${timestampText(review.due_at)}`
    : question.review_cadence_days
      ? "Due: waiting for a tracked review"
      : "Due: unscheduled";
  ui.answerTrue.disabled = false;
  ui.answerFalse.disabled = false;
  ui.answerClear.disabled = false;
  ui.answerTrue.classList.toggle("selected", answer === "true");
  ui.answerFalse.classList.toggle("selected", answer === "false");
  ui.answerClear.classList.toggle("selected", answer === "unanswered");
  ui.previousQuestion.disabled = questionIndex === 0;
  ui.nextQuestion.disabled = questionIndex === questions.length - 1;
}

function renderResponseHistory() {
  const question = displayedQuestions()[questionIndex];
  if (!question || questionHistory.question_id !== question.id) {
    ui.responseHistory.replaceChildren(element("p", "muted", "No answer history."));
    return;
  }
  const fragment = document.createDocumentFragment();
  const events = questionHistory.events || [];
  if (!events.length) {
    fragment.append(element("p", "muted", "No answer actions have been recorded for this question."));
  }
  for (const event of events.slice(0, 8)) {
    const row = element("article", "response-event");
    row.dataset.eventKind = event.kind;
    const heading = element("div", "response-event-heading");
    heading.append(
      element("strong", `event-kind ${event.kind}`, titleCase(event.kind)),
      element("time", "muted", timestampText(event.reviewed_at)),
    );
    const transition = `${titleCase(event.previous_value)} → ${titleCase(event.value)}`;
    row.append(heading, element("p", "", transition));
    const context = [titleCase(event.origin), event.session_id ? `Session ${event.session_id}` : "Outside a session"];
    row.append(element("small", "muted", context.join(" · ")));
    fragment.append(row);
  }
  ui.responseHistory.replaceChildren(fragment);
}

async function loadQuestionHistory() {
  const question = displayedQuestions()[questionIndex];
  if (!question) {
    questionHistory = { question_id: null, events: [] };
    renderResponseHistory();
    return;
  }
  const questionId = question.id;
  const history = await api(`/api/response-history?question_id=${encodeURIComponent(questionId)}`);
  if (displayedQuestions()[questionIndex]?.id !== questionId) return;
  questionHistory = history;
  renderResponseHistory();
}

async function refreshQuestionHistory() {
  questionHistory = { question_id: null, events: [] };
  renderResponseHistory();
  await loadQuestionHistory();
}

function svgElement(name, attributes = {}) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", name);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  return node;
}

function renderRadar(series) {
  const scored = series.filter((item) => item.score !== null).slice(0, 10);
  if (scored.length < 3) {
    ui.radar.replaceChildren(element("p", "muted", "Answer more questions to unlock the scoped profile graph."));
    return;
  }
  const svg = svgElement("svg", { viewBox: "0 0 340 340", class: "radar", role: "img" });
  svg.setAttribute("aria-label", "Live scoped measure profile graph");
  const center = 170;
  const radius = 120;
  const count = scored.length;
  for (const percentage of [25, 50, 75, 100]) {
    const points = scored.map((_, index) => {
      const angle = -Math.PI / 2 + index * 2 * Math.PI / count;
      const value = radius * percentage / 100;
      return `${center + value * Math.cos(angle)},${center + value * Math.sin(angle)}`;
    });
    svg.append(svgElement("polygon", { points: points.join(" "), class: "ring" }));
  }
  const profilePoints = [];
  scored.forEach((item, index) => {
    const angle = -Math.PI / 2 + index * 2 * Math.PI / count;
    const outerX = center + radius * Math.cos(angle);
    const outerY = center + radius * Math.sin(angle);
    svg.append(svgElement("line", { x1: center, y1: center, x2: outerX, y2: outerY, class: "axis" }));
    const valueRadius = radius * item.score / 100;
    profilePoints.push(`${center + valueRadius * Math.cos(angle)},${center + valueRadius * Math.sin(angle)}`);
    const text = svgElement("text", {
      x: center + (radius + 20) * Math.cos(angle),
      y: center + (radius + 20) * Math.sin(angle),
      "text-anchor": Math.cos(angle) > 0.25 ? "start" : Math.cos(angle) < -0.25 ? "end" : "middle",
    });
    text.textContent = item.label;
    svg.append(text);
  });
  svg.append(svgElement("polygon", { points: profilePoints.join(" "), class: "profile" }));
  ui.radar.replaceChildren(svg);
}

function pointsText(value) {
  const magnitude = Math.abs(value);
  const unit = magnitude === 1 ? "point" : "points";
  return `${value > 0 ? "+" : ""}${value} ${unit}`;
}

function evidenceCard(item, kind, attributeId = "") {
  const card = element("article", `evidence-item ${kind}`);
  card.append(element("strong", "", item.answer_explanation || item.question_text));
  card.append(element("p", "muted", `${item.node_title} · ${item.role} · ${item.temporal_class.replaceAll("_", " ")}`));
  card.append(element("small", "", `${item.question_text} — ${item.answer} → ${pointsText(item.contribution)}`));
  card.append(element(
    "p",
    "review-line muted",
    `${titleCase(item.review_status)} · Last reviewed ${timestampText(item.last_reviewed_at)} · Due ${timestampText(item.due_at)} · Latest event ${item.latest_event_kind ? titleCase(item.latest_event_kind) : "None"}${item.session_id ? ` · Session ${item.session_id}` : ""}`,
  ));
  const details = element("details");
  details.append(element("summary", "", "Why this contributes"));
  details.append(element("p", "", item.rationale || "No rationale recorded."));
  details.append(element("p", "muted", `Range ${item.minimum} to ${item.maximum}; impact from midpoint ${item.impact > 0 ? "+" : ""}${item.impact}`));
  card.append(details);
  card.append(followThroughSourceButton("Create follow-through from this evidence", {
    sourceKind: "evidence",
    nodeId: state.scorecard.node_id,
    attributeId,
    questionId: item.question_id,
    attributeIds: attributeId ? [attributeId] : [],
    questionIds: [item.question_id],
    reviewSessionId: item.session_id || "",
  }));
  return card;
}

function renderInsights(insights) {
  if (!insights.length) {
    ui.insights.replaceChildren(element("p", "muted", "Answer more questions to generate evidence-linked meaning."));
    return;
  }
  const fragment = document.createDocumentFragment();
  for (const insight of insights) {
    const card = element("article", `insight-card ${insight.kind}`);
    card.append(element("p", "eyebrow", insight.kind.replaceAll("_", " ")));
    card.append(element("strong", "", insight.title));
    card.append(element("p", "", insight.summary));
    card.append(followThroughSourceButton("Create follow-through from this insight", {
      sourceKind: "insight",
      nodeId: state.scorecard.node_id,
      attributeIds: [...(insight.attribute_ids || [])],
      questionIds: [...(insight.evidence_ids || [])],
      insightId: deterministicInsightReference(insight),
    }));
    fragment.append(card);
  }
  ui.insights.replaceChildren(fragment);
}

function renderConceptGroups(groups, attributes) {
  const byId = new Map(attributes.map((item) => [item.attribute_id, item]));
  const fragment = document.createDocumentFragment();
  for (const group of groups) {
    const card = element("article", "concept-card");
    card.append(element("strong", "", group.title));
    for (const measureId of group.measure_ids) {
      const measure = byId.get(measureId);
      if (!measure) continue;
      const row = element("div", "concept-measure");
      row.append(element("span", "", measure.title));
      row.append(element("strong", "", measure.normalized_score === null ? "Not scored" : measure.normalized_score.toFixed(1)));
      row.append(element("small", "muted", measure.subject_scope));
      card.append(row);
    }
    fragment.append(card);
  }
  ui.conceptGroups.replaceChildren(fragment);
}

function sourceTable(sources) {
  const table = element("table", "source-table");
  const head = document.createElement("thead");
  const headRow = document.createElement("tr");
  for (const label of ["Source", "Score", "Complete", "Freshness", "Current", "Due", "Untracked", "Unanswered", "Evidence"]) headRow.append(element("th", "", label));
  head.append(headRow);
  const body = document.createElement("tbody");
  for (const source of sources) {
    const row = document.createElement("tr");
    row.append(element("td", "", source.node_title));
    row.append(element("td", "", source.normalized_score === null ? "Not scored" : source.normalized_score.toFixed(1)));
    row.append(element("td", "", `${source.completeness.toFixed(1)}%`));
    row.append(element("td", "", freshnessText(source.review_summary.freshness)));
    row.append(element("td", "", String(source.review_summary.current_count)));
    row.append(element("td", "", String(source.review_summary.due_count)));
    row.append(element("td", "", String(source.review_summary.untracked_count)));
    row.append(element("td", "", String(source.review_summary.unanswered_count)));
    row.append(element("td", "", String(source.evidence_count)));
    body.append(row);
  }
  table.append(head, body);
  return table;
}

function evidenceSection(title, entries, kind, attributeId) {
  const section = element("section", "evidence-group");
  section.append(element("h4", "", title));
  if (!entries.length) {
    section.append(element("p", "muted", "None yet."));
  } else {
    for (const item of entries) section.append(evidenceCard(item, kind, attributeId));
  }
  return section;
}

function technicalLedger(attribute) {
  const details = element("details", "technical-ledger");
  details.append(element("summary", "", `Technical evidence ledger (${attribute.evidence.length})`));
  const table = element("table");
  const head = document.createElement("thead");
  const headRow = document.createElement("tr");
  for (const label of ["Node", "Question", "Answer", "Role", "Points", "Review", "Last reviewed", "Due", "Latest event", "Session", "Rationale"]) headRow.append(element("th", "", label));
  head.append(headRow);
  const body = document.createElement("tbody");
  for (const item of attribute.evidence) {
    const row = document.createElement("tr");
    row.append(element("td", "", item.node_title));
    row.append(element("td", "", item.question_text));
    row.append(element("td", "", item.answer));
    row.append(element("td", "", item.role));
    row.append(element("td", "", pointsText(item.contribution)));
    row.append(element("td", "", titleCase(item.review_status)));
    row.append(element("td", "", timestampText(item.last_reviewed_at)));
    row.append(element("td", "", timestampText(item.due_at)));
    row.append(element("td", "", item.latest_event_kind ? titleCase(item.latest_event_kind) : "None"));
    row.append(element("td", "", item.session_id || "—"));
    row.append(element("td", "", item.rationale || "Not recorded"));
    body.append(row);
  }
  table.append(head, body);
  details.append(table);
  return details;
}

function renderMeasures(attributes) {
  const fragment = document.createDocumentFragment();
  const ledgerFragment = document.createDocumentFragment();
  for (const attribute of attributes) {
    const card = element("article", "attribute-row measure-card");
    const header = element("header", "measure-header");
    const heading = element("div");
    heading.append(element("p", "eyebrow", `${attribute.subject_scope} · ${attribute.attribute_class.replaceAll("_", " ")}`));
    heading.append(element("strong", "measure-title", attribute.title));
    heading.append(element("p", "", attribute.interpretation));
    header.append(heading, element("span", "measure-score", attribute.normalized_score === null ? "Not scored" : attribute.normalized_score.toFixed(1)));
    card.append(header);
    card.append(followThroughSourceButton("Create follow-through from this measure", {
      sourceKind: "measure",
      nodeId: state.scorecard.node_id,
      attributeId: attribute.attribute_id,
      attributeIds: [attribute.attribute_id],
    }));
    const track = element("div", "bar-track");
    const fill = element("div", "bar-fill");
    fill.style.width = `${attribute.normalized_score || 0}%`;
    track.append(fill);
    card.append(track);
    card.append(element("small", "muted", `${attribute.completeness.toFixed(1)}% complete · ${attribute.answered_count}/${attribute.question_count} answered · ${attribute.primary_evidence_count} primary · ${attribute.secondary_evidence_count} secondary`));
    const review = attribute.review_summary;
    card.append(element(
      "small",
      "measure-review muted",
      `Freshness ${freshnessText(review.freshness)} · ${review.current_count} current · ${review.due_count} due · ${review.untracked_count} untracked · ${review.unanswered_count} unanswered · Earliest due ${timestampText(review.earliest_due_at)}`,
    ));

    const sources = element("details", "source-breakdown");
    sources.open = true;
    sources.append(element("summary", "", "Source breakdown"), sourceTable(attribute.source_breakdown));
    card.append(sources);

    const evidenceGrid = element("div", "evidence-grid");
    evidenceGrid.append(
      evidenceSection("Strongest support", attribute.supporting_evidence, "support", attribute.attribute_id),
      evidenceSection("Largest constraints", attribute.limiting_evidence, "limit", attribute.attribute_id),
      evidenceSection("Unanswered evidence", attribute.unanswered_evidence.slice(0, 5), "unanswered", attribute.attribute_id),
    );
    card.append(evidenceGrid);
    fragment.append(card);
    ledgerFragment.append(technicalLedger(attribute));
  }
  ui.bars.replaceChildren(fragment);
  ui.evidence.replaceChildren(ledgerFragment);
}

function renderRecentReviewEvidence(attributes) {
  const byQuestion = new Map();
  for (const attribute of attributes) {
    for (const item of attribute.evidence) {
      if (!["changed", "reaffirmed"].includes(item.latest_event_kind)) continue;
      const existing = byQuestion.get(item.question_id);
      if (!existing || String(item.last_reviewed_at || "") > String(existing.item.last_reviewed_at || "")) {
        byQuestion.set(item.question_id, { item, attributeId: attribute.attribute_id });
      }
    }
  }
  const recent = [...byQuestion.values()]
    .sort((a, b) => String(b.item.last_reviewed_at || "").localeCompare(String(a.item.last_reviewed_at || "")))
    .slice(0, 8);
  if (!recent.length) {
    ui.recentReviewEvidence.replaceChildren(element("p", "muted", "No tracked changes or reaffirmations yet."));
    return;
  }
  const fragment = document.createDocumentFragment();
  for (const entry of recent) fragment.append(evidenceCard(entry.item, "recent", entry.attributeId));
  ui.recentReviewEvidence.replaceChildren(fragment);
}

function renderHistory() {
  const snapshots = state.history.snapshots || [];
  const currentValue = ui.snapshotSelect.value;
  const fragment = document.createDocumentFragment();
  const empty = document.createElement("option");
  empty.value = "";
  empty.textContent = snapshots.length ? "Choose a snapshot" : "No snapshots yet";
  fragment.append(empty);
  for (const snapshot of snapshots) {
    const option = document.createElement("option");
    option.value = snapshot.snapshot_id;
    option.textContent = `${snapshot.label} · ${new Date(snapshot.created_at).toLocaleString()}`;
    fragment.append(option);
  }
  ui.snapshotSelect.replaceChildren(fragment);
  if (snapshots.some((item) => item.snapshot_id === currentValue)) ui.snapshotSelect.value = currentValue;
}

function renderRecentSessions() {
  const sessions = state.reviewSessions?.sessions || [];
  const fragment = document.createDocumentFragment();
  if (!sessions.length) {
    fragment.append(element("p", "muted", "No review sessions yet."));
  }
  for (const session of sessions.slice(0, 6)) {
    const card = element("article", "session-card");
    card.dataset.sessionStatus = session.status;
    const path = session.node_path.join(" / ");
    card.append(element("strong", "", `${reviewModeTitle(session.mode)} review · ${titleCase(session.status)}`));
    card.append(element("p", "", path));
    card.append(element(
      "small",
      "muted",
      `${session.reviewed_question_ids.length}/${session.question_ids.length} reviewed · ${session.changed_count} changed · ${session.reaffirmed_count} reaffirmed · ${session.cleared_count} cleared · Started ${timestampText(session.started_at)}${session.completed_at ? ` · Closed ${timestampText(session.completed_at)}` : ""}`,
    ));
    fragment.append(card);
  }
  ui.recentReviewSessions.replaceChildren(fragment);
}

function renderReviewDashboard() {
  const summary = state.review.summary;
  ui.reviewDueCount.textContent = String(summary.due_count);
  ui.reviewUnansweredCount.textContent = String(summary.unanswered_count);
  ui.reviewCurrentCount.textContent = String(summary.current_count);
  ui.reviewUntrackedCount.textContent = String(summary.untracked_count);
  ui.reviewUnscheduledCount.textContent = String(summary.unscheduled_count);
  ui.reviewFreshness.textContent = `Freshness ${freshnessText(summary.freshness)}`;
  ui.reviewNextDue.textContent = summary.earliest_due_at
    ? `Next due: ${timestampText(summary.earliest_due_at)}`
    : "Next due: not scheduled";
  ui.reviewMostOverdue.textContent = summary.most_overdue_days === null
    ? "Most overdue: none"
    : `Most overdue: ${summary.most_overdue_days} day${summary.most_overdue_days === 1 ? "" : "s"}`;

  const session = activeSession();
  const startButtons = [
    ui.startReviewDue,
    ui.startReviewUnanswered,
    ui.startReviewCombined,
    ui.startReviewFull,
  ];
  for (const button of startButtons) button.disabled = Boolean(session);
  if (!session) {
    ui.startReviewDue.disabled = summary.due_count + summary.untracked_count === 0;
    ui.startReviewUnanswered.disabled = summary.unanswered_count === 0;
    ui.startReviewCombined.disabled = summary.due_count + summary.untracked_count + summary.unanswered_count === 0;
    ui.startReviewFull.disabled = (
      summary.current_count + summary.due_count + summary.unanswered_count
      + summary.untracked_count + summary.unscheduled_count
    ) === 0;
  }

  ui.activeReview.hidden = !session;
  if (session) {
    const total = session.question_ids.length;
    const reviewed = session.reviewed_question_ids.length;
    const remaining = Math.max(0, total - reviewed);
    ui.activeReviewTitle.textContent = `${reviewModeTitle(session.mode)} review · ${session.node_path.join(" / ")}`;
    ui.activeReviewMode.textContent = `Active session · ${reviewModeTitle(session.mode)}`;
    ui.activeReviewProgress.textContent = total ? `Queue ${questionIndex + 1} of ${total}` : "Queue empty";
    ui.sessionReviewedCount.textContent = String(reviewed);
    ui.sessionRemainingCount.textContent = String(remaining);
    ui.sessionChangedCount.textContent = String(session.changed_count);
    ui.sessionReaffirmedCount.textContent = String(session.reaffirmed_count);
    ui.sessionClearedCount.textContent = String(session.cleared_count);
    ui.reviewFeedback.textContent = lastAnswerEvent && lastAnswerEvent.session_id === session.id
      ? titleCase(lastAnswerEvent.kind)
      : "";
  } else {
    ui.reviewFeedback.textContent = "";
  }

  if (lastClosedSession) {
    const verb = lastClosedSession.status === "completed" ? "Completed" : "Abandoned";
    ui.reviewCompletionSummary.textContent = `${verb} ${reviewModeTitle(lastClosedSession.mode)} review: ${lastClosedSession.reviewed_question_ids.length} of ${lastClosedSession.question_ids.length} reviewed · ${lastClosedSession.changed_count} changed · ${lastClosedSession.reaffirmed_count} reaffirmed · ${lastClosedSession.cleared_count} cleared.`;
  }
  renderRecentSessions();
}

function renderScorecard() {
  const scorecard = state.scorecard;
  const review = scorecard.summary.review;
  ui.scoreTitle.textContent = scorecard.node_path.join(" / ");
  ui.scoreCompleteness.textContent = `${scorecard.summary.completeness.toFixed(1)}% complete`;
  ui.scoreReviewSummary.textContent = `Freshness ${freshnessText(review.freshness)} · ${review.current_count} current · ${review.due_count} due · ${review.untracked_count} untracked · ${review.unanswered_count} unanswered · Earliest due ${timestampText(review.earliest_due_at)}`;
  renderInsights(scorecard.insights || []);
  renderConceptGroups(scorecard.concept_groups || [], scorecard.attributes || []);
  renderRadar(scorecard.graph_series || []);
  renderMeasures(scorecard.attributes || []);
  renderRecentReviewEvidence(scorecard.attributes || []);
  renderHistory();
}

function renderScope() {
  const node = nodeMap().get(selectedNodeId);
  ui.workspaceTitle.textContent = state.workspace.title;
  ui.scopePath.textContent = state.scorecard.node_path.join(" / ");
  ui.scopeTitle.textContent = node.title;
  renderHierarchy();
  renderForms();
  renderQuestion();
  renderReviewDashboard();
  renderResponseHistory();
  renderScorecard();
  document.dispatchEvent(new CustomEvent("workspace-state-rendered", {
    detail: { nodeId: selectedNodeId },
  }));
}

async function loadState(nodeId = selectedNodeId, includeQuestionHistory = true) {
  const encoded = encodeURIComponent(nodeId);
  const [workspaceState, history, reviewSessions] = await Promise.all([
    api(`/api/state?node_id=${encoded}`),
    api(`/api/history?node_id=${encoded}`),
    api("/api/review-sessions"),
  ]);
  let sessionReview = workspaceState.review;
  const session = workspaceState.active_review_session;
  if (session && session.node_id !== workspaceState.review.node_id) {
    sessionReview = await api(`/api/review-status?node_id=${encodeURIComponent(session.node_id)}`);
  }
  state = { ...workspaceState, history, reviewSessions, sessionReview };
  selectedNodeId = state.scorecard.node_id;
  renderScope();
  if (includeQuestionHistory) await refreshQuestionHistory();
}

async function selectNode(nodeId) {
  selectedNodeId = nodeId;
  questionIndex = 0;
  ui.snapshotComparison.replaceChildren();
  await loadState(nodeId);
}

async function answer(value) {
  const questions = displayedQuestions();
  if (!questions.length) return;
  const question = questions[questionIndex];
  const session = activeSession();
  const previousIndex = questionIndex;
  const result = await api("/api/responses", {
    method: "POST",
    body: JSON.stringify({
      question_id: question.id,
      value,
      expected_revision: state.responses.revision,
      ...(session ? { session_id: session.id } : {}),
    }),
  });
  lastAnswerEvent = result.event;
  showToast(titleCase(result.event.kind));
  await loadState(selectedNodeId, false);
  const nextQuestions = displayedQuestions();
  questionIndex = Math.min(previousIndex + 1, Math.max(0, nextQuestions.length - 1));
  renderQuestion();
  renderReviewDashboard();
  await refreshQuestionHistory();
}

function navigateQuestion(offset) {
  const questions = displayedQuestions();
  questionIndex = Math.max(0, Math.min(questions.length - 1, questionIndex + offset));
  renderQuestion();
  renderReviewDashboard();
  refreshQuestionHistory().catch(reportError);
}

async function startReview(mode) {
  await api("/api/reviews/start", {
    method: "POST",
    body: JSON.stringify({
      node_id: selectedNodeId,
      mode,
      expected_revision: state.responses.revision,
    }),
  });
  questionIndex = 0;
  lastAnswerEvent = null;
  lastClosedSession = null;
  await loadState(selectedNodeId);
  showToast("Review started");
}

async function closeReview(action) {
  const session = activeSession();
  if (!session) throw new Error("No active review session");
  const endpoint = action === "complete" ? "/api/reviews/complete" : "/api/reviews/abandon";
  lastClosedSession = await api(endpoint, {
    method: "POST",
    body: JSON.stringify({
      session_id: session.id,
      expected_revision: state.responses.revision,
    }),
  });
  questionIndex = 0;
  lastAnswerEvent = null;
  await loadState(selectedNodeId);
  showToast(action === "complete" ? "Review completed" : "Review abandoned");
}

async function saveSnapshot(label = "") {
  await api("/api/snapshots", {
    method: "POST",
    body: JSON.stringify({ node_id: selectedNodeId, label }),
  });
  showToast("Snapshot saved");
  await loadState(selectedNodeId);
}

async function compareSnapshot() {
  const snapshotId = ui.snapshotSelect.value;
  if (!snapshotId) throw new Error("Choose a snapshot to compare");
  const comparison = await api(`/api/compare-snapshot?snapshot_id=${encodeURIComponent(snapshotId)}`);
  const fragment = document.createDocumentFragment();
  fragment.append(element("h4", "", `Change since ${comparison.snapshot_label}`));
  const changed = comparison.measure_deltas.filter((item) => item.score_delta !== 0 || item.completeness_delta !== 0 || item.evidence_count_delta !== 0);
  if (!changed.length) fragment.append(element("p", "muted", "No scoped measure changes since this snapshot."));
  for (const item of changed) {
    const row = element("article", "delta-row");
    row.append(element("strong", "", item.title));
    row.append(element("span", "", item.score_delta === null ? "Score not comparable" : `Score ${item.score_delta > 0 ? "+" : ""}${item.score_delta.toFixed(1)}`));
    row.append(element("small", "muted", `Completeness ${item.completeness_delta > 0 ? "+" : ""}${item.completeness_delta.toFixed(1)} · Evidence ${item.evidence_count_delta > 0 ? "+" : ""}${item.evidence_count_delta}`));
    row.append(followThroughSourceButton("Create follow-through from this comparison", {
      sourceKind: "snapshot comparison",
      nodeId: state.scorecard.node_id,
      attributeId: item.attribute_id,
      attributeIds: [item.attribute_id],
      baselineSnapshotId: snapshotId,
    }));
    fragment.append(row);
  }
  ui.snapshotComparison.replaceChildren(fragment);
}

ui.answerTrue.addEventListener("click", () => answer("true").catch(reportError));
ui.answerFalse.addEventListener("click", () => answer("false").catch(reportError));
ui.answerClear.addEventListener("click", () => answer("unanswered").catch(reportError));
ui.previousQuestion.addEventListener("click", () => navigateQuestion(-1));
ui.nextQuestion.addEventListener("click", () => navigateQuestion(1));
ui.startReviewDue.addEventListener("click", () => startReview("due").catch(reportError));
ui.startReviewUnanswered.addEventListener("click", () => startReview("unanswered").catch(reportError));
ui.startReviewCombined.addEventListener("click", () => startReview("due_or_unanswered").catch(reportError));
ui.startReviewFull.addEventListener("click", () => startReview("all").catch(reportError));
ui.completeReview.addEventListener("click", () => closeReview("complete").catch(reportError));
ui.abandonReview.addEventListener("click", () => closeReview("abandon").catch(reportError));
document.querySelector("#refresh").addEventListener("click", () => loadState().catch(reportError));

document.querySelector("#export-json").addEventListener("click", () => {
  window.location.assign(`/api/export?node_id=${encodeURIComponent(selectedNodeId)}&format=json`);
});
document.querySelector("#export-html").addEventListener("click", () => {
  window.location.assign(`/api/export?node_id=${encodeURIComponent(selectedNodeId)}&format=html`);
});
document.querySelector("#save-snapshot").addEventListener("click", () => saveSnapshot().catch(reportError));
document.querySelector("#compare-snapshot").addEventListener("click", () => compareSnapshot().catch(reportError));

document.querySelector("#snapshot-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const label = document.querySelector("#snapshot-label").value.trim();
  saveSnapshot(label).then(() => event.target.reset()).catch(reportError);
});

document.querySelector("#project-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const title = document.querySelector("#project-title").value.trim();
    await api("/api/projects/template", {
      method: "POST",
      body: JSON.stringify({ title, expected_revision: state.workspace.revision }),
    });
    event.target.reset();
    showToast("Project template created");
    await loadState("projects");
  } catch (error) { reportError(error); }
});

document.querySelector("#category-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await api("/api/nodes", {
      method: "POST",
      body: JSON.stringify({
        parent_id: ui.categoryParent.value,
        kind: "category",
        title: document.querySelector("#category-title").value.trim(),
        expected_revision: state.workspace.revision,
      }),
    });
    event.target.reset();
    showToast("Category created");
    await loadState(selectedNodeId);
  } catch (error) { reportError(error); }
});

document.querySelector("#attribute-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const title = document.querySelector("#attribute-title").value.trim();
    await api("/api/attributes", {
      method: "POST",
      body: JSON.stringify({
        title,
        concept_id: document.querySelector("#attribute-concept").value.trim() || title,
        group: document.querySelector("#attribute-group").value.trim(),
        subject_scope: document.querySelector("#attribute-scope").value,
        attribute_class: document.querySelector("#attribute-class").value,
        low_label: document.querySelector("#attribute-low-label").value.trim(),
        high_label: document.querySelector("#attribute-high-label").value.trim(),
        expected_revision: state.workspace.revision,
      }),
    });
    event.target.reset();
    document.querySelector("#attribute-group").value = "Custom measures";
    document.querySelector("#attribute-low-label").value = "lower current signal";
    document.querySelector("#attribute-high-label").value = "higher current signal";
    showToast("Scoped measure created");
    await loadState(selectedNodeId);
  } catch (error) { reportError(error); }
});

document.querySelector("#question-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const cadenceValue = document.querySelector("#question-cadence").value;
    const selectedMeasure = state.workspace.attributes.find(
      (attribute) => attribute.id === ui.questionAttribute.value,
    );
    if (!selectedMeasure) throw new Error("Choose a scoped measure");
    await api("/api/questions", {
      method: "POST",
      body: JSON.stringify({
        node_id: ui.questionNode.value,
        text: document.querySelector("#custom-question-text").value.trim(),
        expected_revision: state.workspace.revision,
        subject_scope: scopeForNode(ui.questionNode.value) || selectedMeasure.subject_scope,
        temporal_class: document.querySelector("#question-temporal-class").value,
        review_cadence_days: cadenceValue ? Number(cadenceValue) : null,
        contributions: [{
          attribute_id: ui.questionAttribute.value,
          role: "primary",
          rationale: document.querySelector("#question-rationale").value.trim() || "Custom contribution defined by the workspace author.",
          true_points: Number(document.querySelector("#true-points").value),
          false_points: Number(document.querySelector("#false-points").value),
          true_explanation: document.querySelector("#true-explanation").value.trim(),
          false_explanation: document.querySelector("#false-explanation").value.trim(),
        }],
      }),
    });
    await loadState(selectedNodeId);
    event.target.reset();
    document.querySelector("#true-points").value = "2";
    document.querySelector("#false-points").value = "-1";
    showToast("Scoped question added");
  } catch (error) { reportError(error); }
});

ui.questionNode.addEventListener("change", renderQuestionMeasures);

function reportError(error) {
  console.error(error);
  showToast(error.message || "Something went wrong");
}

window.addEventListener("keydown", (event) => {
  if (["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement.tagName)) return;
  if (event.key.toLowerCase() === "t") answer("true").catch(reportError);
  if (event.key.toLowerCase() === "f") answer("false").catch(reportError);
  if (event.key.toLowerCase() === "u") answer("unanswered").catch(reportError);
  if (event.key === "ArrowLeft") navigateQuestion(-1);
  if (event.key === "ArrowRight") navigateQuestion(1);
});

loadState().catch(reportError);
