from datetime import datetime, timedelta, timezone
from flask import Blueprint, request, jsonify
from sqlalchemy import func

from app.extensions import db
from app.models import Worker, WorkerStatus, WorkerHeartbeat, Job, JobStatus
from app.utils.auth import login_required
from app.utils.helpers import ApiError, require_fields, paginate
from app.utils.realtime import emit_event

bp = Blueprint("workers", __name__, url_prefix="/api/workers")

STALE_AFTER_SECONDS = 30  # no heartbeat in this window => considered dead


def _emit_worker(worker: Worker):
    emit_event("worker_update", {
        "worker_id": worker.id,
        "hostname": worker.hostname,
        "status": worker.status.value,
        "active_job_count": worker.active_job_count,
    })


@bp.post("/register")
def register_worker():
    """Called by the worker process on startup. Not user-authenticated --
    workers are trusted infrastructure processes, not end users."""
    body = request.get_json(silent=True) or {}
    require_fields(body, ["hostname"])
    worker = Worker(
        hostname=body["hostname"],
        pid=body.get("pid"),
        concurrency=body.get("concurrency", 1),
        capabilities=body.get("capabilities"),
        status=WorkerStatus.ACTIVE,
    )
    db.session.add(worker)
    db.session.commit()
    _emit_worker(worker)
    return jsonify(worker.to_dict()), 201


@bp.post("/<worker_id>/heartbeat")
def heartbeat(worker_id):
    worker = db.session.get(Worker, worker_id)
    if not worker:
        raise ApiError("Worker not found", 404, "NOT_FOUND")
    body = request.get_json(silent=True) or {}
    worker.last_heartbeat_at = datetime.now(timezone.utc)
    worker.status = WorkerStatus.ACTIVE
    worker.active_job_count = body.get("active_job_count", worker.active_job_count)
    db.session.add(WorkerHeartbeat(worker_id=worker.id, active_job_count=worker.active_job_count))
    db.session.commit()
    _emit_worker(worker)
    return jsonify(worker.to_dict())


@bp.post("/<worker_id>/shutdown")
def shutdown_worker(worker_id):
    worker = db.session.get(Worker, worker_id)
    if not worker:
        raise ApiError("Worker not found", 404, "NOT_FOUND")
    worker.status = WorkerStatus.DEAD
    db.session.commit()
    _emit_worker(worker)
    return jsonify(worker.to_dict())


@bp.get("")
@login_required
def list_workers():
    _mark_stale_workers()
    query = Worker.query.order_by(Worker.started_at.desc())
    return jsonify(paginate(query, lambda w: w.to_dict()))


@bp.get("/metrics")
@login_required
def worker_metrics():
    _mark_stale_workers()
    total = Worker.query.count()
    active = Worker.query.filter_by(status=WorkerStatus.ACTIVE).count()
    dead = Worker.query.filter_by(status=WorkerStatus.DEAD).count()

    throughput = (
        db.session.query(func.count(Job.id))
        .filter(Job.status == JobStatus.COMPLETED,
                Job.completed_at >= datetime.now(timezone.utc) - timedelta(hours=1))
        .scalar()
    )
    return jsonify({
        "total_workers": total,
        "active_workers": active,
        "dead_workers": dead,
        "jobs_completed_last_hour": throughput,
    })


def _mark_stale_workers():
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=STALE_AFTER_SECONDS)
    stale = Worker.query.filter(Worker.last_heartbeat_at < cutoff, Worker.status != WorkerStatus.DEAD).all()
    for w in stale:
        w.status = WorkerStatus.DEAD
    if stale:
        db.session.commit()
        for w in stale:
            _emit_worker(w)
