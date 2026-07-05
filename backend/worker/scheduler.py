"""
Scheduler process -- separate from the worker pool.

Two jobs:
  1. Materialize recurring jobs: for every active ScheduledJob whose
     next_run_at has passed, create a concrete Job row and advance
     next_run_at using the cron expression.
  2. (Delayed/scheduled Job rows don't need any help here -- the worker's
     claim query already checks `run_at <= now`. This process only needs
     to handle *recurring* definitions, which don't have Job rows until
     they're due.)

Run with: python worker/scheduler.py
Runs once every TICK_INTERVAL_SECONDS forever; safe to run only one
instance of this process (unlike workers, which scale horizontally).
"""
import os
import sys
import time
import logging
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
load_dotenv()

from croniter import croniter

from app import create_app
from app.extensions import db
from app.models import ScheduledJob, Job, JobType, JobStatus, Queue
from app.utils.realtime import emit_event

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("scheduler")

TICK_INTERVAL_SECONDS = float(os.getenv("SCHEDULER_TICK_INTERVAL_SECONDS", "5"))


def tick(app):
    with app.app_context():
        now = datetime.now(timezone.utc)
        due = ScheduledJob.query.filter(
            ScheduledJob.is_active.is_(True),
            ScheduledJob.next_run_at <= now,
        ).with_for_update(skip_locked=True).all()

        created_jobs = []
        for definition in due:
            job = Job(
                queue_id=definition.queue_id,
                type=JobType.RECURRING,
                status=JobStatus.QUEUED,
                payload=dict(definition.payload_template or {}),
                priority=definition.priority,
                scheduled_job_id=definition.id,
            )
            db.session.add(job)
            created_jobs.append(job)

            definition.last_run_at = now
            definition.next_run_at = croniter(definition.cron_expression, now).get_next(datetime)
            log.info(f"Materialized job for scheduled definition '{definition.name}' "
                     f"({definition.id}); next run at {definition.next_run_at.isoformat()}")

        if due:
            db.session.commit()
            for job in created_jobs:
                queue = db.session.get(Queue, job.queue_id)
                emit_event("job_update", {
                    "job_id": job.id,
                    "queue_id": job.queue_id,
                    "project_id": queue.project_id if queue else None,
                    "status": job.status.value,
                    "type": job.type.value,
                    "attempt_count": job.attempt_count,
                })


def main():
    app = create_app()
    log.info(f"Scheduler starting, tick every {TICK_INTERVAL_SECONDS}s")
    while True:
        try:
            tick(app)
        except Exception:
            log.exception("Scheduler tick failed")
        time.sleep(TICK_INTERVAL_SECONDS)


if __name__ == "__main__":
    main()
