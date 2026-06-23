const appState = {
  file: null,
  lastResponse: null,
};

const $ = (id) => document.getElementById(id);

const els = {
  sessionId: $("sessionId"),
  userId: $("userId"),
  tabs: document.querySelectorAll(".tool-tab"),
  panels: document.querySelectorAll(".panel"),
  dropZone: $("dropZone"),
  fileInput: $("fileInput"),
  fileName: $("fileName"),
  fileMeta: $("fileMeta"),
  fileMessage: $("fileMessage"),
  fileVariable: $("fileVariable"),
  fileEncoding: $("fileEncoding"),
  fileMaxValues: $("fileMaxValues"),
  fileIncludeValues: $("fileIncludeValues"),
  variableList: $("variableList"),
  parseFileBtn: $("parseFileBtn"),
  analyzeFileBtn: $("analyzeFileBtn"),
  contextChatBtn: $("contextChatBtn"),
  fileStatus: $("fileStatus"),
  answerBox: $("answerBox"),
  fileKnowledgeRefs: $("fileKnowledgeRefs"),
  summaryBox: $("summaryBox"),
  observedInput: $("observedInput"),
  forecastInput: $("forecastInput"),
  evalMessage: $("evalMessage"),
  thresholdInput: $("thresholdInput"),
  calcEvalBtn: $("calcEvalBtn"),
  chatEvalBtn: $("chatEvalBtn"),
  evalStatus: $("evalStatus"),
  evalAnswer: $("evalAnswer"),
  evalKnowledgeRefs: $("evalKnowledgeRefs"),
  knowledgeFileInput: $("knowledgeFileInput"),
  knowledgeTitle: $("knowledgeTitle"),
  knowledgeSource: $("knowledgeSource"),
  knowledgeTags: $("knowledgeTags"),
  knowledgeQuery: $("knowledgeQuery"),
  knowledgeTopK: $("knowledgeTopK"),
  uploadKnowledgeBtn: $("uploadKnowledgeBtn"),
  searchKnowledgeBtn: $("searchKnowledgeBtn"),
  refreshKnowledgeBtn: $("refreshKnowledgeBtn"),
  reindexKnowledgeBtn: $("reindexKnowledgeBtn"),
  knowledgeStatus: $("knowledgeStatus"),
  knowledgeDocuments: $("knowledgeDocuments"),
  knowledgeResults: $("knowledgeResults"),
  caseQuery: $("caseQuery"),
  caseType: $("caseType"),
  caseTopK: $("caseTopK"),
  searchCasesBtn: $("searchCasesBtn"),
  caseStatus: $("caseStatus"),
  caseResults: $("caseResults"),
  refreshMemoryBtn: $("refreshMemoryBtn"),
  clearContextBtn: $("clearContextBtn"),
  memoryStatus: $("memoryStatus"),
  memoryList: $("memoryList"),
  contextStatus: $("contextStatus"),
  contextMessages: $("contextMessages"),
  rawOutput: $("rawOutput"),
  clearRawBtn: $("clearRawBtn"),
};

function newSessionId() {
  const date = new Date().toISOString().slice(0, 10).replaceAll("-", "");
  const suffix = Math.random().toString(36).slice(2, 7);
  return `session-${date}-${suffix}`;
}

function clean(value) {
  const text = String(value ?? "").trim();
  if (!text || ["string", "null", "undefined"].includes(text.toLowerCase())) {
    return "";
  }
  return text;
}

function loadSession() {
  const saved = JSON.parse(localStorage.getItem("meteoWorkbenchSession") || "{}");
  els.sessionId.value = saved.session_id || newSessionId();
  els.userId.value = saved.user_id || "local-user";
  saveSession();
}

function saveSession() {
  localStorage.setItem(
    "meteoWorkbenchSession",
    JSON.stringify({
      session_id: clean(els.sessionId.value),
      user_id: clean(els.userId.value),
    }),
  );
}

function sessionPayload() {
  return {
    session_id: clean(els.sessionId.value),
    user_id: clean(els.userId.value),
  };
}

function setStatus(node, message, kind = "") {
  node.textContent = message || "";
  node.className = `status ${kind}`.trim();
}

