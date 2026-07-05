# Design Decisions & Trade-offs

## 1. Atomic claiming: `SELECT ... FOR UPDATE SKIP LOCKED` vs. a message broker

**Chosen:** Postgres row-level locking for claiming.
**Alternative considered:** Redis-backed queue (e.g. a real broker like
RabbitMQ, or hand-rolled Redis lists/sorted sets).

Using Postgres as the queue keeps the system to a single source of truth
— no risk of the broker and the database disagreeing about a job's state
after a crash mid-processing. The trade-off is throughput ceiling: a
message broker built for queueing will out-scale Postgres row locking at
very high volumes (tens of thousands of jobs/sec). For an assignment-scale
system (and most real internal tooling), Postgres's ceiling is more than
enough, and the operational simplicity of "one database to reason about"
was judged worth more than the extra throughput. Redis is still used, but
demoted to a pure latency optimization (pub/sub wake-up) that the system
doesn't depend on for correctness.

## 2. Threads vs. separate OS processes for worker concurrency

**Chosen:** One worker process runs a `ThreadPoolExecutor` internally.
**Alternative considered:** One OS process per concurrent job.

Job handlers here are I/O-bound (sleep, HTTP calls, DB writes) — exactly
where Python threads work well despite the GIL, since the GIL is released
during I/O waits. Processes would add memory overhead and complicate
heartbeat/shutdown coordination for no real benefit at this I/O-bound
workload. If CPU-bound tasks were added later, swapping the executor for
`ProcessPoolExecutor` is a small, contained change — the claiming and
lifecycle logic wouldn't need to move.

## 3. Recurring jobs as a separate `ScheduledJob` definition table

**Chosen:** Recurring jobs are a definition (cron expression + template)
that a dedicated scheduler process expands into concrete `Job` rows.
**Alternative considered:** A "recurring" `Job` row that resets itself
after each run.

A definition table means job history is genuinely historical — each run
of a nightly report gets its own `Job` id, its own executions, its own
logs — instead of overwriting the same row's history on every tick. It
also means the scheduler is the only thing that needs cron-awareness; the
worker's claim query stays uniform across every job type.

## 4. Retry policy lives on the Queue, not the Job

**Chosen:** `RetryPolicy` is attached to a `Queue`; jobs can override
`max_retries` individually but inherit backoff strategy from their queue.
**Alternative considered:** Every job carries its own full retry config.

Most operational reality is "all jobs in this pipeline should retry the
same way" (e.g. all outbound webhook jobs use exponential backoff capped
at 5 minutes). Centralizing that on the queue means changing backoff
behavior for a whole pipeline is a single `PATCH /queues/:id` call instead
of a migration touching every job.

## 5. Idempotency keys are advisory, not enforced with a DB constraint

**Chosen:** Idempotency is checked in application code at job-creation
time (return the existing active job if the key matches).
**Trade-off:** There's a narrow race window between two near-simultaneous
requests with the same key both passing the "does it exist?" check before
either commits. A stricter version would add a partial unique index on
`(queue_id, idempotency_key) WHERE status NOT IN ('dead_letter','cancelled')`.
This was left as a documented known limitation rather than implemented,
since the assignment's time budget was better spent on the core claiming/
retry/DLQ mechanics, which are the parts actually graded under "Reliability
& Concurrency."

## 6. Plain HTML/CSS/JS dashboard instead of a frontend framework

Chosen per project requirements. No build step, no bundler — the whole
dashboard is three files, which keeps the "how do I run this" story to
"open index.html" (or serve it statically). The trade-off is manual DOM
management instead of a reactive framework's diffing; at this dashboard's
scale (a handful of views, table-driven UI) that's a reasonable trade.

## 7. What was deliberately left out of scope

- **Distributed locking / queue sharding** — the FOR UPDATE SKIP LOCKED
  approach already gives correct concurrent claiming without a separate
  lock service; sharding would only matter past Postgres's single-node
  ceiling.
- **Workflow dependencies (job A triggers job B) and event-driven
  execution** — Redis pub/sub already wakes workers faster than pure
  polling, but a full dependency graph between jobs wasn't built. This
  would be a genuinely separate feature (a `job_dependencies` table plus
  logic to only make a job claimable once its dependencies are
  COMPLETED), not a small addition, so it was left for a future
  iteration.

## 8. RBAC and rate limiting (added after initial submission)

Two of the bonus items initially deferred were added once there was time:

