# Distributed Job Scheduler

A production-inspired job scheduling platform: submit immediate, delayed,
scheduled, recurring, or batch jobs to queues, and a pool of workers
claims and executes them with atomic claiming, configurable retry/backoff,
and a Dead Letter Queue for permanent failures.

**Stack:** Flask + PostgreSQL + Redis (backend/workers), plain HTML/CSS/JS
(dashboard).

## Project layout

```
backend/
  app/            Flask API (auth, projects, queues, jobs, workers)
  worker/         worker.py (job execution) + scheduler.py (cron expansion)
  tests/          pytest suite (API, retry math, concurrency proof)
  seed.py         creates demo user/org/project/queues
  run.py          Flask entrypoint
frontend/
  index.html, css/, js/     the dashboard (no build step -- just static files)
docs/
  ARCHITECTURE.md, ER_DIAGRAM.md, API_DOCS.md, DESIGN_DECISIONS.md
docker-compose.yml   Postgres + Redis for local dev
```

## 1. Start Postgres + Redis

```bash
docker compose up -d
```

(No Docker? Install Postgres 16 and Redis locally and update `backend/.env`
to match your connection details.)

## 2. Backend setup

```bash
cd backend
python -m venv venv && source venv/bin/activate    # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
python seed.py          # creates tables + a demo login
python run.py           # starts the API on http://localhost:5000
```

Demo login printed by `seed.py`: `demo@scheduler.dev` / `password123`

## 3. Start a worker (separate terminal)

```bash
cd backend
source venv/bin/activate
python worker/worker.py
```

Run this command multiple times in separate terminals to see horizontal
scaling — jobs are still claimed exactly once no matter how many workers
are polling.

## 4. Start the scheduler (separate terminal, only one instance)

```bash
cd backend
source venv/bin/activate
python worker/scheduler.py
```

This materializes recurring (cron) job definitions into real jobs. Skip
it if you're not using recurring jobs.

## 5. Open the dashboard

```bash
cd frontend
python -m http.server 8080
```

Visit `http://localhost:8080` and log in with the demo account (or
register a new one).

The dashboard connects to the API over a WebSocket as well as REST --
look for the small **live** indicator next to the pulse strip at the top.
Job and worker updates from step 3/4's processes appear within
milliseconds, no page refresh needed. The Socket.IO client library is
vendored locally (`frontend/js/vendor/socket.io.min.js`), so this works
even with no internet access.

## Trying it out

From the dashboard's **Job explorer**, click **+ New job** and try:

- **Immediate**, payload `{"task": "noop"}` — completes instantly.
- **Immediate**, payload `{"task": "flaky", "failure_rate": 0.7}` — watch
  it retry with backoff in the job detail view.
- **Immediate**, payload `{"task": "always_fail"}` with a low
  `max_retries` — watch it land in the **Dead letter queue** tab, then
  retry it from there.
- **Delayed**, 30 seconds — watch it sit as `scheduled` until the timer
  elapses.
- **Recurring**, cron `*/2 * * * *` — the scheduler process materializes a
  new job every 2 minutes.
- **Batch** — payload becomes a JSON array; creates several sibling jobs
  under one `batch_id`.

## Running tests

```bash
cd backend
source venv/bin/activate
createdb job_scheduler_test   # or: docker exec -it <pg container> createdb -U scheduler_user job_scheduler_test
pytest tests/ -v
```

The concurrency test (`tests/test_concurrency.py`) is the one worth
reading first — it proves 40 concurrent claimers racing for 20 jobs never
double-claim any of them.

## Further reading

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — component diagram, why
  Postgres is the source of truth, how atomic claiming works
- [`docs/ER_DIAGRAM.md`](docs/ER_DIAGRAM.md) — full schema with a Mermaid
  diagram
- [`docs/API_DOCS.md`](docs/API_DOCS.md) — every endpoint, with example
  payloads for each job type
- [`docs/DESIGN_DECISIONS.md`](docs/DESIGN_DECISIONS.md) — trade-offs and
  what was deliberately left out of scope