function setAnswer(node, text) {
  node.textContent = text || "暂无中文回答。";
  node.classList.toggle("empty", !text);
}

function setRaw(value) {
  appState.lastResponse = value;
  els.rawOutput.textContent = JSON.stringify(value ?? {}, null, 2);
}

function errorMessage(body, fallback) {
  if (body?.error?.message) return body.error.message;
  if (typeof body?.detail === "string") return body.detail;
  if (Array.isArray(body?.detail)) return body.detail.map((item) => item.msg || String(item)).join("; ");
  return fallback || "请求失败";
}

async function requestJson(url, options = {}) {
  const response = await fetch(url, options);
  const text = await response.text();
  let body = {};
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = { detail: text };
    }
  }
  if (!response.ok) {
    const err = new Error(errorMessage(body, response.statusText));
    err.status = response.status;
    err.body = body;
    throw err;
  }
  return body;
}

function appendIfValue(form, key, value) {
  const text = clean(value);
  if (text) form.append(key, text);
}

function selectedMetrics() {
  return [...document.querySelectorAll('input[name="metric"]:checked')].map((item) => item.value);
}

function readJsonArray(node, label) {
  try {
    return JSON.parse(node.value);
  } catch {
    throw new Error(`${label} 不是有效 JSON 数组`);
  }
}

function selectedFile() {
  return appState.file || els.fileInput.files[0] || null;
}

function updateFileDisplay(file) {
  appState.file = file;
  if (!file) {
    els.fileName.textContent = "选择或拖入文件";
    els.fileMeta.textContent = "支持 .nc .nc4 .cdf .txt .dat .micaps";
    return;
  }
  els.fileName.textContent = file.name;
  els.fileMeta.textContent = `${formatBytes(file.size)} / ${file.type || "未知类型"}`;
}

