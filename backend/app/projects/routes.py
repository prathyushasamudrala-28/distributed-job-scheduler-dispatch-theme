import secrets
from flask import Blueprint, request, jsonify, g

from app.extensions import db
from app.models import Project, Organization, OrganizationMember, OrgRole
from app.utils.auth import login_required, role_meets
from app.utils.helpers import ApiError, require_fields, paginate

bp = Blueprint("projects", __name__, url_prefix="/api/projects")


def _assert_org_member(org_id, user_id, min_role=OrgRole.MEMBER):
    """Every route that touches a project/queue/job funnels through here.
    Raises 403 if the caller isn't a member at all, or is a member but
    below the privilege level the action requires (e.g. a MEMBER trying
    to pause a queue, which is restricted to ADMIN+)."""
    member = OrganizationMember.query.filter_by(org_id=org_id, user_id=user_id).first()
    if not member:
        raise ApiError("You do not have access to this organization", 403, "FORBIDDEN")
    if not role_meets(member.role, min_role):
        raise ApiError(
            f"This action requires the '{min_role.value}' role or higher "
            f"(you have '{member.role.value}')",
            403, "INSUFFICIENT_ROLE",
        )
    return member


def _user_org_ids(user_id):
    return [m.org_id for m in OrganizationMember.query.filter_by(user_id=user_id).all()]


@bp.post("")
@login_required
def create_project():
    body = request.get_json(silent=True) or {}
    require_fields(body, ["org_id", "name"])
    _assert_org_member(body["org_id"], g.current_user_id, min_role=OrgRole.ADMIN)

    project = Project(
        org_id=body["org_id"],
        name=body["name"].strip(),
        api_key=secrets.token_hex(24),
    )
    db.session.add(project)
    db.session.commit()
    return jsonify(_serialize(project)), 201


@bp.get("")
@login_required
def list_projects():
    org_ids = _user_org_ids(g.current_user_id)
    query = Project.query.filter(Project.org_id.in_(org_ids)).order_by(Project.created_at.desc())
    return jsonify(paginate(query, _serialize))


@bp.get("/<project_id>")
@login_required
def get_project(project_id):
    project = _get_owned_project(project_id)
    return jsonify(_serialize(project, reveal_key=True))


@bp.post("/<project_id>/rotate-key")
@login_required
def rotate_key(project_id):
    project = _get_owned_project(project_id, min_role=OrgRole.ADMIN)
    project.api_key = secrets.token_hex(24)
    db.session.commit()
    return jsonify(_serialize(project, reveal_key=True))


def _get_owned_project(project_id, min_role=OrgRole.MEMBER):
    project = db.session.get(Project, project_id)
    if not project:
        raise ApiError("Project not found", 404, "NOT_FOUND")
    _assert_org_member(project.org_id, g.current_user_id, min_role=min_role)
    return project


def _serialize(project: Project, reveal_key=False):
    return {
        "id": project.id,
        "org_id": project.org_id,
        "name": project.name,
        "api_key": project.api_key if reveal_key else project.api_key[:8] + "...",
        "created_at": project.created_at.isoformat(),
    }
