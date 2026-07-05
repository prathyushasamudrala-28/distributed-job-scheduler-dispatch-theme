"""
Creates a demo user, organization, project, retry policy, and a couple of
queues so you can start hitting the API / dashboard immediately.

Run with: python seed.py
"""
from app import create_app
from app.extensions import db
from app.models import User, Organization, OrganizationMember, OrgRole, Project, RetryPolicy, Queue, RetryStrategy
from app.utils.auth import hash_password
import secrets

app = create_app()

with app.app_context():
    db.create_all()

    if User.query.filter_by(email="demo@scheduler.dev").first():
        print("Demo data already exists. Skipping.")
    else:
        user = User(email="demo@scheduler.dev", password_hash=hash_password("password123"), name="Demo User")
        db.session.add(user)
        db.session.flush()

        org = Organization(name="Demo Org", owner_id=user.id)
        db.session.add(org)
        db.session.flush()

        db.session.add(OrganizationMember(org_id=org.id, user_id=user.id, role=OrgRole.OWNER))

        project = Project(org_id=org.id, name="Demo Project", api_key=secrets.token_hex(24))
        db.session.add(project)
        db.session.flush()

        policy = RetryPolicy(
            project_id=project.id, name="Default Exponential",
            strategy=RetryStrategy.EXPONENTIAL, base_delay_seconds=5,
            max_delay_seconds=300, max_retries=5,
        )
        db.session.add(policy)
        db.session.flush()

        db.session.add(Queue(project_id=project.id, name="default", priority=0,
                              concurrency_limit=5, retry_policy_id=policy.id))
        db.session.add(Queue(project_id=project.id, name="high-priority", priority=10,
                              concurrency_limit=10, retry_policy_id=policy.id))

        db.session.commit()

        print("Demo data created:")
        print(f"  Login: demo@scheduler.dev / password123")
        print(f"  Project API key: {project.api_key}")
