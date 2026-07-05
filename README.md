# Dispatch — A Job Scheduling & Execution Platform

Dispatch is a self-hosted system for running background work reliably: submit a job, and it gets picked up, executed, retried on failure, and tracked from start to finish — with a live dashboard showing exactly what's happening at any moment.

Built as a hands-on exploration of the problems real task queues have to solve: how do you guarantee a job only runs once even with multiple workers pulling from the same queue? How do you recover from a failure without losing the job? How do you know what's stuck versus what's just slow?

## What it does

- **Five ways to schedule work**: fire-and-forget, delayed-by-N-seconds, run-at-a-specific-time, cron-style recurring, or bulk batch submission
- **Never double-runs a job**, even with several worker processes pulling from the same queue at once — enforced at the database level, not with application-side locks
- **Retries intelligently**: fixed delay, linear backoff, or exponential backoff — configurable per queue
- **Quarantines permanent failures** into a dead letter queue instead of retrying forever, with a one-click path to retry once the underlying issue is fixed
- **Shows you everything live** — job status, worker health, throughput — pushed to the browser over WebSocket the instant something changes, not on a refresh timer
- **Locks down who can do what** — team members can submit and manage jobs, but only admins can reconfigure queues or rotate API credentials
- **Protects itself from abuse** — rate limits on auth and job submission endpoints

## Under the hood

| Layer | Choice | Why |
|---|---|---|
| API | Flask | Simple, explicit, easy to reason about |
| Database | PostgreSQL | `SELECT ... FOR UPDATE SKIP LOCKED` gives correct concurrent job claiming for free |
| Cache/pub-sub | Redis | Wakes workers faster than polling, relays live events to the dashboard |
| Real-time | Flask-SocketIO | Pushes state changes to connected browsers |
| Frontend | Plain HTML/CSS/JS | No build step — open a folder, serve it, done |

Four processes run independently and talk only through Postgres and Redis: the API, a pool of workers, a single scheduler (for cron expansion), and the dashboard. Kill any one of them and the others keep working — that's the point.

## Try it yourself

```bash
docker compose up -d              # Postgres + Redis
cd backend && pip install -r requirements.txt
cp .env.example .env && python seed.py && python run.py
```

Then, in separate terminals: `python worker/worker.py`, `python worker/scheduler.py`, and `python -m http.server 8080` inside `frontend/`.

Full setup walkthrough, architecture notes, and API reference live in `docs/`.

## What's tested

31 automated tests, including one that specifically hammers the claiming logic with 40 concurrent attempts against 20 jobs to prove no job is ever claimed twice — the single most important correctness guarantee this whole system depends on.

## Honest scope

Built to demonstrate the core mechanics well rather than cover every possible feature. Not implemented: cross-job dependencies, queue sharding, AI-assisted failure diagnosis. Design trade-offs for everything that *is* built are written up in `docs/DESIGN_DECISIONS.md`.
