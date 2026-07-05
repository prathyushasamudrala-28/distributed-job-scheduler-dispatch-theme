# System Architecture

## The problem this solves

Background job processing sounds simple until multiple workers exist. Then you hit the real question: how do two workers pull from the same queue without ever grabbing the same job twice? This document explains the architecture built to answer that, plus everything around it.

## Process map

```mermaid
flowchart TB
    Browser["Browser Dashboard"]
    API["Flask API<br/>+ Socket.IO server"]
    DB[("PostgreSQL<br/>source of truth")]
    Cache[("Redis<br/>pub/sub + rate limits")]
    W1["Worker #1"]
    W2["Worker #2...N"]
    Sched["Scheduler<br/>(single instance)"]

    Browser <-->|REST + WebSocket| API
    API <-->|reads/writes| DB
    W1 <-->|claims jobs| DB
    W2 <-->|claims jobs| DB
    Sched -->|materializes cron jobs| DB
    W1 -->|publish events| Cache
    Sched -->|publish events| Cache
    Cache -->|relay| API
```

Five independent things run at once: the API, any number of workers, one scheduler, Postgres, and Redis. None of them share memory — everything passes through the database or the cache layer.

## Why Postgres owns job state, not Redis

It would be faster to build the queue itself in Redis. It was deliberately not done that way. The reasoning: if job state lives in Redis and job history lives in Postgres, a crash between the two writes leaves them disagreeing, and now you're debugging a lie. Keeping Postgres as the *only* place job state exists means there's exactly one place to look when something's wrong, and no way for the queue and the audit trail to drift apart.

Redis still matters — it just isn't authoritative. It carries two jobs:
1. A "wake up, new work" signal so workers don't sit idle until their next poll tick
2. Live event relay for the dashboard's WebSocket connection

If Redis disappears entirely, the system doesn't break — workers fall back to pure polling, and the dashboard falls back to periodic refresh. Losing Redis costs you latency, not correctness.

## The claim query, annotated

```sql
SELECT * FROM jobs
WHERE queue_id IN (:eligible_queues)
  AND status IN ('queued', 'scheduled')
  AND (run_at IS NULL OR run_at <= now())
ORDER BY priority DESC, created_at ASC
FOR UPDATE SKIP LOCKED
LIMIT 1;
```

Read this as two instructions stacked together. `FOR UPDATE` says: whichever row this query picks, lock it — nobody else touches it until my transaction ends. `SKIP LOCKED` says: if a row I'd otherwise pick is already locked by someone else, don't wait around, just move to the next candidate. Put together, ten workers can run this exact query at the exact same millisecond and each one walks away with a *different* job, with zero coordination between them and zero risk of a duplicate.

## Lifecycle, as a state machine
┌──────────┐
    │  QUEUED  │◄────────────┐
    │SCHEDULED │              │ retry (backoff elapsed)
    └────┬─────┘              │
         │ worker claims      │
         ▼                    │
    ┌──────────┐         ┌────┴─────┐
    │ CLAIMED  │────────►│  FAILED  │
    └────┬─────┘         └────┬─────┘
         │ execution starts   │ retries exhausted
         ▼                    ▼
    ┌──────────┐        ┌──────────────┐
    │ RUNNING  │───────►│ DEAD_LETTER  │
    └────┬─────┘  fail  └──────────────┘
         │ success
         ▼
    ┌──────────┐
    │COMPLETED │
    └──────────┘
    Each pass through FAILED consults the queue's `RetryPolicy` to compute how long to wait before the job becomes claimable again — fixed, linear, or exponential, capped at a configurable ceiling.

## Real-time delivery path

The dashboard doesn't poll for updates as its primary mechanism anymore — it holds a WebSocket connection. The tricky part: workers and the scheduler are separate OS processes that never open a socket to the browser directly. Instead they publish onto a Redis channel (`flask-socketio`) using `python-socketio`'s write-only Redis manager, and the API process — which *does* run the actual Socket.IO server — picks that up and forwards it to every connected browser. Three unrelated processes end up pushing to the same set of browser tabs without any of them knowing the others exist.

## Observability

Two tables exist purely so failures are diagnosable after the fact: `job_executions` (one row per attempt — status, duration, error, result) and `job_logs` (structured, timestamped, human-readable trace). Between the two, a failure at 3am is explainable from the dashboard without SSH-ing anywhere.