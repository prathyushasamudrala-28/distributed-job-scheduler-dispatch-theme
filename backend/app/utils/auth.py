import bcrypt
import jwt
from datetime import datetime, timedelta, timezone
from functools import wraps
from flask import request, jsonify, g, current_app

from app.models import User, Project, OrgRole

# Higher number = more privilege. Used to answer "does this member's role
# meet or exceed the role required for this action?"
ROLE_RANK = {
    OrgRole.MEMBER: 1,
    OrgRole.ADMIN: 2,
    OrgRole.OWNER: 3,
}


def role_meets(member_role: OrgRole, required_role: OrgRole) -> bool:
    return ROLE_RANK[member_role] >= ROLE_RANK[required_role]


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, password_hash: str) -> bool:
    return bcrypt.checkpw(password.encode(), password_hash.encode())


def generate_token(user: User) -> str:
    payload = {
        "sub": user.id,
        "email": user.email,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=current_app.config["JWT_EXP_MINUTES"]),
        "iat": datetime.now(timezone.utc),
    }
    return jwt.encode(payload, current_app.config["JWT_SECRET"], algorithm=current_app.config["JWT_ALGORITHM"])


def decode_token(token: str):
    return jwt.decode(token, current_app.config["JWT_SECRET"], algorithms=[current_app.config["JWT_ALGORITHM"]])


def login_required(fn):
    """Validates the Bearer JWT and sets g.current_user_id."""
    @wraps(fn)
    def wrapper(*args, **kwargs):
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return jsonify({"error": {"code": "UNAUTHORIZED", "message": "Missing bearer token"}}), 401
        token = auth_header.split(" ", 1)[1]
        try:
            payload = decode_token(token)
        except jwt.ExpiredSignatureError:
            return jsonify({"error": {"code": "TOKEN_EXPIRED", "message": "Token has expired"}}), 401
        except jwt.InvalidTokenError:
            return jsonify({"error": {"code": "INVALID_TOKEN", "message": "Invalid token"}}), 401
        g.current_user_id = payload["sub"]
        return fn(*args, **kwargs)
    return wrapper


def project_auth_required(fn):
    """Alternative auth for worker/API-key style access: `X-API-Key` header
    identifies a Project directly. Useful for job-submission integrations
    that shouldn't need a full user login."""
    @wraps(fn)
    def wrapper(*args, **kwargs):
        api_key = request.headers.get("X-API-Key")
        if not api_key:
            return jsonify({"error": {"code": "UNAUTHORIZED", "message": "Missing X-API-Key header"}}), 401
        project = Project.query.filter_by(api_key=api_key).first()
        if not project:
            return jsonify({"error": {"code": "UNAUTHORIZED", "message": "Invalid API key"}}), 401
        g.current_project = project
        return fn(*args, **kwargs)
    return wrapper
