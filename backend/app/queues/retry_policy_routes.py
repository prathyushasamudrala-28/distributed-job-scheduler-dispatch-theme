from flask import Blueprint, request, jsonify

from app.extensions import db
from app.models import RetryPolicy, OrgRole
from app.projects.routes import _get_owned_project
from app.utils.auth import login_required
from app.utils.helpers import ApiError, require_fields, paginate

bp = Blueprint("retry_policies", __name__, url_prefix="/api/retry-policies")


@bp.post("")
@login_required
def create_retry_policy():
    body = request.get_json(silent=True) or {}
    require_fields(body, ["project_id", "name", "strategy"])
    _get_owned_project(body["project_id"], min_role=OrgRole.ADMIN)

    if body["strategy"] not in ("fixed", "linear", "exponential"):
        raise ApiError("strategy must be one of fixed, linear, exponential", 422, "VALIDATION_ERROR")

    policy = RetryPolicy(
        project_id=body["project_id"],
        name=body["name"].strip(),
        strategy=body["strategy"],
        base_delay_seconds=body.get("base_delay_seconds", 5),
        max_delay_seconds=body.get("max_delay_seconds", 3600),
        max_retries=body.get("max_retries", 5),
    )
    db.session.add(policy)
    db.session.commit()
    return jsonify(_serialize(policy)), 201


@bp.get("")
@login_required
def list_retry_policies():
    project_id = request.args.get("project_id")
    if not project_id:
        raise ApiError("project_id query param is required", 422, "VALIDATION_ERROR")
    _get_owned_project(project_id)
    query = RetryPolicy.query.filter_by(project_id=project_id).order_by(RetryPolicy.created_at.desc())
    return jsonify(paginate(query, _serialize))


def _serialize(policy: RetryPolicy):
    return {
        "id": policy.id,
        "project_id": policy.project_id,
        "name": policy.name,
        "strategy": policy.strategy.value,
        "base_delay_seconds": policy.base_delay_seconds,
        "max_delay_seconds": policy.max_delay_seconds,
        "max_retries": policy.max_retries,
    }
