from flask import Blueprint, request, jsonify, g
from sqlalchemy import func

from app.extensions import db
from app.models import Queue, Job, JobStatus, RetryPolicy, OrgRole
from app.projects.routes import _get_owned_project
from app.utils.auth import login_required
from app.utils.helpers import ApiError, require_fields, paginate

bp = Blueprint("queues", __name__, url_prefix="/api/queues")


def _get_owned_queue(queue_id, min_role=OrgRole.MEMBER):
    queue = db.session.get(Queue, queue_id)
    if not queue:
        raise ApiError("Queue not found", 404, "NOT_FOUND")
    _get_owned_project(queue.project_id, min_role=min_role)  # raises if caller lacks access
    return queue


@bp.post("")
@login_required
def create_queue():
    body = request.get_json(silent=True) or {}
    require_fields(body, ["project_id", "name"])
    _get_owned_project(body["project_id"], min_role=OrgRole.ADMIN)

    retry_policy_id = body.get("retry_policy_id")
    if retry_policy_id and not db.session.get(RetryPolicy, retry_policy_id):
        raise ApiError("retry_policy_id does not exist", 422, "VALIDATION_ERROR")

    queue = Queue(
        project_id=body["project_id"],
        name=body["name"].strip(),
        priority=body.get("priority", 0),
        concurrency_limit=body.get("concurrency_limit", 5),
        retry_policy_id=retry_policy_id,
    )
    db.session.add(queue)
    db.session.commit()
    return jsonify(_serialize(queue)), 201


@bp.get("")
@login_required
def list_queues():
    project_id = request.args.get("project_id")
    if not project_id:
        raise ApiError("project_id query param is required", 422, "VALIDATION_ERROR")
    _get_owned_project(project_id)
    query = Queue.query.filter_by(project_id=project_id).order_by(Queue.priority.desc(), Queue.created_at.desc())
    return jsonify(paginate(query, _serialize))


@bp.get("/<queue_id>")
@login_required
def get_queue(queue_id):
    queue = _get_owned_queue(queue_id)
    return jsonify(_serialize(queue, with_stats=True))


@bp.patch("/<queue_id>")
@login_required
def update_queue(queue_id):
    queue = _get_owned_queue(queue_id, min_role=OrgRole.ADMIN)
    body = request.get_json(silent=True) or {}
    for field in ("name", "priority", "concurrency_limit", "retry_policy_id"):
        if field in body:
            setattr(queue, field, body[field])
    db.session.commit()
    return jsonify(_serialize(queue))


@bp.post("/<queue_id>/pause")
@login_required
def pause_queue(queue_id):
    queue = _get_owned_queue(queue_id, min_role=OrgRole.ADMIN)
    queue.is_paused = True
    db.session.commit()
    return jsonify(_serialize(queue))


@bp.post("/<queue_id>/resume")
@login_required
def resume_queue(queue_id):
    queue = _get_owned_queue(queue_id, min_role=OrgRole.ADMIN)
    queue.is_paused = False
    db.session.commit()
    return jsonify(_serialize(queue))


@bp.get("/<queue_id>/stats")
@login_required
def queue_stats(queue_id):
    queue = _get_owned_queue(queue_id)
    rows = (
        db.session.query(Job.status, func.count(Job.id))
        .filter(Job.queue_id == queue.id)
        .group_by(Job.status)
        .all()
    )
    counts = {status.value: 0 for status in JobStatus}
    for status, count in rows:
        counts[status.value] = count
    return jsonify({"queue_id": queue.id, "counts": counts})


def _serialize(queue: Queue, with_stats=False):
    d = {
        "id": queue.id,
        "project_id": queue.project_id,
        "name": queue.name,
        "priority": queue.priority,
        "concurrency_limit": queue.concurrency_limit,
        "is_paused": queue.is_paused,
        "retry_policy_id": queue.retry_policy_id,
        "created_at": queue.created_at.isoformat(),
        "updated_at": queue.updated_at.isoformat(),
    }
    if with_stats:
        rows = (
            db.session.query(Job.status, func.count(Job.id))
            .filter(Job.queue_id == queue.id)
            .group_by(Job.status)
            .all()
        )
        counts = {status.value: 0 for status in JobStatus}
        for status, count in rows:
            counts[status.value] = count
        d["stats"] = counts
    return d
