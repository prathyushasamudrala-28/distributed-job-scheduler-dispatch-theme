// ============================================================================
// App state
// ============================================================================
const State = {
  user: null,
  projects: [],
  currentProjectId: null,
  queues: [],
  currentView: "overview",
  jobsPage: 1,
  pulseHistory: [],      // {kind: 'completed'|'failed'|'dead'} ticks, newest last
};

// ============================================================================
// Bootstrapping
// ============================================================================
window.addEventListener("DOMContentLoaded", () => {
  wireAuthForm();
  wireAppShell();
  if (Api.token) {
    boot().catch(() => showAuth());
  } else {
    showAuth();
  }
});

async function boot() {
  const meRes = await Api.me();
  State.user = meRes.user;
  document.getElementById("user-email").textContent = State.user.email;

  const projRes = await Api.listProjects();
  State.projects = projRes.data;

  if (State.projects.length === 0) {
    toast("No projects yet. Create one from your organization first.", "error");
  }

  const sel = document.getElementById("project-select");
  sel.innerHTML = State.projects.map(p => `<option value="${p.id}">${escapeHtml(p.name)}</option>`).join("");
  State.currentProjectId = State.projects[0] && State.projects[0].id;
  sel.value = State.currentProjectId || "";
  sel.onchange = () => { State.currentProjectId = sel.value; refreshQueuesCache().then(renderCurrentView); };

  showApp();
  await refreshQueuesCache();
  renderCurrentView();
  connectRealtime();
  startPolling();
}

function showAuth() {
  document.getElementById("view-auth").classList.remove("hidden");
  document.getElementById("view-app").classList.add("hidden");
}
function showApp() {
  document.getElementById("view-auth").classList.add("hidden");
  document.getElementById("view-app").classList.remove("hidden");
}

// ============================================================================
// Auth screen
// ============================================================================
function wireAuthForm() {
  document.querySelectorAll(".tab-btn").forEach(btn => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      const tab = btn.dataset.tab;
      document.getElementById("form-login").classList.toggle("hidden", tab !== "login");
      document.getElementById("form-register").classList.toggle("hidden", tab !== "register");
      hideAuthError();
    });
  });

  document.getElementById("form-login").addEventListener("submit", async (e) => {
    e.preventDefault();
    hideAuthError();
    try {
      const res = await Api.login(
        document.getElementById("login-email").value.trim(),
        document.getElementById("login-password").value
      );
      Api.setToken(res.token);
      await boot();
    } catch (err) {
      showAuthError(err.message);
    }
  });

  document.getElementById("form-register").addEventListener("submit", async (e) => {
    e.preventDefault();
    hideAuthError();
    try {
      const res = await Api.register({
        name: document.getElementById("reg-name").value.trim(),
        email: document.getElementById("reg-email").value.trim(),
        password: document.getElementById("reg-password").value,
        organization_name: document.getElementById("reg-org").value.trim(),
      });
      Api.setToken(res.token);
      await boot();
    } catch (err) {
      showAuthError(err.message);
    }
  });
}
function showAuthError(msg) {
  const el = document.getElementById("auth-error");
  el.textContent = msg;
  el.classList.remove("hidden");
}
function hideAuthError() { document.getElementById("auth-error").classList.add("hidden"); }

// ============================================================================
// App shell: nav + logout
// ============================================================================
function wireAppShell() {
  document.querySelectorAll(".nav-item").forEach(btn => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".nav-item").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      State.currentView = btn.dataset.view;
      document.querySelectorAll(".view").forEach(v => v.classList.add("hidden"));
      document.getElementById("view-" + State.currentView).classList.remove("hidden");
      renderCurrentView();
    });
  });

  document.getElementById("btn-logout").addEventListener("click", () => {
    Api.setToken(null);
    location.reload();
  });

  document.getElementById("btn-new-queue").addEventListener("click", openNewQueueModal);
  document.getElementById("btn-new-job").addEventListener("click", () => openNewJobModal());
  document.getElementById("btn-refresh-jobs").addEventListener("click", renderJobsView);
  document.getElementById("filter-queue").addEventListener("change", () => { State.jobsPage = 1; renderJobsView(); });
  document.getElementById("filter-status").addEventListener("change", () => { State.jobsPage = 1; renderJobsView(); });
  document.getElementById("filter-type").addEventListener("change", () => { State.jobsPage = 1; renderJobsView(); });
  document.getElementById("dlq-queue-select").addEventListener("change", renderDlqView);
  document.getElementById("modal-backdrop").addEventListener("click", (e) => {
    if (e.target.id === "modal-backdrop") closeModal();
  });
}

