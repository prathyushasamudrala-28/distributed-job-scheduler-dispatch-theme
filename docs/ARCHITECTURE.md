# Architecture

## Components

```
                         ┌─────────────────────┐
                         │   Dashboard (SPA)    │
                         │  plain HTML/CSS/JS   │
                         └──────────┬───────────┘
                          REST (JWT) │  ▲ WebSocket (Socket.IO)
                                    ▼  │ job_update / worker_update
                         ┌─────────────────────┐
                         │     Flask API        │
                         │  runs the Socket.IO   │
                         │  server browsers      │
                         │  connect to           │
                         └──────────┬───────────┘
                                    │ SQLAlchemy
                                    ▼
                         ┌─────────────────────┐
              ┌──────────┤     PostgreSQL       ├──────────┐
              │          └─────────────────────┘          │
              │ SELECT...FOR UPDATE SKIP LOCKED             │ same DB,
              │ (atomic claim)                              │ read-only-ish
              ▼                                             ▼
   ┌─────────────────────┐                       ┌─────────────────────┐
   │   Worker process(es) │                       │  Scheduler process   │
   │   worker/worker.py   │                       │  worker/scheduler.py │
   │   - poll queues       │                       │  - materialize        │
   │   - claim jobs        │                       │    recurring jobs     │
   │   - execute (thread   │                       │    from cron defs    │
   │     pool)             │                       │  - single instance   │
   │   - retry / DLQ        │                       └──────────┬──────────┘
   │   - heartbeat          │                                  │
   └──────────┬───────────┘                                  │ emit_event()
              │ emit_event()                                  │ (RedisManager,
              │ (RedisManager,                                │  write-only)
              │  write-only)                                  │
              ▼                                                ▼
   ┌─────────────────────────────────────────────────────────────┐
   │                          Redis                                │
   │   - "flask-socketio" channel: relays job_update/worker_update  │
   │     from worker & scheduler processes to the API's Socket.IO   │
   │     server, which broadcasts them to connected browsers        │
   │   - "job_queue_events" channel: wakes workers faster than      │
   │     pure polling when a new job is submitted                   │
   │   - Flask-Limiter storage backend                              │
   └─────────────────────────────────────────────────────────────┘
```

Postgres is the **single source of truth** for all job state. Redis is
used for pub/sub (both the worker wake-up hint and the Socket.IO relay
described above) and rate-limit counters -- if Redis is down, job
processing keeps working correctly via polling, and the dashboard falls
back to its 20-second reconciliation poll instead of instant push
updates. This is an intentional simplification: it avoids a split-brain
where Redis and Postgres disagree about job state, and it means a
transient cache outage degrades UX, not correctness.

## Why a separate Worker and Scheduler process

- **Workers** scale horizontally. Run N of them; they never step on each
  other because job claiming is atomic at the database level.
- **Scheduler** materializes recurring job *definitions* into concrete
  `Job` rows. It should run as a single instance (or use its own locking)
  since double-materializing a cron tick would create duplicate jobs.
  Delayed/scheduled one-off jobs don't need the scheduler at all — the
  worker's claim query already filters on `run_at <= now()`.

## Atomic job claiming (the core reliability mechanism)

```sql
SELECT * FROM jobs
WHERE queue_id IN (:eligible_queues)
  AND status IN ('queued', 'scheduled')
  AND (run_at IS NULL OR run_at <= now())
ORDER BY priority DESC, created_at ASC
FOR UPDATE SKIP LOCKED
LIMIT 1;
```

`FOR UPDATE` locks the candidate row for the duration of the transaction.
`SKIP LOCKED` tells Postgres: if another worker's transaction already has
a row locked, don't wait for it — just skip past it and consider the next
one. This turns "read the best job, then update it" from a race condition
(two workers could both read the same row before either writes) into a
safe, lock-based hand-off. No external lock manager or distributed lock is
needed; Postgres's own MVCC does the job.

Each worker process further limits itself to `WORKER_CONCURRENCY` jobs at
once via a thread pool, and the claim query also respects each queue's
`concurrency_limit` by counting currently CLAIMED/RUNNING jobs before
selecting a new one.

## Job lifecycle

```
QUEUED / SCHEDULED  --(worker claims)-->  CLAIMED  --(worker starts)-->  RUNNING
                                                                            │
                                        ┌───────────────────────────────────┤
                                        ▼                                   ▼
                                   COMPLETED                             FAILED
                                                                            │
                                                            attempts < max? │ attempts >= max?
                                                                     │      │
                                                                     ▼      ▼
                                                          SCHEDULED(retry)  DEAD_LETTER
```

Retry delay is computed by the queue's `RetryPolicy` (fixed / linear /
exponential backoff, capped at `max_delay_seconds`). Once a job exhausts
`max_retries`, it moves to `DEAD_LETTER` and a `DeadLetterEntry` row is
created carrying the payload and last error for manual inspection/retry.

## Idempotency

Job submission accepts an optional `idempotency_key`. If a non-terminal
job with the same key already exists in the queue, the API returns that
existing job instead of creating a duplicate — this protects against
double-submission from flaky client retries.

## Observability

Every attempt produces a `JobExecution` row (status, duration, error,
result) and structured `JobLog` entries. The dashboard's job detail view
renders both, so a failure can be diagnosed without touching a terminal.

## Real-time updates

The dashboard connects to the API over both REST and WebSocket
(Socket.IO). Every job or worker state change is pushed to connected
browsers within milliseconds via `emit_event()` (see
`app/utils/realtime.py`), with a 20-second polling cycle as a fallback
in case an event is missed. See DESIGN_DECISIONS.md section 9 for how
this works across three separate OS processes (API, worker, scheduler)
even though only the API process runs an actual Socket.IO server.
