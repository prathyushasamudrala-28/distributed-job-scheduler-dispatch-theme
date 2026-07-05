"""
Worker process for the distributed job scheduler.

Responsibilities:
  - Register itself with the API on startup.
  - Poll its assigned queues for runnable jobs.
  - Atomically claim jobs using `SELECT ... FOR UPDATE SKIP LOCKED`, so that
    N worker processes can poll the same queue concurrently without ever
    claiming the same job twice.
  - Execute claimed jobs concurrently (thread pool), honoring each queue's
    concurrency_limit.
  - Record a JobExecution row per attempt, plus structured JobLogs.
  - Apply the queue's retry policy (fixed / linear / exponential backoff) on
    failure, or move the job to the Dead Letter Queue once retries are
    exhausted.
  - Send periodic heartbeats so the API can detect dead workers.
  - Shut down gracefully on SIGINT/SIGTERM: stop claiming new jobs, let
    in-flight jobs finish, then exit.

Run with:  python worker/worker.py
"""
import os
import sys
import time
import socket
import signal
import logging
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
load_dotenv()

from app import create_app
from app.extensions import db
from app.models import (
    Job, JobStatus, JobType, JobExecution, JobLog, LogLevel,
    Queue, Worker as WorkerModel, WorkerStatus, DeadLetterEntry,
)
from worker.handlers import run_job_handler
from app.utils.realtime import emit_event

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("worker")

POLL_INTERVAL = float(os.getenv("WORKER_POLL_INTERVAL_SECONDS", "2"))
HEARTBEAT_INTERVAL = float(os.getenv("WORKER_HEARTBEAT_INTERVAL_SECONDS", "5"))
CONCURRENCY = int(os.getenv("WORKER_CONCURRENCY", "4"))
HOSTNAME = os.getenv("WORKER_HOSTNAME", socket.gethostname())


class GracefulKiller:
    """Catches SIGINT/SIGTERM so the worker can drain in-flight jobs instead
    of dying mid-execution and leaving them stuck in CLAIMED forever."""
    shutdown_requested = False

    def __init__(self):
        signal.signal(signal.SIGINT, self._handle)
        signal.signal(signal.SIGTERM, self._handle)

    def _handle(self, *_):
        log.info("Shutdown signal received -- draining in-flight jobs...")
        self.shutdown_requested = True


def _emit_job(job: Job, queue: Queue):
    emit_event("job_update", {
        "job_id": job.id,
        "queue_id": job.queue_id,
        "project_id": queue.project_id,
        "status": job.status.value,
        "type": job.type.value,
        "attempt_count": job.attempt_count,
    })


def _emit_worker(worker: "WorkerModel"):
    emit_event("worker_update", {
        "worker_id": worker.id,
        "hostname": worker.hostname,
        "status": worker.status.value,
        "active_job_count": worker.active_job_count,
    })