function renderCurrentView() {
  const fns = {
    overview: renderOverview,
    queues: renderQueuesView,
    jobs: renderJobsView,
    workers: renderWorkersView,
    dlq: renderDlqView,
  };
  (fns[State.currentView] || renderOverview)();
}

// ============================================================================
// Shared data fetch
// ============================================================================
async function refreshQueuesCache() {
  if (!State.currentProjectId) { State.queues = []; return; }
  const res = await Api.listQueues(State.currentProjectId);
  State.queues = res.data;

  const filterSel = document.getElementById("filter-queue");
  filterSel.innerHTML = `<option value="">All queues</option>` +
    State.queues.map(q => `<option value="${q.id}">${escapeHtml(q.name)}</option>`).join("");

  const dlqSel = document.getElementById("dlq-queue-select");
  dlqSel.innerHTML = State.queues.map(q => `<option value="${q.id}">${escapeHtml(q.name)}</option>`).join("");
}

async function fetchQueueStats() {
  const results = await Promise.all(State.queues.map(q => Api.getQueue(q.id)));
  return results; // each has .stats
}

// ============================================================================
// Overview
// ============================================================================
async function renderOverview() {
  const el = document.getElementById("overview-stats");
  const cardsEl = document.getElementById("overview-queues");
  if (!State.queues.length) {
    el.innerHTML = "";
    cardsEl.innerHTML = `<div class="empty-state">No queues yet. Create one from the Queues tab to get started.</div>`;
    return;
  }
  const detailed = await fetchQueueStats();
  const totals = { queued: 0, scheduled: 0, claimed: 0, running: 0, completed: 0, failed: 0, dead_letter: 0 };
  detailed.forEach(q => Object.keys(totals).forEach(k => totals[k] += (q.stats[k] || 0)));

  el.innerHTML = `
    <div class="stat-card"><div class="num">${totals.queued + totals.scheduled}</div><div class="label">Pending</div></div>
    <div class="stat-card"><div class="num">${totals.claimed + totals.running}</div><div class="label">In flight</div></div>
    <div class="stat-card"><div class="num">${totals.completed}</div><div class="label">Completed</div></div>
    <div class="stat-card"><div class="num">${totals.dead_letter}</div><div class="label">Dead-lettered</div></div>
  `;

  cardsEl.innerHTML = detailed.map(q => `
    <div class="queue-card">
      <div class="queue-card-head">
        <span class="name">${escapeHtml(q.name)}</span>
        <span class="badge ${q.is_paused ? "badge-paused" : "badge-live"}">${q.is_paused ? "paused" : "live"}</span>
      </div>
      <div class="queue-mini-stats">
        <span>queued <b>${q.stats.queued + q.stats.scheduled}</b></span>
        <span>running <b>${q.stats.running}</b></span>
        <span>dead <b>${q.stats.dead_letter}</b></span>
      </div>
    </div>
  `).join("");
}

