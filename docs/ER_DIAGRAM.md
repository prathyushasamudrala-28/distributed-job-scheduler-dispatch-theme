# Data Model

Rather than list every table top to bottom, here's the schema organized around the four questions it has to answer.

## Question 1: Who is allowed to do what?

```mermaid
erDiagram
    USERS ||--o{ ORGANIZATION_MEMBERS : "belongs to"
    ORGANIZATIONS ||--o{ ORGANIZATION_MEMBERS : "has"
    ORGANIZATIONS ||--o{ PROJECTS : "owns"
    PROJECTS ||--o{ RETRY_POLICIES : "defines"

    USERS {
        uuid id PK
        string email UK
        string password_hash
        string name
    }
    ORGANIZATIONS {
        uuid id PK
        string name
        uuid owner_id FK
    }
    ORGANIZATION_MEMBERS {
        uuid id PK
        uuid org_id FK
        uuid user_id FK
        enum role "owner / admin / member"
    }
    PROJECTS {
        uuid id PK
        uuid org_id FK
        string name
        string api_key UK
    }
```

A user belongs to organizations through a membership row carrying a role. That role is what every permission check in the API resolves against — member, admin, or owner, ranked in that order. Projects belong to organizations, not users directly, so ownership transfers cleanly if someone leaves.

## Question 2: Where does work wait, and how is it configured?

```mermaid
erDiagram
    PROJECTS ||--o{ QUEUES : "contains"
    RETRY_POLICIES ||--o{ QUEUES : "applied to"
    QUEUES ||--o{ SCHEDULED_JOBS : "recurring defs"

    QUEUES {
        uuid id PK
        string name
        int priority
        int concurrency_limit
        bool is_paused
        uuid retry_policy_id FK
    }
    RETRY_POLICIES {
        uuid id PK
        enum strategy "fixed / linear / exponential"
        int base_delay_seconds
        int max_delay_seconds
        int max_retries
    }
    SCHEDULED_JOBS {
        uuid id PK
        string cron_expression
        jsonb payload_template
        timestamp next_run_at
    }
```

A queue is a named pipeline with a priority and a concurrency ceiling. Its retry behavior is a separate, reusable object — change the policy once and every queue pointing at it inherits the new behavior immediately.

## Question 3: What actually happened to a given piece of work?

```mermaid
erDiagram
    QUEUES ||--o{ JOBS : "holds"
    JOBS ||--o{ JOB_EXECUTIONS : "attempts"
    JOBS ||--o{ JOB_LOGS : "logs"
    JOBS ||--o| DEAD_LETTER_QUEUE : "may end in"

    JOBS {
        uuid id PK
        enum type "immediate/delayed/scheduled/recurring/batch"
        enum status
        jsonb payload
        int attempt_count
        timestamp run_at
    }
    JOB_EXECUTIONS {
        uuid id PK
        uuid job_id FK
        int attempt_number
        enum status
        int duration_ms
        text error_message
    }
    JOB_LOGS {
        uuid id PK
        uuid job_id FK
        enum level
        text message
    }
    DEAD_LETTER_QUEUE {
        uuid id PK
        uuid job_id FK
        text error_message
        int attempt_count
    }
```

This is the deliberate split: `jobs.status` is *current* truth (what's happening right now), while `job_executions` is an append-only *historical* record (what happened on every attempt, ever). A job can be retried five times and its current status stays a single clean value, while all five attempts remain individually inspectable.

## Question 4: Who's doing the work, and are they still alive?

```mermaid
erDiagram
    WORKERS ||--o{ JOB_EXECUTIONS : "performs"
    WORKERS ||--o{ WORKER_HEARTBEATS : "sends"
    WORKERS ||--o{ JOBS : "currently holds"

    WORKERS {
        uuid id PK
        string hostname
        enum status "active / idle / dead"
        int concurrency
        timestamp last_heartbeat_at
    }
    WORKER_HEARTBEATS {
        uuid id PK
        uuid worker_id FK
        timestamp timestamp
        int active_job_count
    }
```

A worker not heard from in 30 seconds gets marked dead automatically — this is how the dashboard can show accurate worker health without anyone manually flipping a switch.

## The index that matters most

One composite index, on `jobs(queue_id, status, priority, run_at)`, is doing the heavy lifting for the entire system's performance. It's shaped to match the worker's claim query exactly, so as the jobs table grows into millions of rows, claiming a job stays a fast index lookup instead of degrading into a full scan.