class JobWorker:
    def __init__(self, app):
        self.app = app
        self.killer = GracefulKiller()
        self.executor = ThreadPoolExecutor(max_workers=CONCURRENCY)
        self.in_flight = 0
        self.worker_id = None
        self.last_heartbeat = 0

    # ------------------------------------------------------------------
    def register(self):
        with self.app.app_context():
            w = WorkerModel(
                hostname=HOSTNAME,
                pid=os.getpid(),
                concurrency=CONCURRENCY,
                status=WorkerStatus.ACTIVE,
            )
            db.session.add(w)
            db.session.commit()
            self.worker_id = w.id
            _emit_worker(w)
        log.info(f"Registered as worker {self.worker_id} ({HOSTNAME}, pid={os.getpid()}, concurrency={CONCURRENCY})")

    def send_heartbeat(self):
        with self.app.app_context():
            w = db.session.get(WorkerModel, self.worker_id)
            if not w:
                return
            w.last_heartbeat_at = datetime.now(timezone.utc)
            w.status = WorkerStatus.ACTIVE
            w.active_job_count = self.in_flight
            db.session.commit()
            _emit_worker(w)
        self.last_heartbeat = time.time()

    def mark_dead(self):
        with self.app.app_context():
            w = db.session.get(WorkerModel, self.worker_id)
            if w:
                w.status = WorkerStatus.DEAD
                db.session.commit()
                _emit_worker(w)

    # ------------------------------------------------------------------
    def claim_next_job(self):
        """The heart of the reliability story: atomically claim exactly one
        runnable job, across any number of concurrently-running worker
        processes, with zero risk of double-claiming.

        `FOR UPDATE SKIP LOCKED` tells Postgres: lock the row you pick, but
        if another transaction already has a candidate row locked, skip it
        rather than blocking on it. That turns "SELECT the best job, then
        UPDATE it" from a race condition into a safe two-step claim.
        """
        with self.app.app_context():
            now = datetime.now(timezone.utc)

            # Respect each queue's concurrency_limit: don't claim into a
            # queue that already has `concurrency_limit` jobs in flight.
            active_counts = dict(
                db.session.query(Job.queue_id, db.func.count(Job.id))
                .filter(Job.status.in_([JobStatus.CLAIMED, JobStatus.RUNNING]))
                .group_by(Job.queue_id)
                .all()
            )

            candidate_queues = (
                Queue.query.filter(Queue.is_paused.is_(False)).all()
            )
            eligible_queue_ids = [
                q.id for q in candidate_queues
                if active_counts.get(q.id, 0) < q.concurrency_limit
            ]
            if not eligible_queue_ids:
                return None

            job = (
                db.session.query(Job)
                .filter(
                    Job.queue_id.in_(eligible_queue_ids),
                    Job.status.in_([JobStatus.QUEUED, JobStatus.SCHEDULED]),
                    db.or_(Job.run_at.is_(None), Job.run_at <= now),
                )
                .order_by(Job.priority.desc(), Job.created_at.asc())
                .with_for_update(skip_locked=True)
                .limit(1)
                .first()
            )
            if not job:
                return None

            job.status = JobStatus.CLAIMED
            job.claimed_by = self.worker_id
            job.claimed_at = now
            job.attempt_count += 1
            db.session.commit()
            _emit_job(job, db.session.get(Queue, job.queue_id))
            return job.id

    # ------------------------------------------------------------------
    def execute_job(self, job_id):
        self.in_flight += 1
        try:
            with self.app.app_context():
                job = db.session.get(Job, job_id)
                if not job:
                    return
                queue = db.session.get(Queue, job.queue_id)
                attempt_number = job.attempt_count

                job.status = JobStatus.RUNNING
                db.session.commit()
                _emit_job(job, queue)

                execution = JobExecution(
                    job_id=job.id,
                    worker_id=self.worker_id,
                    attempt_number=attempt_number,
                    status=JobStatus.RUNNING,
                )
                db.session.add(execution)
                db.session.commit()
                self._log(job.id, execution.id, LogLevel.INFO,
                          f"Attempt {attempt_number} started on worker {self.worker_id}")

                start = time.monotonic()
                try:
                    result = run_job_handler(job.type.value, job.payload)
                    duration_ms = int((time.monotonic() - start) * 1000)

                    execution.status = JobStatus.COMPLETED
                    execution.finished_at = datetime.now(timezone.utc)
                    execution.duration_ms = duration_ms
                    execution.result = result

                    job.status = JobStatus.COMPLETED
                    job.completed_at = datetime.now(timezone.utc)
                    db.session.commit()
                    _emit_job(job, queue)
                    self._log(job.id, execution.id, LogLevel.INFO,
                              f"Completed successfully in {duration_ms}ms")

                except Exception as exc:
                    duration_ms = int((time.monotonic() - start) * 1000)
                    error_message = f"{type(exc).__name__}: {exc}"

                    execution.status = JobStatus.FAILED
                    execution.finished_at = datetime.now(timezone.utc)
                    execution.duration_ms = duration_ms
                    execution.error_message = error_message
                    db.session.commit()
                    self._log(job.id, execution.id, LogLevel.ERROR,
                              f"Attempt {attempt_number} failed: {error_message}")

                    self._handle_failure(job, queue, error_message)

        except Exception:
            log.error("Unexpected worker error:\n" + traceback.format_exc())
        finally:
            self.in_flight -= 1

    def _handle_failure(self, job: Job, queue: Queue, error_message: str):
        max_retries = job.max_retries
        if max_retries is None:
            max_retries = queue.retry_policy.max_retries if queue.retry_policy else 3

        if job.attempt_count >= max_retries:
            job.status = JobStatus.DEAD_LETTER
            db.session.add(DeadLetterEntry(
                job_id=job.id,
                queue_id=job.queue_id,
                payload=job.payload,
                error_message=error_message,
                attempt_count=job.attempt_count,
            ))
            db.session.commit()
            _emit_job(job, queue)
            self._log(job.id, None, LogLevel.ERROR,
                      f"Exhausted {job.attempt_count} attempts -- moved to Dead Letter Queue")
            return

        delay = queue.retry_policy.compute_delay(job.attempt_count) if queue.retry_policy else 5
        job.status = JobStatus.SCHEDULED
        job.run_at = datetime.now(timezone.utc).replace(microsecond=0) + \
            __import__("datetime").timedelta(seconds=delay)
        job.claimed_by = None
        job.claimed_at = None
        db.session.commit()
        _emit_job(job, queue)
        self._log(job.id, None, LogLevel.WARN,
                  f"Will retry in {delay}s (attempt {job.attempt_count + 1})")

    def _log(self, job_id, execution_id, level, message):
        with self.app.app_context():
            db.session.add(JobLog(job_id=job_id, execution_id=execution_id, level=level, message=message))
            db.session.commit()
        log.info(f"[job={job_id}] {message}")

    # ------------------------------------------------------------------
    def run(self):
        self.register()
        try:
            while not self.killer.shutdown_requested:
                if time.time() - self.last_heartbeat >= HEARTBEAT_INTERVAL:
                    self.send_heartbeat()

                if self.in_flight < CONCURRENCY:
                    job_id = self.claim_next_job()
                    if job_id:
                        self.executor.submit(self.execute_job, job_id)
                        continue  # try to claim more immediately if capacity allows

                time.sleep(POLL_INTERVAL)

            log.info("Draining in-flight jobs before exit...")
            self.executor.shutdown(wait=True)
        finally:
            self.mark_dead()
            log.info("Worker shut down cleanly.")


if __name__ == "__main__":
    flask_app = create_app()
    JobWorker(flask_app).run()