// ============================================================================
// Queues view
// ============================================================================
async function renderQueuesView() {
  const tbody = document.getElementById("queues-tbody");
  if (!State.queues.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="empty-state">No queues in this project yet.</td></tr>`;
    return;
  }
  const detailed = await fetchQueueStats();
  tbody.innerHTML = detailed.map(q => `
    <tr>
      <td>${escapeHtml(q.name)}</td>
      <td class="mono">${q.priority}</td>
      <td class="mono">${q.concurrency_limit}</td>
      <td><span class="badge ${q.is_paused ? "badge-paused" : "badge-live"}">${q.is_paused ? "paused" : "live"}</span></td>
      <td class="mono">${q.stats.queued + q.stats.scheduled}</td>
      <td class="mono">${q.stats.claimed + q.stats.running}</td>
      <td class="mono">${q.stats.dead_letter}</td>
      <td>
        ${q.is_paused
          ? `<button class="btn-ghost btn-small" data-act="resume" data-id="${q.id}">Resume</button>`
          : `<button class="btn-ghost btn-small" data-act="pause" data-id="${q.id}">Pause</button>`}
      </td>
    </tr>
  `).join("");

  tbody.querySelectorAll("button[data-act]").forEach(btn => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.id;
      try {
        if (btn.dataset.act === "pause") await Api.pauseQueue(id);
        else await Api.resumeQueue(id);
        await refreshQueuesCache();
        renderQueuesView();
      } catch (err) { toast(err.message, "error"); }
    });
  });
}

function openNewQueueModal() {
  openModal(`
    <h2>New queue</h2>
    <p class="subtle">Queues hold jobs for a specific pipeline (e.g. "emails", "reports").</p>
    <div class="form-grid" id="queue-form">
      <label>Name<input id="q-name" placeholder="e.g. email-notifications" required></label>
      <label>Priority (higher runs first)<input id="q-priority" type="number" value="0"></label>
      <label>Concurrency limit<input id="q-concurrency" type="number" value="5" min="1"></label>
      <div class="form-actions">
        <button class="btn-ghost" id="q-cancel">Cancel</button>
        <button class="btn-primary" id="q-submit">Create queue</button>
      </div>
    </div>
  `);
  document.getElementById("q-cancel").onclick = closeModal;
  document.getElementById("q-submit").onclick = async () => {
    const name = document.getElementById("q-name").value.trim();
    if (!name) return toast("Name is required", "error");
    try {
      await Api.createQueue({
        project_id: State.currentProjectId,
        name,
        priority: parseInt(document.getElementById("q-priority").value || "0", 10),
        concurrency_limit: parseInt(document.getElementById("q-concurrency").value || "5", 10),
      });
      closeModal();
      toast("Queue created", "success");
      await refreshQueuesCache();
      renderCurrentView();
    } catch (err) { toast(err.message, "error"); }
  };
}

// ============================================================================
// Jobs view
// ============================================================================
async function renderJobsView() {
  await ensureQueueSelected("filter-queue");
  const queueId = document.getElementById("filter-queue").value;
  const tbody = document.getElementById("jobs-tbody");
  if (!queueId) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty-state">Create a queue first.</td></tr>`;
    document.getElementById("jobs-pager").innerHTML = "";
    return;
  }

  const params = { queue_id: queueId, page: State.jobsPage, page_size: 20 };
  const status = document.getElementById("filter-status").value;
  const type = document.getElementById("filter-type").value;
  if (status) params.status = status;
  if (type) params.type = type;

  const res = await Api.listJobs(params);
  if (!res.data.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty-state">No jobs match these filters.</td></tr>`;
  } else {
    tbody.innerHTML = res.data.map(j => `
      <tr class="job-row" data-id="${j.id}" style="cursor:pointer">
        <td class="mono">${j.id.slice(0, 8)}</td>
        <td>${j.type}</td>
        <td><span class="status-pill"><i class="dot dot-${dotClass(j.status)}"></i>${j.status}</span></td>
        <td class="mono">${j.priority}</td>
        <td class="mono">${j.attempt_count}</td>
        <td class="mono">${timeAgo(j.created_at)}</td>
        <td></td>
      </tr>
    `).join("");
    tbody.querySelectorAll(".job-row").forEach(row => {
      row.addEventListener("click", () => openJobDetailModal(row.dataset.id));
    });
  }

  const p = res.pagination;
  const pager = document.getElementById("jobs-pager");
  pager.innerHTML = `
    <button class="btn-ghost btn-small" id="pg-prev" ${p.page <= 1 ? "disabled" : ""}>Prev</button>
    <span class="subtle">Page ${p.page} of ${Math.max(p.pages, 1)} (${p.total} jobs)</span>
    <button class="btn-ghost btn-small" id="pg-next" ${p.page >= p.pages ? "disabled" : ""}>Next</button>
  `;
  const prevBtn = document.getElementById("pg-prev");
  const nextBtn = document.getElementById("pg-next");
  if (prevBtn) prevBtn.onclick = () => { State.jobsPage = Math.max(1, State.jobsPage - 1); renderJobsView(); };
  if (nextBtn) nextBtn.onclick = () => { State.jobsPage = State.jobsPage + 1; renderJobsView(); };
}

