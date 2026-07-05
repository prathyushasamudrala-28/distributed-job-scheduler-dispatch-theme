import uuid
from datetime import datetime, timezone

from croniter import croniter
from flask import Blueprint, request, jsonify

from app.extensions import db, redis_client, limiter
from app.models import Job, JobType, JobStatus, ScheduledJob, DeadLetterEntry, JobLog, LogLevel
from app.queues.routes import _get_owned_queue
from app.utils.auth import login_required
from app.utils.helpers import ApiError, require_fields, paginate
from app.utils.realtime import emit_event

bp = Blueprint("jobs", __name__, url_prefix="/api/jobs")


def _notify_new_job(queue_id):
    """Publishes a pub/sub event so workers can wake immediately instead of
    waiting for their next poll tick. Polling remains the source of truth --
    this is purely a latency optimization."""
    try:
        redis_client.publish("job_queue_events", f"new_job:{queue_id}")
    except Exception:
        pass  # Redis being briefly unavailable must never break job submission


def _emit_job_update(job, queue=None):
    """Broadcasts a job's current state to every connected dashboard so the
    Job explorer, Overview stats, and pulse strip update instantly instead
    of waiting for the next poll tick."""
    project_id = queue.project_id if queue is not None else job.queue.project_id
    emit_event("job_update", {
        "job_id": job.id,
        "queue_id": job.queue_id,
        "project_id": project_id,
        "status": job.status.value,
        "type": job.type.value,
        "attempt_count": job.attempt_count,
    })


@bp.post("")
@login_required
@limiter.limit("120 per minute")
def create_job():
    body = request.get_json(silent=True) or {}
    require_fields(body, ["queue_id", "type"])
    queue = _get_owned_queue(body["queue_id"])

    try:
        job_type = JobType(body["type"])
    except ValueError:
        raise ApiError(
            f"type must be one of {[t.value for t in JobType]}", 422, "VALIDATION_ERROR"
        )

    payload = body.get("payload", {})
    priority = body.get("priority", queue.priority)

    # ---- Recurring jobs are a *definition*, not a single Job row ----------
    if job_type == JobType.RECURRING:
        require_fields(body, ["cron_expression"])
        if not croniter.is_valid(body["cron_expression"]):
            raise ApiError("Invalid cron expression", 422, "VALIDATION_ERROR")
        next_run = croniter(body["cron_expression"], datetime.now(timezone.utc)).get_next(datetime)
        scheduled = ScheduledJob(
            queue_id=queue.id,
            name=body.get("name", "recurring-job"),
            cron_expression=body["cron_expression"],
            payload_template=payload,
            priority=priority,
            next_run_at=next_run,
        )
        db.session.add(scheduled)
        db.session.commit()
        return jsonify({"scheduled_job": scheduled.to_dict()}), 201

    # ---- Batch jobs: many sibling Job rows sharing a batch_id --------------
    if job_type == JobType.BATCH:
        items = body.get("items")
        if not isinstance(items, list) or not items:
            raise ApiError("Batch jobs require a non-empty 'items' array", 422, "VALIDATION_ERROR")
        batch_id = str(uuid.uuid4())
        created = []
        for item in items:
            job = Job(
                queue_id=queue.id,
                type=JobType.BATCH,
                status=JobStatus.QUEUED,
                payload=item,
                priority=priority,
                batch_id=batch_id,
                idempotency_key=body.get("idempotency_key"),
                max_retries=body.get("max_retries"),
            )
            db.session.add(job)
            created.append(job)
        db.session.commit()
        _notify_new_job(queue.id)
        for job in created:
            _emit_job_update(job, queue)
        return jsonify({"batch_id": batch_id, "jobs": [j.to_dict() for j in created]}), 201

    # ---- Immediate / Delayed / Scheduled: a single Job row -----------------
    run_at = None
    status = JobStatus.QUEUED
    if job_type == JobType.DELAYED:
        require_fields(body, ["delay_seconds"])
        run_at = datetime.now(timezone.utc).timestamp() + float(body["delay_seconds"])
        run_at = datetime.fromtimestamp(run_at, tz=timezone.utc)
        status = JobStatus.SCHEDULED
    elif job_type == JobType.SCHEDULED:
        require_fields(body, ["run_at"])
        try:
            run_at = datetime.fromisoformat(body["run_at"].replace("Z", "+00:00"))
        except ValueError:
            raise ApiError("run_at must be a valid ISO 8601 timestamp", 422, "VALIDATION_ERROR")
        status = JobStatus.SCHEDULED

    # Idempotency: if a key is given and an active job with it already
    # exists in this queue, return that job instead of creating a duplicate.
    idempotency_key = body.get("idempotency_key")
    if idempotency_key:
        existing = Job.query.filter(
            Job.queue_id == queue.id,
            Job.idempotency_key == idempotency_key,
            Job.status.notin_([JobStatus.DEAD_LETTER, JobStatus.CANCELLED]),
        ).first()
        if existing:
            return jsonify(existing.to_dict()), 200

    job = Job(
        queue_id=queue.id,
        type=job_type,
        status=status,
        payload=payload,
        priority=priority,
        run_at=run_at,
        idempotency_key=idempotency_key,
        max_retries=body.get("max_retries"),
    )
    db.session.add(job)
    db.session.commit()
    _notify_new_job(queue.id)
    _emit_job_update(job, queue)
    return jsonify(job.to_dict()), 201


