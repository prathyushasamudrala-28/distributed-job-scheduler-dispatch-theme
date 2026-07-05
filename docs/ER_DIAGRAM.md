# Entity-Relationship Diagram

```mermaid
erDiagram
    USERS ||--o{ ORGANIZATION_MEMBERS : "belongs to"
    ORGANIZATIONS ||--o{ ORGANIZATION_MEMBERS : "has"
    ORGANIZATIONS ||--o{ PROJECTS : "owns"
    PROJECTS ||--o{ QUEUES : "contains"
    PROJECTS ||--o{ RETRY_POLICIES : "defines"
    RETRY_POLICIES ||--o{ QUEUES : "applied to"
    QUEUES ||--o{ JOBS : "holds"
    QUEUES ||--o{ SCHEDULED_JOBS : "has recurring defs"
    SCHEDULED_JOBS ||--o{ JOBS : "materializes"
    JOBS ||--o{ JOB_EXECUTIONS : "attempts"
    JOBS ||--o{ JOB_LOGS : "logs"
    JOBS ||--o| DEAD_LETTER_QUEUE : "may end in"
    WORKERS ||--o{ JOB_EXECUTIONS : "performs"
    WORKERS ||--o{ WORKER_HEARTBEATS : "sends"
    WORKERS ||--o{ JOBS : "currently claims"

    USERS {
        uuid id PK
        string email UK
        string password_hash
        string name
        timestamp created_at
    }
    ORGANIZATIONS {
        uuid id PK
        string name
        uuid owner_id FK
        timestamp created_at
    }
    ORGANIZATION_MEMBERS {
        uuid id PK
        uuid org_id FK
        uuid user_id FK
        enum role
    }
    PROJECTS {
        uuid id PK
        uuid org_id FK
        string name
        string api_key UK
    }
    RETRY_POLICIES {
        uuid id PK
        uuid project_id FK
        string name
        enum strategy
        int base_delay_seconds
        int max_delay_seconds
        int max_retries
    }
    QUEUES {
        uuid id PK
        uuid project_id FK
        string name
        int priority
        int concurrency_limit
        bool is_paused
        uuid retry_policy_id FK
    }
    JOBS {
        uuid id PK
        uuid queue_id FK
        enum type
        enum status
        jsonb payload
        int priority
        timestamp run_at
        uuid scheduled_job_id FK
        uuid batch_id
        string idempotency_key
        int attempt_count
        int max_retries
        uuid claimed_by FK
        timestamp claimed_at
        timestamp completed_at
    }
    JOB_EXECUTIONS {
        uuid id PK
        uuid job_id FK
        uuid worker_id FK
        int attempt_number
        enum status
        timestamp started_at
        timestamp finished_at
        int duration_ms
        text error_message
        jsonb result
    }
    JOB_LOGS {
        uuid id PK
        uuid job_id FK
        uuid execution_id FK
        enum level
        text message
        timestamp timestamp
    }
    SCHEDULED_JOBS {
        uuid id PK
        uuid queue_id FK
        string name
        string cron_expression
        jsonb payload_template
        bool is_active
        timestamp next_run_at
        timestamp last_run_at
    }
    DEAD_LETTER_QUEUE {
        uuid id PK
        uuid job_id FK
        uuid queue_id FK
        jsonb payload
        text error_message
        int attempt_count
        timestamp failed_at
    }
    WORKERS {
        uuid id PK
        string hostname
        int pid
        enum status
        int concurrency
        int active_job_count
        jsonb capabilities
        timestamp last_heartbeat_at
    }
    WORKER_HEARTBEATS {
        uuid id PK
        uuid worker_id FK
        timestamp timestamp
        int active_job_count
    }
```

## Key design decisions

- **UUID primary keys everywhere** — safe to generate client-side or
  across distributed workers without coordination, and don't leak
  sequential-ID information about total job volume.
- **`jobs.status` is a single source of truth for current state**, while
  `job_executions` is an immutable append-only audit log of every attempt.
  This separation means you can always answer "what's happening right
  now" (jobs table) and "what happened historically" (executions table)
  without either query interfering with the other.
- **Cascading deletes** run from Organization → Project → Queue → Job →
  (Executions, Logs, DeadLetterEntry). Deleting a project cleans up
  everything beneath it; deleting a Worker sets `jobs.claimed_by` and
  `job_executions.worker_id` to NULL rather than cascading, since job
  history should outlive the worker that happened to run it.
- **The critical index** is the composite
  `(queue_id, status, priority, run_at)` on `jobs` — it's exactly the
  shape of the worker's claim query, so claiming stays fast as the table
  grows into millions of rows instead of degrading into a sequential scan.
- **Retry policy is decoupled from the job** — it lives on the Queue (with
  optional per-job `max_retries` override), so operators can tune backoff
  behavior for a whole pipeline without touching individual jobs.