function dotClass(status) {
  return { dead_letter: "dead" }[status] || status;
}

async function ensureQueueSelected(selectId) {
  const sel = document.getElementById(selectId);
  if (!sel.value && State.queues.length) sel.value = State.queues[0].id;
}

async function openJobDetailModal(jobId) {
  openModal(`<div class="empty-state">Loading job…</div>`);
  try {
    const job = await Api.getJob(jobId);
    const canRetry = job.status === "failed" || job.status === "dead_letter";
    const canCancel = !["running", "completed", "cancelled", "dead_letter"].includes(job.status);

    openModal(`
      <h2>Job <span class="mono">${job.id.slice(0, 8)}</span></h2>
      <p class="subtle">${job.type} · <span class="status-pill"><i class="dot dot-${dotClass(job.status)}"></i>${job.status}</span></p>

      <div class="detail-section">
        <h3>Details</h3>
        <div class="kv-grid">
          <span class="k">Attempts</span><span class="v">${job.attempt_count}${job.max_retries != null ? " / " + job.max_retries : ""}</span>
          <span class="k">Priority</span><span class="v">${job.priority}</span>
          <span class="k">Created</span><span class="v">${new Date(job.created_at).toLocaleString()}</span>
          <span class="k">Run at</span><span class="v">${job.run_at ? new Date(job.run_at).toLocaleString() : "—"}</span>
          <span class="k">Claimed by</span><span class="v">${job.claimed_by ? job.claimed_by.slice(0, 8) : "—"}</span>
        </div>
      </div>

      <div class="detail-section">
        <h3>Payload</h3>
        <pre class="payload">${escapeHtml(JSON.stringify(job.payload, null, 2))}</pre>
      </div>

      ${job.dead_letter_entry ? `
      <div class="detail-section">
        <h3>Dead letter reason</h3>
        <pre class="payload">${escapeHtml(job.dead_letter_entry.error_message || "")}</pre>
      </div>` : ""}

      <div class="detail-section">
        <h3>Execution history (${job.executions.length})</h3>
        ${job.executions.length ? job.executions.map(e => `
          <div class="log-line">
            <span class="ts">#${e.attempt_number}</span>
            <span class="lvl-${e.status === "failed" ? "error" : "info"}">${e.status}</span>
            <span>${e.duration_ms != null ? e.duration_ms + "ms" : ""}</span>
            <span>${e.error_message ? escapeHtml(e.error_message) : ""}</span>
          </div>
        `).join("") : `<p class="subtle">No attempts yet.</p>`}
      </div>

      <div class="detail-section">
        <h3>Logs</h3>
        ${job.logs.length ? job.logs.map(l => `
          <div class="log-line">
            <span class="ts">${new Date(l.timestamp).toLocaleTimeString()}</span>
            <span class="lvl-${l.level}">${l.level}</span>
            <span>${escapeHtml(l.message)}</span>
          </div>
        `).join("") : `<p class="subtle">No logs yet.</p>`}
      </div>

      <div class="form-actions">
        <button class="btn-ghost" id="job-close">Close</button>
        ${canCancel ? `<button class="btn-danger" id="job-cancel">Cancel job</button>` : ""}
        ${canRetry ? `<button class="btn-primary" id="job-retry">Retry now</button>` : ""}
      </div>
    `);

    document.getElementById("job-close").onclick = closeModal;
    const cancelBtn = document.getElementById("job-cancel");
    if (cancelBtn) cancelBtn.onclick = async () => {
      try { await Api.cancelJob(job.id); closeModal(); toast("Job cancelled", "success"); renderJobsView(); }
      catch (err) { toast(err.message, "error"); }
    };
    const retryBtn = document.getElementById("job-retry");
    if (retryBtn) retryBtn.onclick = async () => {
      try { await Api.retryJob(job.id); closeModal(); toast("Job re-queued", "success"); renderJobsView(); }
      catch (err) { toast(err.message, "error"); }
    };
  } catch (err) {
    openModal(`<p class="field-error">${escapeHtml(err.message)}</p>`);
  }
}