@bp.get("")
@login_required
def list_jobs():
    queue_id = request.args.get("queue_id")
    if not queue_id:
        raise ApiError("queue_id query param is required", 422, "VALIDATION_ERROR")
    _get_owned_queue(queue_id)

    query = Job.query.filter_by(queue_id=queue_id)

    status = request.args.get("status")
    if status:
        try:
            query = query.filter(Job.status == JobStatus(status))
        except ValueError:
            raise ApiError("Invalid status filter", 422, "VALIDATION_ERROR")

    job_type = request.args.get("type")
    if job_type:
        try:
            query = query.filter(Job.type == JobType(job_type))
        except ValueError:
            raise ApiError("Invalid type filter", 422, "VALIDATION_ERROR")

    batch_id = request.args.get("batch_id")
    if batch_id:
        query = query.filter(Job.batch_id == batch_id)

    query = query.order_by(Job.created_at.desc())
    return jsonify(paginate(query, lambda j: j.to_dict()))


@bp.get("/<job_id>")
@login_required
def get_job(job_id):
    job = db.session.get(Job, job_id)
    if not job:
        raise ApiError("Job not found", 404, "NOT_FOUND")
    _get_owned_queue(job.queue_id)
    data = job.to_dict(include_executions=True)
    data["logs"] = [log.to_dict() for log in
                     JobLog.query.filter_by(job_id=job.id).order_by(JobLog.timestamp).all()]
    if job.dead_letter_entry:
        data["dead_letter_entry"] = job.dead_letter_entry.to_dict()
    return jsonify(data)


@bp.post("/<job_id>/retry")
@login_required
def retry_job(job_id):
    """Manually re-queues a job that is in FAILED or DEAD_LETTER state."""
    job = db.session.get(Job, job_id)
    if not job:
        raise ApiError("Job not found", 404, "NOT_FOUND")
    _get_owned_queue(job.queue_id)

    if job.status not in (JobStatus.FAILED, JobStatus.DEAD_LETTER):
        raise ApiError(
            f"Only FAILED or DEAD_LETTER jobs can be retried (current status: {job.status.value})",
            409, "INVALID_STATE",
        )

    if job.dead_letter_entry:
        db.session.delete(job.dead_letter_entry)

    job.status = JobStatus.QUEUED
    job.claimed_by = None
    job.claimed_at = None
    job.run_at = None
    db.session.commit()
    _notify_new_job(job.queue_id)
    _emit_job_update(job)
    return jsonify(job.to_dict())


@bp.post("/<job_id>/cancel")
@login_required
def cancel_job(job_id):
    job = db.session.get(Job, job_id)
    if not job:
        raise ApiError("Job not found", 404, "NOT_FOUND")
    _get_owned_queue(job.queue_id)

    if job.status in (JobStatus.RUNNING, JobStatus.COMPLETED):
        raise ApiError(f"Cannot cancel a job that is {job.status.value}", 409, "INVALID_STATE")

    job.status = JobStatus.CANCELLED
    db.session.commit()
    _emit_job_update(job)
    return jsonify(job.to_dict())


@bp.get("/dead-letter/list")
@login_required
def list_dead_letter():
    queue_id = request.args.get("queue_id")
    if not queue_id:
        raise ApiError("queue_id query param is required", 422, "VALIDATION_ERROR")
    _get_owned_queue(queue_id)
    query = DeadLetterEntry.query.filter_by(queue_id=queue_id).order_by(DeadLetterEntry.failed_at.desc())
    return jsonify(paginate(query, lambda d: d.to_dict()))
