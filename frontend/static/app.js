/* ── AKS Incident Automation Dashboard ──────────────────────────────────────
   Pure vanilla JS — no framework, no build step.
   Communicates with the FastAPI backend at /api/*.
   Polls for active run status every 2 s; refreshes data every 10 s.
   ─────────────────────────────────────────────────────────────────────────── */

"use strict";

// ── State ─────────────────────────────────────────────────────────────────────
let _selectedRun    = null;
let _editingUser    = null;
let _pollInterval   = null;
let _refreshInterval = null;
let _logEntries     = [];   // in-memory log buffer
let _sseSource      = null; // EventSource instance

// ── Bootstrap ─────────────────────────────────────────────────────────────────
document.addEventListener("DOMContentLoaded", () => {
  loadAll();
  checkServerStatus();
  connectLogStream();

  _refreshInterval = setInterval(loadAll, 10_000);
  setInterval(checkServerStatus, 15_000);

  // Modal close on overlay click
  document.getElementById("modal-overlay").addEventListener("click", (e) => {
    if (e.target === e.currentTarget) closeModal();
  });
});

function loadAll() {
  loadStats();
  loadRuns();
  loadUsers();
}

// ── Server status ─────────────────────────────────────────────────────────────
async function checkServerStatus() {
  const dot = document.getElementById("server-dot");
  const lbl = document.getElementById("server-label");
  try {
    const res = await fetch("/api/server-status");
    const { online } = await res.json();
    dot.className = "dot " + (online ? "online" : "offline");
    lbl.textContent = online ? "MCP Online" : "MCP Offline";
  } catch {
    dot.className = "dot offline";
    lbl.textContent = "MCP Offline";
  }
}

// ── Stats cards ───────────────────────────────────────────────────────────────
async function loadStats() {
  try {
    const s = await apiFetch("/api/stats");
    setEl("stat-runs",       s.total_runs);
    setEl("stat-tickets",    s.tickets_created);
    setEl("stat-tokens",     s.avg_tokens.toLocaleString());
    setEl("stat-confidence", s.avg_confidence + "%");
    setEl("stat-duration",   s.avg_duration + "s");
  } catch (e) { console.warn("Stats load failed", e); }
}

// ── Runs table ────────────────────────────────────────────────────────────────
async function loadRuns() {
  try {
    const runs = await apiFetch("/api/runs?limit=50");
    renderRunsTable(runs);
    if (_selectedRun) {
      // Refresh selected run data if it's still in the list
      const updated = runs.find(r => r.id === _selectedRun.id);
      if (updated) renderRunDetail(updated);
    }
  } catch (e) { console.warn("Runs load failed", e); }
}

function renderRunsTable(runs) {
  const tbody = document.getElementById("runs-tbody");
  if (!runs || runs.length === 0) {
    tbody.innerHTML = `<tr><td class="no-data" colspan="7">No runs yet. Click "Run Analysis" to start.</td></tr>`;
    return;
  }
  tbody.innerHTML = runs.map(r => {
    const sel = _selectedRun?.id === r.id ? " selected" : "";
    const sev = r.severity ? `<span class="badge badge-${r.severity.toLowerCase()}">${r.severity}</span>` : `<span class="badge badge-muted">—</span>`;
    const team = r.classification ? `<span class="badge badge-${r.classification.toLowerCase()}">${r.classification}</span>` : `<span class="badge badge-muted">—</span>`;
    const ticket = r.ticket_id
      ? (r.ticket_url ? `<a class="ticket-link" href="${r.ticket_url}" target="_blank">${r.ticket_id}</a>` : r.ticket_id)
      : `<span class="badge badge-muted">—</span>`;
    const errBadge = r.error ? `<span class="badge badge-danger">ERR</span> ` : "";
    return `
      <tr class="${sel}" onclick="selectRun(${JSON.stringify(JSON.stringify(r)).slice(1,-1)})">
        <td>${errBadge}<strong>${r.pod_name}</strong></td>
        <td style="white-space:nowrap;color:var(--muted);font-size:12px">${fmtTime(r.timestamp)}</td>
        <td>${sev}</td>
        <td>${team}</td>
        <td>${ticket}</td>
        <td style="font-size:12px">${(r.total_tokens||0).toLocaleString()}</td>
        <td style="font-size:12px;color:var(--muted)">${r.duration_seconds}s</td>
      </tr>`;
  }).join("");
}