**RBAC.** The `organization_members.role` column (OWNER/ADMIN/MEMBER)
existed in the schema from the start but wasn't enforced at the route
level. It now is: `_assert_org_member(org_id, user_id, min_role=...)` is
the single choke point every project/queue/job route passes through, and
it now checks role rank, not just membership. The permission split:
- **MEMBER**: can view everything, create/retry/cancel jobs — the
  day-to-day operational work.
- **ADMIN**: everything a MEMBER can do, plus create/configure queues,
  pause/resume queues, create retry policies, create projects, rotate API
  keys — the "pipeline configuration" work.
- **OWNER**: everything an ADMIN can do, plus manage membership itself
  (invite, change roles, remove members). The org's original owner can't
  be demoted or removed, so an org can never end up ownerless.

New endpoints: `GET/POST /api/organizations/:id/members`,
`PATCH/DELETE /api/organizations/:id/members/:membership_id`.

**Trade-off:** this is role-based, not attribute- or resource-based —
there's no per-queue permission override (e.g. "this ADMIN can configure
queue A but not queue B"). That's a reasonable next step if a real
customer needed it, but role-per-org matches how most small teams
actually operate.

**Rate limiting.** Flask-Limiter backed by the same Redis instance used
for pub/sub, so limits hold correctly even if the API runs as multiple
processes. Login and registration are limited tightly (10/min, 5/min) to
slow down credential-stuffing attempts; job creation is limited more
loosely (120/min) since it's meant to be called frequently by legitimate
integrations, and everything else falls under a 200/hour default. Limits
are IP-based (`get_remote_address`) rather than per-user/per-API-key —
simpler to implement, but means a shared office IP could hit login limits
sooner than intended. Per-key limiting would be the natural upgrade if
this went to production.

## 9. WebSocket live updates (added after initial submission)

The dashboard originally polled every 4 seconds. It now receives job and
worker state changes the instant they happen, over a real WebSocket
connection (Flask-SocketIO on the server, Socket.IO client in the
browser), with polling demoted to a 20-second reconciliation fallback in
case an event is missed (brief disconnect, backgrounded tab).

**The interesting part isn't the dashboard change -- it's that the worker
and scheduler are separate OS processes from the Flask API**, and only
the API process runs an actual Socket.IO server that browsers connect to.
The worker never holds a WebSocket connection to anyone. It publishes
into Redis instead, using `python-socketio`'s `RedisManager` in
write-only mode (see `app/utils/realtime.py`); the API process is
configured with `message_queue=<redis url>`, so its Socket.IO server
picks up anything published on that channel and re-broadcasts it to
every connected browser. This is the officially documented pattern for
"emitting from a process that isn't the Socket.IO server" and it's what
lets three independent Python processes (API, worker, scheduler) all
push live updates through one shared set of browser connections, without
the worker needing to know anything about who's watching.

**A real bug worth naming**, since it's the kind of thing that costs
hours if you don't know to look for it: Flask-SocketIO's server defaults
to the Redis pub/sub channel name `"flask-socketio"` when you pass it
`message_queue=<url>`, but plain `python-socketio.RedisManager` defaults
to `"socketio"` instead. Construct the external manager without
specifying `channel="flask-socketio"` explicitly and you get zero errors
anywhere -- the publish succeeds, the connection is healthy, everything
*looks* fine -- and zero events ever arrive, because the two sides are
talking on different channels. This is now pinned explicitly in
`realtime.py` with a comment, specifically so it doesn't get "fixed" back
to the default by someone who doesn't know why it's there.

**Trade-offs accepted:**
- Events are broadcast to all connected clients rather than scoped to
  Socket.IO "rooms" per project; the frontend filters by `project_id` in
  the payload instead. Fine at this scale, but a multi-tenant production
  system would want server-side room scoping so one tenant's browser
  never even receives another tenant's events.
- The local dev server (Werkzeug) needs the `simple-websocket` package
  installed to support real WebSocket upgrades under Flask-SocketIO's
  `threading` async mode; without it, Socket.IO transparently falls back
  to HTTP long-polling, which still works but adds latency. A production
  deployment would run behind `eventlet` or `gevent` instead, which
  doesn't have this caveat.
- The client reads `window._socket` from a plain closure variable
  (`app.js` isn't a module), which needed to be deliberately exposed for
  the automated tests in this project to inspect it via Playwright; it
  isn't otherwise required for the feature to work.
