# API Documentation

Base URL: `http://localhost:5000/api`

All endpoints except `/auth/register`, `/auth/login`, and the worker
registration/heartbeat endpoints require:

```
Authorization: Bearer <jwt>
```

Errors always have the shape:
```json
{ "error": { "code": "SOME_CODE", "message": "Human readable message" } }
```

Paginated list endpoints accept `?page=1&page_size=20` and return:
```json
{ "data": [...], "pagination": { "page": 1, "page_size": 20, "total": 42, "pages": 3 } }
```

Rate-limited endpoints return `429` with `{"error": {"code": "RATE_LIMITED", ...}}`
once their limit is exceeded (see per-endpoint limits below). Limits are
tracked per client IP and backed by Redis.

---

## Auth

| Method | Path | Body | Description |
|---|---|---|---|
| POST | `/auth/register` | `{email, password, name, organization_name}` | Creates a user + org, returns a JWT. Rate limited: 5/min |
| POST | `/auth/login` | `{email, password}` | Returns a JWT. Rate limited: 10/min |
| GET  | `/auth/me` | — | Current user + their organizations |

## Organizations & Roles

Every org member has a role: `member`, `admin`, or `owner` (ranked in
that order). Routes below are annotated with the minimum role required;
unannotated routes just require membership.

| Method | Path | Body | Min role | Description |
|---|---|---|---|---|
| GET | `/organizations/:org_id/members` | — | member | List members and their roles |
| POST | `/organizations/:org_id/members` | `{email, role}` | admin | Add an existing registered user to the org (only an owner can grant `owner`) |
| PATCH | `/organizations/:org_id/members/:membership_id` | `{role}` | owner | Change a member's role |
| DELETE | `/organizations/:org_id/members/:membership_id` | — | owner | Remove a member |

The organization's original owner can never be demoted or removed, so an
org can't end up without an owner.

## Projects

| Method | Path | Body | Min role | Description |
|---|---|---|---|---|
| POST | `/projects` | `{org_id, name}` | admin | Create a project (generates an API key) |
| GET  | `/projects` | — | member | List projects across your organizations |
| GET  | `/projects/:id` | — | member | Project detail, reveals full API key |
| POST | `/projects/:id/rotate-key` | — | admin | Rotates the project's API key |

## Retry Policies

| Method | Path | Body | Min role | Description |
|---|---|---|---|---|
| POST | `/retry-policies` | `{project_id, name, strategy, base_delay_seconds, max_delay_seconds, max_retries}` | admin | `strategy` ∈ fixed/linear/exponential |
| GET  | `/retry-policies?project_id=` | — | member | List policies for a project |

## Queues

| Method | Path | Body | Min role | Description |
|---|---|---|---|---|
| POST | `/queues` | `{project_id, name, priority, concurrency_limit, retry_policy_id}` | admin | Create a queue |
| GET  | `/queues?project_id=` | — | member | List queues |
| GET  | `/queues/:id` | — | member | Queue detail + live stats |
| PATCH| `/queues/:id` | any of `{name, priority, concurrency_limit, retry_policy_id}` | admin | Update config |
| POST | `/queues/:id/pause` | — | admin | Stop workers from claiming new jobs in this queue |
| POST | `/queues/:id/resume` | — | admin | Resume claiming |
| GET  | `/queues/:id/stats` | — | member | Job counts grouped by status |

## Jobs

Job operations only require membership (not admin) since they're
day-to-day operational work, not pipeline configuration.

| Method | Path | Body | Description |
|---|---|---|---|
| POST | `/jobs` | see below | Create a job (immediate/delayed/scheduled/recurring/batch). Rate limited: 120/min |
| GET  | `/jobs?queue_id=&status=&type=&batch_id=` | — | List/filter jobs |
| GET  | `/jobs/:id` | — | Job detail incl. executions + logs |
| POST | `/jobs/:id/retry` | — | Re-queue a FAILED or DEAD_LETTER job |
| POST | `/jobs/:id/cancel` | — | Cancel a non-running, non-terminal job |
| GET  | `/jobs/dead-letter/list?queue_id=` | — | List dead-lettered entries for a queue |

### Job creation payloads by type

**Immediate**
```json
{ "queue_id": "...", "type": "immediate", "payload": {"task": "noop"} }
```

**Delayed**
```json
{ "queue_id": "...", "type": "delayed", "delay_seconds": 30, "payload": {} }
```

**Scheduled**
```json
{ "queue_id": "...", "type": "scheduled", "run_at": "2026-08-01T09:00:00Z", "payload": {} }
```

**Recurring** (creates a `ScheduledJob` definition, not a single Job)
```json
{ "queue_id": "...", "type": "recurring", "name": "nightly-report",
  "cron_expression": "0 2 * * *", "payload": {} }
```

**Batch** (creates many sibling jobs sharing a `batch_id`)
```json
{ "queue_id": "...", "type": "batch",
  "items": [{"task": "noop"}, {"task": "noop"}] }
```

Optional fields on any single-job type: `priority` (int), `max_retries`
(int, overrides the queue's retry policy), `idempotency_key` (string —
returns the existing job instead of creating a duplicate if one with the
same key is still active).

## Workers

| Method | Path | Body | Description |
|---|---|---|---|
| POST | `/workers/register` | `{hostname, pid, concurrency, capabilities}` | Called by a worker process on startup |
| POST | `/workers/:id/heartbeat` | `{active_job_count}` | Keeps the worker marked ACTIVE |
| POST | `/workers/:id/shutdown` | — | Marks a worker DEAD on graceful exit |
| GET  | `/workers` | — | List workers (auto-marks stale ones DEAD) |
| GET  | `/workers/metrics` | — | Aggregate worker + throughput metrics |

## WebSocket events

The API also runs a Socket.IO server on the same host/port. Connect with
the Socket.IO client (no auth handshake required for read-only event
subscription; the events themselves don't include sensitive data beyond
what an authenticated dashboard would already be showing).

| Event | Payload | Emitted when |
|---|---|---|
| `job_update` | `{job_id, queue_id, project_id, status, type, attempt_count}` | A job is created, claimed, starts running, completes, fails, retries, or is dead-lettered |
| `worker_update` | `{worker_id, hostname, status, active_job_count}` | A worker registers, sends a heartbeat, goes stale, or shuts down |

Events are broadcast to every connected client rather than scoped per
project — filter on `project_id` client-side if you only care about one
project (see `frontend/js/app.js`'s `handleJobUpdate`).

## Built-in demo tasks

The worker's job handler dispatches on `payload.task`:

| Task | Behavior |
|---|---|
| `noop` | Always succeeds immediately |
| `simulate_work` | Sleeps `payload.duration_seconds` (default 1) |
| `flaky` | Fails with probability `payload.failure_rate` (default 0.5) — good for demoing retries |
| `always_fail` | Always raises — good for demoing the Dead Letter Queue |
| `http_webhook` | GETs `payload.url` and returns the status code |

See `backend/worker/handlers.py` to register real task logic.