function selectRun(jsonStr) {
  _selectedRun = JSON.parse(jsonStr);
  renderRunDetail(_selectedRun);
  // Highlight row
  document.querySelectorAll("#runs-tbody tr").forEach(tr => tr.classList.remove("selected"));
  event.currentTarget.classList.add("selected");
}

// ── Run detail panel ──────────────────────────────────────────────────────────
function renderRunDetail(run) {
  _selectedRun = run;
  const panel = document.getElementById("run-detail-body");

  const workflow = renderWorkflow(run);
  const tokens   = renderTokens(run);
  const details  = renderDetails(run);

  panel.innerHTML = `
    <p style="font-size:12px;color:var(--muted);margin-bottom:12px">
      <strong>${run.pod_name}</strong> &nbsp;·&nbsp; ${fmtTime(run.timestamp)}
      &nbsp;·&nbsp; ${run.duration_seconds}s
    </p>
    ${workflow}
    ${tokens}
    ${details}
  `;
}

function renderWorkflow(run) {
  const history = run.node_history || [];
  const error   = run.error || "";

  const steps = [
    { key: "fetch_logs",   label: "Fetch\nLogs",    icon: "📋" },
    { key: "analyze_logs", label: "Analyze\nLogs",  icon: "🔍" },
    { key: "classify",     label: "Classify",       icon: "🏷️" },
    { key: "decision",     label: "Decision",       icon: "⚖️" },
    { key: "action",       label: "Action",         icon: "🎫" },
  ];

  const html = steps.map((s, i) => {
    let cls = "pending";
    if (history.includes(s.key)) {
      if (error && error.toLowerCase().includes(s.key.replace("_", ""))) {
        cls = "error";
      } else if (s.key === "action" && !run.ticket_id) {
        cls = "skipped";
      } else if (s.key === "decision" && !run.needs_ticket) {
        cls = "skipped";
      } else {
        cls = "done";
      }
    }
    return `
      <div class="pipeline-step ${cls}">
        <div class="step-dot">${s.icon}</div>
        <div class="step-label">${s.label.replace("\n", "<br>")}</div>
      </div>`;
  }).join("");

  return `<div class="workflow-pipeline">${html}</div>`;
}

function renderTokens(run) {
  const inp  = (run.input_tokens  || 0).toLocaleString();
  const out  = (run.output_tokens || 0).toLocaleString();
  const tot  = (run.total_tokens  || 0).toLocaleString();
  const calls = run.llm_calls || 0;
  return `
    <div class="token-grid">
      <div class="token-box">
        <div class="tk-val">${inp}</div>
        <div class="tk-lbl">Input tokens</div>
      </div>
      <div class="token-box">
        <div class="tk-val">${out}</div>
        <div class="tk-lbl">Output tokens</div>
      </div>
      <div class="token-box">
        <div class="tk-val">${tot}</div>
        <div class="tk-lbl">Total · ${calls} call${calls!==1?"s":""}</div>
      </div>
    </div>`;
}

function renderDetails(run) {
  if (!run.issue_detected) {
    const msg = run.error
      ? `<span style="color:var(--danger)">${run.error}</span>`
      : run.issue_summary || "No issues detected in the log window.";
    return `<p style="font-size:13px;color:var(--muted)">${msg}</p>`;
  }

  const conf    = Math.round((run.classification_confidence || 0) * 100);
  const confBar = `
    <div class="conf-bar-wrap">
      <div class="conf-bar"><div class="conf-bar-fill" style="width:${conf}%"></div></div>
      <span class="conf-pct">${conf}%</span>
    </div>`;

  const indicators = (run.key_indicators || []).map(i => `<li>${i}</li>`).join("");
  const ticketLine = run.ticket_id
    ? (run.ticket_url
        ? `<a class="ticket-link" href="${run.ticket_url}" target="_blank">${run.ticket_id}</a>${run.ticket_duplicate ? " (duplicate)" : ""}`
        : run.ticket_id)
    : run.skip_reason || "—";

  return `
    <div class="detail-grid">
      <div class="detail-item">
        <div class="di-label">Severity</div>
        <div class="di-value"><span class="badge badge-${(run.severity||"low").toLowerCase()}">${run.severity||"—"}</span></div>
      </div>
      <div class="detail-item">
        <div class="di-label">Team</div>
        <div class="di-value"><span class="badge badge-${(run.classification||"muted").toLowerCase()}">${run.classification||"—"}</span></div>
      </div>
      <div class="detail-item" style="grid-column:1/-1">
        <div class="di-label">Summary</div>
        <div class="di-value">${run.issue_summary}</div>
      </div>
      <div class="detail-item" style="grid-column:1/-1">
        <div class="di-label">Confidence</div>
        <div class="di-value">${confBar}</div>
      </div>
      <div class="detail-item" style="grid-column:1/-1">
        <div class="di-label">Reasoning</div>
        <div class="di-value" style="color:var(--muted)">${run.classification_reasoning||"—"}</div>
      </div>
      <div class="detail-item" style="grid-column:1/-1">
        <div class="di-label">Jira Ticket</div>
        <div class="di-value">${ticketLine}</div>
      </div>
    </div>
    ${indicators ? `<div><div style="font-size:10px;color:var(--muted);text-transform:uppercase;letter-spacing:.4px;margin-bottom:4px">Key Indicators</div><ul class="indicators">${indicators}</ul></div>` : ""}
  `;
}