function formatBytes(size) {
  if (!Number.isFinite(size)) return "";
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / 1024 / 1024).toFixed(1)} MB`;
}

function summaryFromResponse(body) {
  return (
    body?.artifacts?.summary ||
    body?.summary ||
    body?.artifacts?.llm_context?.netcdf_summary ||
    body?.artifacts?.llm_context?.file_summary ||
    null
  );
}

function knowledgeRefsFromResponse(body) {
  return (
    body?.artifacts?.llm_context?.knowledge_refs ||
    body?.artifacts?.knowledge_refs ||
    body?.knowledge_refs ||
    []
  );
}

function populateVariables(summary) {
  const variables = Object.keys(summary?.variables || {});
  els.variableList.innerHTML = variables.map((name) => `<option value="${escapeHtml(name)}"></option>`).join("");
}

function renderSummary(summary) {
  populateVariables(summary);
  els.summaryBox.innerHTML = "";
  if (!summary) return;

  const items = [];
  if (summary.dims) {
    items.push(["维度", Object.entries(summary.dims).map(([key, value]) => `${key}: ${value}`).join(" / ")]);
  }
  if (summary.selected_variable) {
    items.push(["变量", summary.selected_variable]);
  }
  const stats = summary.selected_summary || summary.summary;
  if (stats) {
    if (stats.min !== undefined) items.push(["最小值", compactNumber(stats.min)]);
    if (stats.max !== undefined) items.push(["最大值", compactNumber(stats.max)]);
    if (stats.mean !== undefined) items.push(["平均值", compactNumber(stats.mean)]);
    if (stats.count !== undefined) items.push(["数量", compactNumber(stats.count)]);
  }
  if (summary.grid) {
    const grid = summary.grid;
    items.push(["网格", `${grid.lon_count || "-"} x ${grid.lat_count || "-"}`]);
  }
  if (summary.datetime) {
    const t = summary.datetime;
    items.push(["时间", `${t.year}-${t.month}-${t.day} ${t.hour}:00`]);
  }
  if (summary.variables) {
    items.push(["变量数", Object.keys(summary.variables).length]);
  }

  els.summaryBox.innerHTML = items
    .map(([label, value]) => `<div class="metric"><strong>${escapeHtml(label)}</strong><span>${escapeHtml(value)}</span></div>`)
    .join("");
}

function renderKnowledgeRefs(body, node) {
  const refs = knowledgeRefsFromResponse(body);
  if (!node) return;
  if (!refs.length) {
    node.innerHTML = "";
    return;
  }
  node.innerHTML = `
    <h3>引用知识</h3>
    ${refs.map((item) => `
      <div class="citation-item">
        <strong>${escapeHtml(item.title || item.source || item.document_id || "知识片段")}</strong>
        <span>${escapeHtml(item.source || "")}${item.score !== undefined ? ` / score ${compactNumber(item.score)}` : ""}</span>
        <p>${escapeHtml(shortText(item.content || "", 220))}</p>
      </div>
    `).join("")}
  `;
}

function compactNumber(value) {
  if (typeof value !== "number") return String(value);
  if (Number.isInteger(value)) return String(value);
  return value.toPrecision(6);
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function fileFormData() {
  const file = selectedFile();
  if (!file) throw new Error("请先选择文件");
  const form = new FormData();
  const session = sessionPayload();
  form.append("file", file);
  form.append("message", clean(els.fileMessage.value) || "请分析这个气象文件并生成业务化简报");
  appendIfValue(form, "session_id", session.session_id);
  appendIfValue(form, "user_id", session.user_id);
  appendIfValue(form, "variable", els.fileVariable.value);
  appendIfValue(form, "encoding", els.fileEncoding.value);
  form.append("include_values", els.fileIncludeValues.checked ? "true" : "false");
  form.append("max_values", clean(els.fileMaxValues.value) || "10000");
  form.append("top_k", "5");
  return form;
}

async function parseFile() {
  setStatus(els.fileStatus, "解析中...");
  setButtons(true);
  try {
    const body = await requestJson("/files/ingest", {
      method: "POST",
      body: fileFormData(),
    });
    setRaw(body);
    renderSummary(summaryFromResponse(body));
    renderKnowledgeRefs({}, els.fileKnowledgeRefs);
    setAnswer(els.answerBox, "");
    setStatus(els.fileStatus, "解析入库完成", "ok");
    await refreshMemory();
  } catch (err) {
    setStatus(els.fileStatus, err.message, "error");
    if (err.body) setRaw(err.body);
  } finally {
    setButtons(false);
  }
}

async function analyzeFile() {
  setStatus(els.fileStatus, "分析中...");
  setButtons(true);
  try {
    const body = await requestJson("/chat/file", {
      method: "POST",
      body: fileFormData(),
    });
    setRaw(body);
    renderSummary(summaryFromResponse(body));
    renderKnowledgeRefs(body, els.fileKnowledgeRefs);
    setAnswer(els.answerBox, body.answer);
    setStatus(els.fileStatus, "分析完成", "ok");
    await refreshMemory();
  } catch (err) {
    if (err.body?.artifacts) {
      setRaw(err.body);
      renderSummary(summaryFromResponse(err.body));
      renderKnowledgeRefs(err.body, els.fileKnowledgeRefs);
      setAnswer(els.answerBox, "");
    } else if (err.body) {
      setRaw(err.body);
    }
    setStatus(els.fileStatus, err.message, "error");
  } finally {
    setButtons(false);
  }
}

async function contextChat() {
  const session = sessionPayload();
  const payload = {
    message: clean(els.fileMessage.value) || "继续分析当前上下文",
    session_id: session.session_id,
    user_id: session.user_id,
    top_k: 5,
  };
  const variable = clean(els.fileVariable.value);
  if (variable) payload.variable = variable;

  setStatus(els.fileStatus, "基于上下文分析中...");
  setButtons(true);
  try {
    const body = await requestJson("/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    setRaw(body);
    renderSummary(summaryFromResponse(body));
    renderKnowledgeRefs(body, els.fileKnowledgeRefs);
    setAnswer(els.answerBox, body.answer);
    setStatus(els.fileStatus, "上下文追问完成", "ok");
    await refreshMemory();
  } catch (err) {
    setStatus(els.fileStatus, err.message, "error");
    if (err.body) setRaw(err.body);
  } finally {
    setButtons(false);
  }
}

function evalPayload() {
  const session = sessionPayload();
  return {
    message: clean(els.evalMessage.value) || "请生成预报质量评估报告",
    session_id: session.session_id,
    user_id: session.user_id,
    observed: readJsonArray(els.observedInput, "observed"),
    forecast: readJsonArray(els.forecastInput, "forecast"),
    metrics: selectedMetrics(),
    threshold: Number(els.thresholdInput.value || 0.1),
  };
}

async function calculateEval() {
  setStatus(els.evalStatus, "计算中...");
  setButtons(true);
  try {
    const body = await requestJson("/evaluate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(evalPayload()),
    });
    setRaw(body);
    renderEvalResult(body);
    renderKnowledgeRefs({}, els.evalKnowledgeRefs);
    setStatus(els.evalStatus, "计算完成", "ok");
  } catch (err) {
    setStatus(els.evalStatus, err.message, "error");
    if (err.body) setRaw(err.body);
  } finally {
    setButtons(false);
  }
}

async function chatEval() {
  setStatus(els.evalStatus, "分析中...");
  setButtons(true);
  try {
    const body = await requestJson("/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(evalPayload()),
    });
    setRaw(body);
    setAnswer(els.evalAnswer, body.answer);
    renderKnowledgeRefs(body, els.evalKnowledgeRefs);
    setStatus(els.evalStatus, "评估完成", "ok");
    await refreshMemory();
  } catch (err) {
    setStatus(els.evalStatus, err.message, "error");
    if (err.body) setRaw(err.body);
  } finally {
    setButtons(false);
  }
}

function renderEvalResult(body) {
  const metrics = body.metrics || body;
  const lines = Object.entries(metrics)
    .filter(([, value]) => typeof value !== "object")
    .map(([key, value]) => `${key.toUpperCase()}: ${compactNumber(value)}`);
  setAnswer(els.evalAnswer, lines.join("\n"));
}

async function uploadKnowledge() {
  const file = els.knowledgeFileInput.files[0];
  if (!file) {
    setStatus(els.knowledgeStatus, "请先选择 txt/md 文档", "error");
    return;
  }
  const form = new FormData();
  form.append("file", file);
  appendIfValue(form, "title", els.knowledgeTitle.value);
  appendIfValue(form, "source", els.knowledgeSource.value);
  appendIfValue(form, "tags", els.knowledgeTags.value);
  setStatus(els.knowledgeStatus, "入库中...");
  setButtons(true);
  try {
    const body = await requestJson("/knowledge/ingest", {
      method: "POST",
      body: form,
    });
    setRaw(body);
    setStatus(els.knowledgeStatus, `已入库 ${body.chunk_count || 0} 个片段`, "ok");
    await refreshKnowledgeDocuments();
  } catch (err) {
    setStatus(els.knowledgeStatus, err.message, "error");
    if (err.body) setRaw(err.body);
  } finally {
    setButtons(false);
  }
}

async function searchKnowledge() {
  const query = clean(els.knowledgeQuery.value);
  if (!query) {
    setStatus(els.knowledgeStatus, "请输入检索问题", "error");
    return;
  }
  setStatus(els.knowledgeStatus, "检索中...");
  setButtons(true);
  try {
    const body = await requestJson("/knowledge/search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query, top_k: Number(els.knowledgeTopK.value || 5) }),
    });
    setRaw(body);
    renderKnowledgeResults(body.results || []);
    setStatus(els.knowledgeStatus, `${(body.results || []).length} 条知识片段`, "ok");
  } catch (err) {
    setStatus(els.knowledgeStatus, err.message, "error");
    if (err.body) setRaw(err.body);
  } finally {
    setButtons(false);
  }
}

async function refreshKnowledgeDocuments() {
  try {
    const body = await requestJson("/knowledge/documents");
    renderKnowledgeDocuments(body.documents || []);
  } catch (err) {
    setStatus(els.knowledgeStatus, err.message, "error");
    if (err.body) setRaw(err.body);
  }
}

async function reindexKnowledge() {
  setStatus(els.knowledgeStatus, "重建中...");
  setButtons(true);
  try {
    const body = await requestJson("/knowledge/reindex", { method: "POST" });
    setRaw(body);
    setStatus(els.knowledgeStatus, `已重建 ${body.reindexed || 0} 个片段`, "ok");
  } catch (err) {
    setStatus(els.knowledgeStatus, err.message, "error");
    if (err.body) setRaw(err.body);
  } finally {
    setButtons(false);
  }
}

async function deleteKnowledgeDocument(documentId) {
  setStatus(els.knowledgeStatus, "删除中...");
  setButtons(true);
  try {
    const body = await requestJson(`/knowledge/documents/${encodeURIComponent(documentId)}`, {
      method: "DELETE",
    });
    setRaw(body);
    setStatus(els.knowledgeStatus, "文档已删除", "ok");
    await refreshKnowledgeDocuments();
  } catch (err) {
    setStatus(els.knowledgeStatus, err.message, "error");
    if (err.body) setRaw(err.body);
  } finally {
    setButtons(false);
  }
}

function renderKnowledgeDocuments(documents) {
  if (!documents.length) {
    els.knowledgeDocuments.innerHTML = '<div class="case-item"><span>暂无文档</span></div>';
    return;
  }
  els.knowledgeDocuments.innerHTML = documents
    .map((item) => `
      <div class="case-item">
        <strong>${escapeHtml(item.title || item.document_id)}</strong>
        <span>${escapeHtml(item.source || "")}</span>
        <span>${escapeHtml((item.tags || []).join(", "))} / ${escapeHtml(item.chunk_count || 0)} chunks</span>
        <button class="secondary danger" data-document-id="${escapeHtml(item.document_id)}">删除</button>
      </div>
    `)
    .join("");
  els.knowledgeDocuments.querySelectorAll("[data-document-id]").forEach((button) => {
    button.addEventListener("click", () => deleteKnowledgeDocument(button.dataset.documentId));
  });
}

function renderKnowledgeResults(results) {
  if (!results.length) {
    els.knowledgeResults.innerHTML = '<div class="case-item"><span>暂无结果</span></div>';
    return;
  }
  els.knowledgeResults.innerHTML = results
    .map((item) => `
      <div class="case-item">
        <strong>${escapeHtml(item.title || item.document_id)}</strong>
        <span>${escapeHtml(item.source || "")}${item.score !== undefined ? ` / score ${compactNumber(item.score)}` : ""}</span>
        <p>${escapeHtml(shortText(item.content || "", 260))}</p>
      </div>
    `)
    .join("");
}

async function refreshMemory() {
  await refreshContext();
  await refreshBusinessMemory();
}

function memoryQuery() {
  const session = sessionPayload();
  return session.user_id ? `?user_id=${encodeURIComponent(session.user_id)}` : "";
}

async function refreshContext() {
  const session = sessionPayload();
  if (!session.session_id) {
    setStatus(els.memoryStatus, "缺少 session", "error");
    return;
  }
  try {
    const body = await requestJson(`/sessions/${encodeURIComponent(session.session_id)}/context${memoryQuery()}`);
    renderContext(body.context || {});
  } catch (err) {
    setStatus(els.memoryStatus, err.message, "error");
    if (err.body) setRaw(err.body);
  }
}

async function refreshBusinessMemory() {
  const session = sessionPayload();
  if (!session.session_id) return;
  setStatus(els.memoryStatus, "读取中...");
  try {
    const body = await requestJson(`/sessions/${encodeURIComponent(session.session_id)}/memory${memoryQuery()}`);
    renderMemory(body.memories || []);
    setStatus(els.memoryStatus, `${(body.memories || []).length} 条业务记忆`, "ok");
  } catch (err) {
    setStatus(els.memoryStatus, err.message, "error");
    if (err.body) setRaw(err.body);
  }
}

function renderContext(context) {
  const active = context.active_artifact || null;
  const evaluation = context.active_evaluation || null;
  const cards = [];
  if (active?.parse_result_id) {
    const variable = active.selected_variable || active.summary?.selected_variable || "";
    cards.push(`
      <div class="context-line">
        <strong>${escapeHtml(active.file_name || active.parse_result_id)}</strong>
        <span>${escapeHtml(active.file_type || "file")}${variable ? ` / ${escapeHtml(variable)}` : ""}</span>
        <span>${escapeHtml(active.parse_result_id)}</span>
      </div>
    `);
    renderSummary(active.summary || null);
  }
  if (evaluation?.evaluation_id) {
    cards.push(`
      <div class="context-line">
        <strong>预报评估</strong>
        <span>${escapeHtml(evaluation.evaluation_id)}</span>
      </div>
    `);
  }
  els.contextStatus.innerHTML = cards.length ? cards.join("") : "暂无活动上下文";

  const messages = context.recent_messages || [];
  if (!messages.length) {
    els.contextMessages.innerHTML = '<div class="memory-item"><span>暂无最近对话</span></div>';
    return;
  }
  els.contextMessages.innerHTML = messages
    .slice(-6)
    .map((message) => `
      <div class="memory-item">
        <strong>${message.role === "user" ? "用户" : "助手"}</strong>
        <span>${escapeHtml(shortText(message.content, 90))}</span>
      </div>
    `)
    .join("");
}

function renderMemory(memories) {
  if (!memories.length) {
    els.memoryList.innerHTML = '<div class="memory-item"><span>暂无业务记忆</span></div>';
    return;
  }
  els.memoryList.innerHTML = memories
    .map((item, index) => {
      const value = item.value || {};
      const summary = value.summary || {};
      const variable = summary.selected_variable || "";
      const fileName = value.file_name || item.key || item.memory_type;
      const parseId = value.parse_result_id || "";
      return `
        <div class="memory-item">
          <strong>${escapeHtml(fileName)}</strong>
          <span>${escapeHtml(item.memory_type)} / ${escapeHtml(item.key)}${variable ? ` / ${escapeHtml(variable)}` : ""}</span>
          <span>${escapeHtml(item.updated_at || "")}</span>
          ${parseId ? `<button class="secondary" data-memory-index="${index}">继续分析</button>` : ""}
        </div>
      `;
    })
    .join("");

  els.memoryList.querySelectorAll("[data-memory-index]").forEach((button) => {
    button.addEventListener("click", () => {
      const memory = memories[Number(button.dataset.memoryIndex)];
      continueParseResult(memory.value?.parse_result_id, memory.value?.summary);
    });
  });
}

async function clearContext() {
  const session = sessionPayload();
  if (!session.session_id) return;
  setStatus(els.memoryStatus, "清空中...");
  setButtons(true);
  try {
    const body = await requestJson(
      `/sessions/${encodeURIComponent(session.session_id)}/context/clear${memoryQuery()}`,
      { method: "POST" },
    );
    setRaw(body);
    renderContext(body.context || {});
    setStatus(els.memoryStatus, "上下文已清空", "ok");
    await refreshBusinessMemory();
  } catch (err) {
    setStatus(els.memoryStatus, err.message, "error");
    if (err.body) setRaw(err.body);
  } finally {
    setButtons(false);
  }
}

async function searchCases() {
  setStatus(els.caseStatus, "搜索中...");
  setButtons(true);
  const session = sessionPayload();
  const payload = {
    query: clean(els.caseQuery.value),
    session_id: session.session_id,
    user_id: session.user_id,
    case_type: clean(els.caseType.value) || null,
    top_k: Number(els.caseTopK.value || 5),
  };
  try {
    const body = await requestJson("/cases/search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    setRaw(body);
    renderCases(body.results || []);
    setStatus(els.caseStatus, `${(body.results || []).length} 条结果`, "ok");
  } catch (err) {
    setStatus(els.caseStatus, err.message, "error");
    if (err.body) setRaw(err.body);
  } finally {
    setButtons(false);
  }
}

function renderCases(results) {
  if (!results.length) {
    els.caseResults.innerHTML = '<div class="case-item"><span>暂无结果</span></div>';
    return;
  }
  els.caseResults.innerHTML = results
    .map((item, index) => {
      const parseId = item.payload?.parse_result_id || "";
      return `
        <div class="case-item">
          <strong>${escapeHtml(item.title || item.case_id)}</strong>
          <span>${escapeHtml(item.case_type)} / score ${escapeHtml(item.score ?? "")}</span>
          <span>${escapeHtml((item.keywords || []).join(", "))}</span>
          ${parseId ? `<button class="secondary" data-case-index="${index}">继续追问</button>` : ""}
        </div>
      `;
    })
    .join("");

  els.caseResults.querySelectorAll("[data-case-index]").forEach((button) => {
    button.addEventListener("click", () => {
      const item = results[Number(button.dataset.caseIndex)];
      continueParseResult(item.payload?.parse_result_id, item.payload?.summary);
    });
  });
}

async function continueParseResult(parseResultId, summary) {
  if (!parseResultId) return;
  setStatus(els.fileStatus, "继续分析中...");
  setButtons(true);
  const session = sessionPayload();
  const payload = {
    message: clean(els.fileMessage.value) || "请继续分析这个文件",
    parse_result_id: parseResultId,
    session_id: session.session_id,
    user_id: session.user_id,
    top_k: 5,
  };
  switchPanel("filePanel");
  if (summary) renderSummary(summary);
  try {
    const body = await requestJson("/chat/parse-result", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    setRaw(body);
    renderSummary(summaryFromResponse(body) || summary);
    renderKnowledgeRefs(body, els.fileKnowledgeRefs);
    setAnswer(els.answerBox, body.answer);
    setStatus(els.fileStatus, "继续分析完成", "ok");
    await refreshMemory();
  } catch (err) {
    if (err.body?.artifacts) {
      setRaw(err.body);
      renderSummary(summaryFromResponse(err.body) || summary);
      renderKnowledgeRefs(err.body, els.fileKnowledgeRefs);
    } else if (err.body) {
      setRaw(err.body);
    }
    setStatus(els.fileStatus, err.message, "error");
  } finally {
    setButtons(false);
  }
}

function shortText(text, maxLength) {
  const value = String(text || "");
  return value.length > maxLength ? `${value.slice(0, maxLength)}...` : value;
}

function switchPanel(panelId) {
  els.tabs.forEach((tab) => tab.classList.toggle("active", tab.dataset.tab === panelId));
  els.panels.forEach((panel) => panel.classList.toggle("active", panel.id === panelId));
}

function setButtons(disabled) {
  document.querySelectorAll("button").forEach((button) => {
    button.disabled = disabled;
  });
}

function bindEvents() {
  els.tabs.forEach((tab) => tab.addEventListener("click", () => switchPanel(tab.dataset.tab)));
  [els.sessionId, els.userId].forEach((input) => input.addEventListener("change", () => {
    saveSession();
    refreshMemory();
  }));
  els.fileInput.addEventListener("change", () => updateFileDisplay(els.fileInput.files[0] || null));
  ["dragenter", "dragover"].forEach((name) => {
    els.dropZone.addEventListener(name, (event) => {
      event.preventDefault();
      els.dropZone.classList.add("dragover");
    });
  });
  ["dragleave", "drop"].forEach((name) => {
    els.dropZone.addEventListener(name, (event) => {
      event.preventDefault();
      els.dropZone.classList.remove("dragover");
    });
  });
  els.dropZone.addEventListener("drop", (event) => {
    const file = event.dataTransfer.files[0];
    if (file) updateFileDisplay(file);
  });
  els.parseFileBtn.addEventListener("click", parseFile);
  els.analyzeFileBtn.addEventListener("click", analyzeFile);
  els.contextChatBtn.addEventListener("click", contextChat);
  els.calcEvalBtn.addEventListener("click", calculateEval);
  els.chatEvalBtn.addEventListener("click", chatEval);
  els.uploadKnowledgeBtn.addEventListener("click", uploadKnowledge);
  els.searchKnowledgeBtn.addEventListener("click", searchKnowledge);
  els.refreshKnowledgeBtn.addEventListener("click", refreshKnowledgeDocuments);
  els.reindexKnowledgeBtn.addEventListener("click", reindexKnowledge);
  els.refreshMemoryBtn.addEventListener("click", refreshMemory);
  els.clearContextBtn.addEventListener("click", clearContext);
  els.searchCasesBtn.addEventListener("click", searchCases);
  els.clearRawBtn.addEventListener("click", () => setRaw({}));
}

loadSession();
bindEvents();
refreshMemory();
refreshKnowledgeDocuments();