function openNewJobModal() {
  const queueOptions = State.queues.map(q => `<option value="${q.id}">${escapeHtml(q.name)}</option>`).join("");
  openModal(`
    <h2>New job</h2>
    <div class="form-grid">
      <label>Queue<select id="j-queue">${queueOptions}</select></label>
      <label>Type
        <select id="j-type">
          <option value="immediate">Immediate — run as soon as a worker is free</option>
          <option value="delayed">Delayed — run after N seconds</option>
          <option value="scheduled">Scheduled — run at a specific time</option>
          <option value="recurring">Recurring — run on a cron schedule</option>
          <option value="batch">Batch — run many payloads together</option>
        </select>
      </label>
      <div id="j-type-fields"></div>
      <label>Payload (JSON) <span class="subtle" style="margin:0">— try {"task":"flaky"} or {"task":"always_fail"}</span>
        <textarea id="j-payload">{"task": "noop"}</textarea>
      </label>
      <div class="form-actions">
        <button class="btn-ghost" id="j-cancel">Cancel</button>
        <button class="btn-primary" id="j-submit">Create job</button>
      </div>
    </div>
  `);

  const typeFields = document.getElementById("j-type-fields");
  const renderTypeFields = () => {
    const t = document.getElementById("j-type").value;
    if (t === "delayed") {
      typeFields.innerHTML = `<label>Delay (seconds)<input id="j-delay" type="number" value="10" min="0"></label>`;
    } else if (t === "scheduled") {
      typeFields.innerHTML = `<label>Run at (ISO 8601, UTC)<input id="j-runat" placeholder="2026-07-05T10:00:00Z"></label>`;
    } else if (t === "recurring") {
      typeFields.innerHTML = `
        <label>Name<input id="j-name" placeholder="e.g. nightly-report"></label>
        <label>Cron expression<input id="j-cron" placeholder="*/5 * * * *"></label>`;
    } else if (t === "batch") {
      typeFields.innerHTML = `<p class="subtle">For batch jobs, the Payload field below should be a JSON array of items, e.g. [{"task":"noop"},{"task":"noop"}]</p>`;
    } else {
      typeFields.innerHTML = "";
    }
  };
  document.getElementById("j-type").addEventListener("change", renderTypeFields);
  renderTypeFields();

  document.getElementById("j-cancel").onclick = closeModal;
  document.getElementById("j-submit").onclick = async () => {
    const queue_id = document.getElementById("j-queue").value;
    const type = document.getElementById("j-type").value;
    if (!queue_id) return toast("Create a queue first", "error");

    let payload;
    try { payload = JSON.parse(document.getElementById("j-payload").value || "{}"); }
    catch (e) { return toast("Payload must be valid JSON", "error"); }

    const body = { queue_id, type, payload };
    if (type === "delayed") body.delay_seconds = parseFloat(document.getElementById("j-delay").value || "0");
    if (type === "scheduled") body.run_at = document.getElementById("j-runat").value;
    if (type === "recurring") {
      body.name = document.getElementById("j-name").value || "recurring-job";
      body.cron_expression = document.getElementById("j-cron").value;
    }
    if (type === "batch") {
      if (!Array.isArray(payload)) return toast("Batch payload must be a JSON array", "error");
      body.items = payload;
      delete body.payload;
    }

    try {
      await Api.createJob(body);
      closeModal();
      toast("Job created", "success");
      renderJobsView();
    } catch (err) { toast(err.message, "error"); }
  };
}

