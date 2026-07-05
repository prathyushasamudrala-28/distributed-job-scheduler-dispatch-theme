"""
The single most important correctness property of this whole system:
N concurrent claimers must never claim the same job twice.

This test hits the real claim query (the same logic worker.py uses)
from multiple threads, each with its own DB session, against a shared
pool of jobs, and asserts every job was claimed by exactly one claimer.
"""
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.extensions import db
from app.models import Job, JobStatus, JobType, Queue


def claim_one(app, results_lock, claimed_ids):
    """Mirrors JobWorker.claim_next_job's query -- kept inline here so the
    test doesn't depend on spinning up a full worker process."""
    with app.app_context():
        job = (
            db.session.query(Job)
            .filter(Job.status == JobStatus.QUEUED)
            .order_by(Job.priority.desc(), Job.created_at.asc())
            .with_for_update(skip_locked=True)
            .limit(1)
            .first()
        )
        if job is None:
            return
        job.status = JobStatus.CLAIMED
        db.session.commit()
        with results_lock:
            claimed_ids.append(job.id)


def test_concurrent_claims_never_double_claim(app, client, auth_headers, queue):
    NUM_JOBS = 20
    for _ in range(NUM_JOBS):
        client.post("/api/jobs", json={
            "queue_id": queue["id"], "type": "immediate", "payload": {},
        }, headers=auth_headers)

    claimed_ids = []
    results_lock = threading.Lock()
    threads = []

    # Fire more claimers than jobs to maximize contention.
    for _ in range(NUM_JOBS * 2):
        t = threading.Thread(target=claim_one, args=(app, results_lock, claimed_ids))
        threads.append(t)
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(claimed_ids) == NUM_JOBS, "every job should be claimed exactly once, no more"
    assert len(set(claimed_ids)) == NUM_JOBS, "no job should be claimed by more than one thread"

    with app.app_context():
        remaining_queued = Job.query.filter_by(status=JobStatus.QUEUED).count()
        claimed_count = Job.query.filter_by(status=JobStatus.CLAIMED).count()
        assert remaining_queued == 0
        assert claimed_count == NUM_JOBS
