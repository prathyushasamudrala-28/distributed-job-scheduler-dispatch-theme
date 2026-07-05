// Thin fetch wrapper around the Flask backend. Keeps auth token handling,
// error unwrapping, and base URL in one place.

const API_BASE = (window.location.hostname === "localhost" || window.location.hostname === "127.0.0.1")
  ? "http://localhost:5000/api"
  : "/api";

const Api = {
  token: localStorage.getItem("scheduler_token") || null,

  setToken(token) {
    this.token = token;
    if (token) localStorage.setItem("scheduler_token", token);
    else localStorage.removeItem("scheduler_token");
  },

  async request(method, path, body) {
    const headers = { "Content-Type": "application/json" };
    if (this.token) headers["Authorization"] = "Bearer " + this.token;

    const res = await fetch(API_BASE + path, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });

    let data = null;
    try { data = await res.json(); } catch (_) { /* empty body */ }

    if (!res.ok) {
      const message = (data && data.error && data.error.message) || `Request failed (${res.status})`;
      const err = new Error(message);
      err.status = res.status;
      err.code = data && data.error && data.error.code;
      throw err;
    }
    return data;
  },

  get(path) { return this.request("GET", path); },
  post(path, body) { return this.request("POST", path, body || {}); },
  patch(path, body) { return this.request("PATCH", path, body || {}); },

  // ---- auth ----
  login(email, password) { return this.post("/auth/login", { email, password }); },
  register(payload) { return this.post("/auth/register", payload); },
  me() { return this.get("/auth/me"); },

  // ---- projects ----
  listProjects() { return this.get("/projects"); },

  // ---- queues ----
  listQueues(projectId) { return this.get(`/queues?project_id=${projectId}&page_size=100`); },
  getQueue(id) { return this.get(`/queues/${id}`); },
  createQueue(payload) { return this.post("/queues", payload); },
  pauseQueue(id) { return this.post(`/queues/${id}/pause`); },
  resumeQueue(id) { return this.post(`/queues/${id}/resume`); },

  // ---- retry policies ----
  listRetryPolicies(projectId) { return this.get(`/retry-policies?project_id=${projectId}&page_size=100`); },
  createRetryPolicy(payload) { return this.post("/retry-policies", payload); },

  // ---- jobs ----
  listJobs(params) {
    const qs = new URLSearchParams(params).toString();
    return this.get(`/jobs?${qs}`);
  },
  getJob(id) { return this.get(`/jobs/${id}`); },
  createJob(payload) { return this.post("/jobs", payload); },
  retryJob(id) { return this.post(`/jobs/${id}/retry`); },
  cancelJob(id) { return this.post(`/jobs/${id}/cancel`); },
  listDeadLetter(queueId) { return this.get(`/jobs/dead-letter/list?queue_id=${queueId}&page_size=100`); },

  // ---- workers ----
  listWorkers() { return this.get("/workers?page_size=100"); },
  workerMetrics() { return this.get("/workers/metrics"); },
};