// ============================================================================
// Workers view
// ============================================================================
async function renderWorkersView() {
  const [workersRes, metrics] = await Promise.all([Api.listWorkers(), Api.workerMetrics()]);
  document.getElementById("worker-stats").innerHTML = `
    <div class="stat-card"><div class="num">${metrics.active_workers}</div><div class="label">Active</div></div>
    <div class="stat-card"><div class="num">${metrics.dead_workers}</div><div class="label">Dead</div></div>
    <div class="stat-card"><div class="num">${metrics.jobs_completed_last_hour}</div><div class="label">Completed / hour</div></div>
  `;

  const tbody = document.getElementById("workers-tbody");
  if (!workersRes.data.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-state">No workers have registered yet. Start one with <span class="mono">python worker/worker.py</span>.</td></tr>`;
    return;
  }
  tbody.innerHTML = workersRes.data.map(w => `
    <tr>
      <td>${escapeHtml(w.hostname)}</td>
      <td class="mono">${w.pid ?? "—"}</td>
      <td><span class="status-pill"><i class="dot dot-${w.status === "active" ? "completed" : "dead"}"></i>${w.status}</span></td>
      <td class="mono">${w.concurrency}</td>
      <td class="mono">${w.active_job_count}</td>
      <td class="mono">${timeAgo(w.last_heartbeat_at)}</td>
    </tr>
  `).join("");
}