// ── Users table ───────────────────────────────────────────────────────────────
async function loadUsers() {
  try {
    const users = await apiFetch("/api/users");
    renderUsersTable(users);
  } catch (e) { console.warn("Users load failed", e); }
}

function renderUsersTable(users) {
  const tbody = document.getElementById("users-tbody");
  if (!users || users.length === 0) {
    tbody.innerHTML = `<tr><td class="no-data" colspan="6">No team members yet. Click "+ Add Member" to add one.</td></tr>`;
    return;
  }
  tbody.innerHTML = users.map(u => `
    <tr>
      <td><strong>${esc(u.name)}</strong></td>
      <td style="color:var(--muted);font-size:12px">${esc(u.email||"—")}</td>
      <td style="font-family:monospace;font-size:12px">${esc(u.jira_account_id)}</td>
      <td><span class="badge badge-${u.team.toLowerCase()}">${u.team}</span></td>
      <td style="font-size:12px;color:var(--muted)">${u.tickets_assigned||0}</td>
      <td>
        <button class="btn btn-secondary btn-sm" onclick="openEditUser('${u.id}')">Edit</button>
        <button class="btn btn-danger btn-sm" style="margin-left:4px" onclick="confirmDeleteUser('${u.id}','${esc(u.name)}')">Delete</button>
      </td>
    </tr>`).join("");
}

// ── Run Analysis Modal ────────────────────────────────────────────────────────
async function openRunModal() {
  _editingUser = null;
  document.getElementById("run-modal").style.display  = "block";
  document.getElementById("user-modal").style.display = "none";
  document.getElementById("seconds-input").value = "60";
  updateSecondsHint();
  openModal();
  await loadNamespaces();
}

function updateSecondsHint() {
  const s   = parseInt(document.getElementById("seconds-input").value) || 0;
  const h   = document.getElementById("seconds-hint");
  if (!h) return;
  if (s < 60)        h.textContent = `= ${s}s`;
  else if (s < 3600) h.textContent = `= ${(s/60).toFixed(1)} minute${s===60?"":"s"}`;
  else               h.textContent = `= ${(s/3600).toFixed(1)} hours`;
}

async function loadNamespaces() {
  const nsSel = document.getElementById("ns-select");
  nsSel.innerHTML = `<option value="">Loading…</option>`;
  document.getElementById("pod-select").innerHTML = `<option value="">Select a namespace first</option>`;
  try {
    const data = await apiFetch("/api/k8s/namespaces");
    const namespaces = data.namespaces || [];
    if (!namespaces.length) {
      nsSel.innerHTML = `<option value="">No namespaces found</option>`;
      return;
    }
    // Pre-select configured default namespace
    nsSel.innerHTML = namespaces.map(ns =>
      `<option value="${esc(ns)}" ${ns === "default" ? "selected" : ""}>${esc(ns)}</option>`
    ).join("");
    await loadPods(nsSel.value);
  } catch (e) {
    nsSel.innerHTML = `<option value="">Failed to load namespaces</option>`;
    showToast("Could not reach cluster: " + (e.message || ""), "error");
  }
}

async function onNamespaceChange() {
  const ns = document.getElementById("ns-select").value;
  if (ns) await loadPods(ns);
}

