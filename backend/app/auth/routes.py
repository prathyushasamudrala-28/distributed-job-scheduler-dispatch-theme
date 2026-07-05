from flask import Blueprint, request, jsonify, g

from app.extensions import db, limiter
from app.models import User, Organization, OrganizationMember, OrgRole
from app.utils.auth import hash_password, verify_password, generate_token, login_required
from app.utils.helpers import ApiError, require_fields

bp = Blueprint("auth", __name__, url_prefix="/api/auth")


@bp.post("/register")
@limiter.limit("5 per minute")
def register():
    body = request.get_json(silent=True) or {}
    require_fields(body, ["email", "password", "name", "organization_name"])

    if User.query.filter_by(email=body["email"].lower().strip()).first():
        raise ApiError("An account with this email already exists", 409, "EMAIL_TAKEN")

    user = User(
        email=body["email"].lower().strip(),
        password_hash=hash_password(body["password"]),
        name=body["name"].strip(),
    )
    db.session.add(user)
    db.session.flush()  # get user.id before commit

    org = Organization(name=body["organization_name"].strip(), owner_id=user.id)
    db.session.add(org)
    db.session.flush()

    membership = OrganizationMember(org_id=org.id, user_id=user.id, role=OrgRole.OWNER)
    db.session.add(membership)
    db.session.commit()

    token = generate_token(user)
    return jsonify({
        "token": token,
        "user": {"id": user.id, "email": user.email, "name": user.name},
        "organization": {"id": org.id, "name": org.name},
    }), 201


@bp.post("/login")
@limiter.limit("10 per minute")
def login():
    body = request.get_json(silent=True) or {}
    require_fields(body, ["email", "password"])

    user = User.query.filter_by(email=body["email"].lower().strip()).first()
    if not user or not verify_password(body["password"], user.password_hash):
        raise ApiError("Invalid email or password", 401, "INVALID_CREDENTIALS")

    token = generate_token(user)
    return jsonify({"token": token, "user": {"id": user.id, "email": user.email, "name": user.name}})


@bp.get("/me")
@login_required
def me():
    user = db.session.get(User, g.current_user_id)
    if not user:
        raise ApiError("User not found", 404, "NOT_FOUND")
    orgs = (
        db.session.query(Organization)
        .join(OrganizationMember, OrganizationMember.org_id == Organization.id)
        .filter(OrganizationMember.user_id == user.id)
        .all()
    )
    return jsonify({
        "user": {"id": user.id, "email": user.email, "name": user.name},
        "organizations": [{"id": o.id, "name": o.name} for o in orgs],
    })
