from flask import Blueprint, request, jsonify, g

from app.extensions import db
from app.models import Organization, OrganizationMember, User, OrgRole
from app.projects.routes import _assert_org_member
from app.utils.auth import login_required
from app.utils.helpers import ApiError, require_fields

bp = Blueprint("orgs", __name__, url_prefix="/api/organizations")


@bp.get("/<org_id>/members")
@login_required
def list_members(org_id):
    """Any member can see who else is in the organization."""
    _assert_org_member(org_id, g.current_user_id, min_role=OrgRole.MEMBER)
    members = (
        db.session.query(OrganizationMember, User)
        .join(User, User.id == OrganizationMember.user_id)
        .filter(OrganizationMember.org_id == org_id)
        .all()
    )
    return jsonify({
        "data": [
            {
                "membership_id": m.id,
                "user_id": u.id,
                "name": u.name,
                "email": u.email,
                "role": m.role.value,
            }
            for m, u in members
        ]
    })


@bp.post("/<org_id>/members")
@login_required
def add_member(org_id):
    """Add an existing registered user to the organization. Requires ADMIN+.
    Only an OWNER may grant the OWNER role to someone else."""
    caller_membership = _assert_org_member(org_id, g.current_user_id, min_role=OrgRole.ADMIN)
    body = request.get_json(silent=True) or {}
    require_fields(body, ["email"])

    role_str = body.get("role", "member")
    try:
        role = OrgRole(role_str)
    except ValueError:
        raise ApiError(f"role must be one of {[r.value for r in OrgRole]}", 422, "VALIDATION_ERROR")

    if role == OrgRole.OWNER and caller_membership.role != OrgRole.OWNER:
        raise ApiError("Only an OWNER can grant the OWNER role", 403, "INSUFFICIENT_ROLE")

    user = User.query.filter_by(email=body["email"].lower().strip()).first()
    if not user:
        raise ApiError("No registered user with that email", 404, "NOT_FOUND")

    if OrganizationMember.query.filter_by(org_id=org_id, user_id=user.id).first():
        raise ApiError("That user is already a member of this organization", 409, "ALREADY_MEMBER")

    membership = OrganizationMember(org_id=org_id, user_id=user.id, role=role)
    db.session.add(membership)
    db.session.commit()
    return jsonify({
        "membership_id": membership.id, "user_id": user.id,
        "name": user.name, "email": user.email, "role": membership.role.value,
    }), 201


@bp.patch("/<org_id>/members/<membership_id>")
@login_required
def update_member_role(org_id, membership_id):
    """Only an OWNER can change another member's role."""
    _assert_org_member(org_id, g.current_user_id, min_role=OrgRole.OWNER)
    body = request.get_json(silent=True) or {}
    require_fields(body, ["role"])

    try:
        new_role = OrgRole(body["role"])
    except ValueError:
        raise ApiError(f"role must be one of {[r.value for r in OrgRole]}", 422, "VALIDATION_ERROR")

    membership = OrganizationMember.query.filter_by(id=membership_id, org_id=org_id).first()
    if not membership:
        raise ApiError("Membership not found", 404, "NOT_FOUND")

    org = db.session.get(Organization, org_id)
    if membership.user_id == org.owner_id and new_role != OrgRole.OWNER:
        raise ApiError("Cannot demote the organization's original owner", 409, "INVALID_STATE")

    membership.role = new_role
    db.session.commit()
    return jsonify({"membership_id": membership.id, "role": membership.role.value})


@bp.delete("/<org_id>/members/<membership_id>")
@login_required
def remove_member(org_id, membership_id):
    """Only an OWNER can remove a member."""
    _assert_org_member(org_id, g.current_user_id, min_role=OrgRole.OWNER)
    membership = OrganizationMember.query.filter_by(id=membership_id, org_id=org_id).first()
    if not membership:
        raise ApiError("Membership not found", 404, "NOT_FOUND")

    org = db.session.get(Organization, org_id)
    if membership.user_id == org.owner_id:
        raise ApiError("Cannot remove the organization's original owner", 409, "INVALID_STATE")

    db.session.delete(membership)
    db.session.commit()
    return jsonify({"removed": True})