async function loadPods(namespace) {
  const podSel  = document.getElementById("pod-select");
  const hint    = document.getElementById("pod-status-hint");
  podSel.innerHTML = `<option value="">Loading pods…</option>`;
  if (hint) hint.textContent = "";
  try {
    const data = await apiFetch(`/api/k8s/pods?namespace=${encodeURIComponent(namespace)}`);
    const pods = data.pods || [];
    if (!pods.length) {
      podSel.innerHTML = `<option value="">No pods found in ${esc(namespace)}</option>`;
      return;
    }
    podSel.innerHTML = pods.map(p => {
      const icon = p.ready ? "🟢" : (p.status === "Running" ? "🟡" : "🔴");
      return `<option value="${esc(p.name)}">${icon} ${esc(p.name)} (${esc(p.status)})</option>`;
    }).join("");
    if (hint) {
      const ready = pods.filter(p => p.ready).length;
      hint.textContent = `${pods.length} pods  ·  ${ready} ready`;
    }
  } catch (e) {
    podSel.innerHTML = `<option value="">Failed to load pods</option>`;
  }
}

async function submitRun() {
  const podName   = document.getElementById("pod-select").value;
  const namespace = document.getElementById("ns-select").value;
  const seconds   = parseInt(document.getElementById("seconds-input").value) || 60;

  if (!podName)   { showToast("Select a pod.", "error"); return; }
  if (!namespace) { showToast("Select a namespace.", "error"); return; }

  const btn = document.getElementById("btn-submit-run");
  btn.disabled = true;
  btn.innerHTML = `<span class="spinner"></span> Starting…`;

  try {
    await apiFetch("/api/runs", { method: "POST", body: { pod_name: podName, namespace, seconds } });
    closeModal();
    showToast("Analysis started — polling for results…", "success");
    startPolling();
  } catch (e) {
    showToast(e.message || "Failed to start run.", "error");
    btn.disabled = false;
    btn.innerHTML = "▶ Run";
  }
}

function startPolling() {
  if (_pollInterval) return;
  setRunning(true);
  _pollInterval = setInterval(async () => {
    const active = await apiFetch("/api/runs/active").catch(() => null);
    if (!active || Object.keys(active).length === 0 || active.status === "stopped") {
      clearInterval(_pollInterval);
      _pollInterval = null;
      setRunning(false);
      loadAll();
    } else {
      loadRuns();
    }
  }, 2000);
}

function setRunning(on) {
  document.getElementById("btn-run").style.display  = on ? "none"  : "";
  document.getElementById("btn-stop").style.display = on ? ""      : "none";
}