// ============================================================================
// Dead letter queue view
// ============================================================================
async function renderDlqView() {
  await ensureQueueSelected("dlq-queue-select");
  const queueId = document.getElementById("dlq-queue-select").value;
  const tbody = document.getElementById("dlq-tbody");
  if (!queueId) {
    tbody.innerHTML = `<tr><td colspan="5" class="empty-state">Create a queue first.</td></tr>`;
    return;
  }
  const res = await Api.listDeadLetter(queueId);
  if (!res.data.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="empty-state">Nothing dead-lettered here. Good sign.</td></tr>`;
    return;
  }
  tbody.innerHTML = res.data.map(d => `
    <tr>
      <td class="mono">${d.job_id.slice(0, 8)}</td>
      <td>${escapeHtml((d.error_message || "").slice(0, 80))}</td>
      <td class="mono">${d.attempt_count}</td>
      <td class="mono">${timeAgo(d.failed_at)}</td>
      <td><button class="btn-ghost btn-small" data-id="${d.job_id}">Retry</button></td>
    </tr>
  `).join("");
  tbody.querySelectorAll("button[data-id]").forEach(btn => {
    btn.addEventListener("click", async () => {
      try {
        await Api.retryJob(btn.dataset.id);
        toast("Job re-queued", "success");
        renderDlqView();
      } catch (err) { toast(err.message, "error"); }
    });
  });
}

// ============================================================================
// Pulse strip (signature element) -- ticks are pushed live from the
// WebSocket connection (see connectRealtime below) instead of being
// inferred from periodic polling, so they appear the instant a job
// finishes rather than up to 4s later.
// ============================================================================
function renderPulseStrip() {
  const strip = document.getElementById("pulse-strip");
  const maxTicks = Math.max(20, Math.floor(strip.clientWidth / 8));
  const visible = State.pulseHistory.slice(-maxTicks);
  strip.innerHTML = visible.map(tick => {
    const color = { completed: "var(--st-completed)", failed: "var(--st-failed)", dead: "var(--st-dead)" }[tick.kind];
    const height = { completed: 18, failed: 26, dead: 34 }[tick.kind];
    return `<div class="pulse-tick" style="height:${height}px;background:${color}"></div>`;
  }).join("") || `<span class="subtle" style="padding-left:4px">Waiting for job activity…</span>`;

  const recentCount = State.pulseHistory.filter(t => Date.now() - t.at < 60000).length;
  document.getElementById("pulse-rate").textContent = `${recentCount} jobs/min`;
}

function pushPulseTick(kind) {
  State.pulseHistory.push({ kind, at: Date.now() });
  renderPulseStrip();
}

// ============================================================================
// Realtime (WebSocket) connection
// ============================================================================
let _socket = null;
let _rerenderDebounceTimer = null;

function getSocketBase() {
  return API_BASE.replace(/\/api$/, "");
}

function connectRealtime() {
  if (_socket) return;
  // Let Socket.IO negotiate its own transport (long-polling first, then
  // upgrading to a real WebSocket if the server supports it). Forcing
  // "websocket" as the first transport skips that negotiation and fails
  // outright against some WSGI dev servers.
  _socket = io(getSocketBase());
  window._socket = _socket; // exposed for debugging in devtools; app code uses the closure variable above

  _socket.on("connect", () => setRealtimeStatus(true));
  _socket.on("disconnect", () => setRealtimeStatus(false));
  _socket.on("connect_error", () => setRealtimeStatus(false));

  _socket.on("job_update", handleJobUpdate);
  _socket.on("worker_update", handleWorkerUpdate);
}

function setRealtimeStatus(connected) {
  const el = document.getElementById("realtime-status");
  const label = document.getElementById("realtime-label");
  if (!el || !label) return;
  el.classList.toggle("offline", !connected);
  label.textContent = connected ? "live" : "reconnecting…";
}

function handleJobUpdate(payload) {
  // Ignore events for other projects (e.g. a shared demo server) so the
  // pulse strip only reflects what the person is currently looking at.
  if (payload.project_id && State.currentProjectId && payload.project_id !== State.currentProjectId) return;

  const tickKind = { completed: "completed", failed: "failed", dead_letter: "dead" }[payload.status];
  if (tickKind) pushPulseTick(tickKind);

  // Any job_update (queued, claimed, running, etc.) means the Job explorer,
  // Overview, or Queues view is now stale -- refresh it, debounced so a
  // burst of events (e.g. a 50-job batch completing) doesn't hammer the
  // DOM with dozens of re-renders in the same second.
  debouncedRerender();
}

function handleWorkerUpdate(payload) {
  debouncedRerender();
}

function debouncedRerender() {
  if (!document.getElementById("modal-backdrop").classList.contains("hidden")) return; // don't yank state under an open modal
  clearTimeout(_rerenderDebounceTimer);
  _rerenderDebounceTimer = setTimeout(renderCurrentView, 250);
}

// ============================================================================
// Reconciliation polling -- the WebSocket carries live updates, but this
// longer-interval poll is a safety net in case an event was missed (e.g.
// a brief disconnect) or the tab was backgrounded and throttled.
// ============================================================================
function startPolling() {
  setInterval(() => {
    if (!State.currentProjectId) return;
    if (!document.getElementById("modal-backdrop").classList.contains("hidden")) return;
    renderCurrentView();
  }, 20000);
}

// ============================================================================
// Modal / toast helpers
// ============================================================================
function openModal(html) {
  document.getElementById("modal-content").innerHTML = html;
  document.getElementById("modal-backdrop").classList.remove("hidden");
}
function closeModal() {
  document.getElementById("modal-backdrop").classList.add("hidden");
}
function toast(message, kind) {
  const el = document.getElementById("toast");
  el.textContent = message;
  el.className = "toast" + (kind ? " " + kind : "");
  el.classList.remove("hidden");
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.add("hidden"), 3500);
}

// ============================================================================
// Small utils
// ============================================================================
function escapeHtml(str) {
  return String(str).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function timeAgo(iso) {
  if (!iso) return "—";
  const diff = (Date.now() - new Date(iso).getTime()) / 1000;
  if (diff < 60) return Math.floor(diff) + "s ago";
  if (diff < 3600) return Math.floor(diff / 60) + "m ago";
  if (diff < 86400) return Math.floor(diff / 3600) + "h ago";
  return Math.floor(diff / 86400) + "d ago";
}