async function stopRun() {
  const btn = document.getElementById("btn-stop");
  btn.disabled = true;
  btn.textContent = "Stopping…";
  try {
    await apiFetch("/api/runs/active", { method: "DELETE" });
    showToast("Run stopped.", "success");
  } catch (e) {
    showToast(e.message || "Could not stop run.", "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "⏹ Stop";
    setRunning(false);
    if (_pollInterval) { clearInterval(_pollInterval); _pollInterval = null; }
    loadAll();
  }
}

// ── User Modal (add / edit) ───────────────────────────────────────────────────
function openAddUser() {
  _editingUser = null;
  document.getElementById("user-modal-title").textContent = "Add Team Member";
  document.getElementById("user-name").value          = "";
  document.getElementById("user-email").value         = "";
  document.getElementById("user-account").value       = "";
  document.getElementById("user-team").value          = "DEV";
  document.getElementById("run-modal").style.display  = "none";
  document.getElementById("user-modal").style.display = "block";
  openModal();
  document.getElementById("user-name").focus();
}

async function openEditUser(userId) {
  const users = await apiFetch("/api/users");
  const user  = users.find(u => u.id === userId);
  if (!user) return;
  _editingUser = user;
  document.getElementById("user-modal-title").textContent = "Edit Team Member";
  document.getElementById("user-name").value    = user.name;
  document.getElementById("user-email").value   = user.email || "";
  document.getElementById("user-account").value = user.jira_account_id;
  document.getElementById("user-team").value    = user.team;
  document.getElementById("run-modal").style.display  = "none";
  document.getElementById("user-modal").style.display = "block";
  openModal();
}

async function submitUser() {
  const payload = {
    name:             document.getElementById("user-name").value.trim(),
    email:            document.getElementById("user-email").value.trim(),
    jira_account_id:  document.getElementById("user-account").value.trim(),
    team:             document.getElementById("user-team").value,
  };
  if (!payload.name || !payload.jira_account_id) {
    showToast("Name and Jira Account ID are required.", "error"); return;
  }
  const btn = document.getElementById("btn-submit-user");
  btn.disabled = true;
  btn.innerHTML = `<span class="spinner"></span>`;

  try {
    if (_editingUser) {
      await apiFetch(`/api/users/${_editingUser.id}`, { method: "PUT", body: payload });
      showToast("Team member updated.", "success");
    } else {
      await apiFetch("/api/users", { method: "POST", body: payload });
      showToast("Team member added.", "success");
    }
    closeModal();
    loadUsers();
  } catch (e) {
    showToast(e.message || "Save failed.", "error");
    btn.disabled = false;
    btn.innerHTML = "Save";
  }
}

async function confirmDeleteUser(userId, name) {
  if (!confirm(`Delete team member "${name}"?`)) return;
  try {
    await apiFetch(`/api/users/${userId}`, { method: "DELETE" });
    showToast("Team member removed.", "success");
    loadUsers();
  } catch (e) { showToast("Delete failed.", "error"); }
}

// ── Modal helpers ─────────────────────────────────────────────────────────────
function openModal()  { document.getElementById("modal-overlay").classList.add("open"); }
function closeModal() {
  document.getElementById("modal-overlay").classList.remove("open");
  setTimeout(() => {
    document.getElementById("btn-submit-run").disabled  = false;
    document.getElementById("btn-submit-run").innerHTML = "▶ Run";
    document.getElementById("btn-submit-user").disabled  = false;
    document.getElementById("btn-submit-user").innerHTML = "Save";
  }, 200);
}

// ── Toast ─────────────────────────────────────────────────────────────────────
function showToast(msg, type = "") {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.className   = "toast " + type;
  void t.offsetWidth;  // reflow
  t.classList.add("show");
  setTimeout(() => t.classList.remove("show"), 3200);
}

// ── Live Log Stream (SSE) ─────────────────────────────────────────────────────

function connectLogStream() {
  if (_sseSource) { _sseSource.close(); }

  _sseSource = new EventSource("/api/logs/stream");

  const handlers = {
    run_start:    handleRunStart,
    run_end:      handleRunEnd,
    node_start:   handleNodeStart,
    node_end:     handleNodeEnd,
    llm_call:     handleLlmCall,
    llm_response: handleLlmResponse,
    mcp_call:     handleMcpCall,
    mcp_result:   handleMcpResult,
    log_content:  handleLogContent,
    token_update: handleTokenUpdate,
    log:          handleLogMsg,
  };

  Object.entries(handlers).forEach(([type, fn]) => {
    _sseSource.addEventListener(type, (e) => {
      try { fn(JSON.parse(e.data)); } catch {}
    });
  });

  _sseSource.onerror = () => {
    // auto-reconnect after 3s on error
    setTimeout(connectLogStream, 3000);
  };
}

function handleRunStart(d) {
  clearLogs();
  setRunning(true);
  document.getElementById("live-tokens").style.display = "flex";
  appendLog("run", `▶ RUN STARTED\n  pod: ${d.pod_name}  window: ${d.minutes || "?"}m`);
}

function handleRunEnd(d) {
  setRunning(false);
  if (d.error) {
    appendLog("error", `✗ RUN ENDED WITH ERROR  (${d.duration}s)\n  ${d.error}`);
  } else {
    appendLog("success", `✓ RUN COMPLETE  ${d.duration}s  ·  ${(d.total_tokens||0).toLocaleString()} total tokens`);
  }
}

function handleNodeStart(d) {
  const labels = {
    fetch_logs:   "Fetch Logs    — calling MCP get_aks_logs",
    analyze_logs: "Analyze Logs  — sending logs to LLM",
    classify:     "Classify      — determining team ownership",
    decision:     "Decision      — checking ticket threshold",
    action:       "Action        — creating + assigning Jira ticket",
  };
  appendLog("node", `┌─ NODE: ${(labels[d.node] || d.node).toUpperCase()}`);
}

function handleNodeEnd(d) {
  appendLog("node-end", `└─ done  [${d.node}]  keys: ${(d.keys||[]).join(", ")}`);
}

function handleLlmCall(d) {
  const sys = d.system ? d.system.replace(/\s+/g, " ").trim().slice(0, 120) : "";
  const prompt = (d.prompt || "").trim();
  // Show the full prompt in collapsed form — first 400 chars then "…"
  const preview = prompt.slice(0, 400) + (prompt.length > 400 ? "\n  … [" + prompt.length + " chars total]" : "");
  appendLog("llm", [
    `⬆ LLM REQUEST  [${d.node || "—"}]  model: ${d.model}  len: ${d.prompt_len}`,
    sys   ? `  system: ${sys}` : null,
    `  prompt:\n${preview.split("\n").map(l => "    " + l).join("\n")}`,
  ].filter(Boolean).join("\n"));
}

function handleLlmResponse(d) {
  const resp = (d.response || d.response_preview || "").trim();
  const preview = resp.slice(0, 500) + (resp.length > 500 ? "\n  … [" + resp.length + " chars total]" : "");
  appendLog("llm-resp", [
    `⬇ LLM RESPONSE  [${d.node || "—"}]  in:${d.input_tokens} out:${d.output_tokens}`,
    `  ${preview.split("\n").map((l, i) => (i === 0 ? l : "  " + l)).join("\n")}`,
  ].join("\n"));
}

function handleMcpCall(d) {
  appendLog("mcp", `⚙ MCP CALL  tool: ${d.tool}\n  server: ${d.server}\n  args: ${d.args}`);
}

function handleMcpResult(d) {
  const icon = d.success ? "✓" : "✗";
  appendLog(d.success ? "mcp-ok" : "error",
    `${icon} MCP RESULT  tool: ${d.tool}\n  ${d.preview}`);
}

function handleLogContent(d) {
  const lines = (d.logs || "").split("\n").filter(Boolean);
  const shown = lines.slice(0, 30);
  const more  = lines.length > 30 ? `\n  … and ${lines.length - 30} more lines` : "";
  appendLog("logs", [
    `📋 FETCHED LOGS  pod: ${d.pod_name}  ${d.line_count} relevant line(s)  ${d.chars} chars`,
    ...shown.map(l => "  " + l),
    more,
  ].filter(Boolean).join("\n"));
}

function handleTokenUpdate(d) {
  setEl("lt-in",    d.input_tokens.toLocaleString()  + " in");
  setEl("lt-out",   d.output_tokens.toLocaleString() + " out");
  setEl("lt-tot",   d.total_tokens.toLocaleString()  + " total");
  setEl("lt-calls", d.calls + " call" + (d.calls !== 1 ? "s" : ""));
}

function handleLogMsg(d) {
  const lvl = (d.level || "info").toLowerCase();
  appendLog(lvl === "warning" ? "warn" : lvl === "error" ? "error" : "info", d.msg || "");
}

function appendLog(type, text) {
  const MAX = 300;
  if (_logEntries.length >= MAX) _logEntries.shift();
  _logEntries.push({ type, text, ts: Date.now() });
  renderLogWindow();
}

function renderLogWindow() {
  const win = document.getElementById("log-window");
  if (!win) return;
  const atBottom = win.scrollHeight - win.scrollTop - win.clientHeight < 40;

  win.innerHTML = _logEntries.map(e => {
    const time = new Date(e.ts).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    const lines = esc(e.text).split("\n");
    const first = lines[0];
    const rest  = lines.slice(1).map(l => `<span class="log-continuation">${l}</span>`).join("");
    return `<div class="log-entry log-${e.type}"><span class="log-ts">${time}</span><span class="log-msg">${first}${rest ? "<br>" + rest : ""}</span></div>`;
  }).join("");

  if (atBottom) win.scrollTop = win.scrollHeight;
}

function clearLogs() {
  _logEntries = [];
  document.getElementById("live-tokens").style.display = "none";
  const win = document.getElementById("log-window");
  if (win) win.innerHTML = `<div class="log-empty">Waiting for a run to start…</div>`;
}

// ── Utilities ─────────────────────────────────────────────────────────────────
async function apiFetch(url, opts = {}) {
  const init = { method: opts.method || "GET", headers: {} };
  if (opts.body) {
    init.body            = JSON.stringify(opts.body);
    init.headers["Content-Type"] = "application/json";
  }
  const res = await fetch(url, init);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
  return data;
}

function setEl(id, val) {
  const el = document.getElementById(id);
  if (el) el.textContent = val;
}

function fmtTime(iso) {
  if (!iso) return "—";
  try {
    const d = new Date(iso);
    return d.toLocaleString(undefined, { month:"short", day:"numeric", hour:"2-digit", minute:"2-digit" });
  } catch { return iso; }
}

function esc(s) {
  return String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}
