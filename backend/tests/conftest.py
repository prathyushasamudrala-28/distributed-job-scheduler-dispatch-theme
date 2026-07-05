import os
import sys
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("DATABASE_URL", "postgresql://scheduler_user:scheduler_pass@localhost:5432/job_scheduler_test")
os.environ.setdefault("JWT_SECRET", "test-secret")

from app import create_app
from app.extensions import db as _db


@pytest.fixture(scope="session")
def app():
    app = create_app(testing=True)
    with app.app_context():
        _db.drop_all()
        _db.create_all()
    yield app
    with app.app_context():
        _db.drop_all()


@pytest.fixture(autouse=True)
def clean_tables(app):
    """Truncate all tables between tests so each test starts from empty."""
    with app.app_context():
        yield
        for table in reversed(_db.metadata.sorted_tables):
            _db.session.execute(table.delete())
        _db.session.commit()


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def auth_headers(client):
    client.post("/api/auth/register", json={
        "email": "test@example.com", "password": "password123",
        "name": "Test User", "organization_name": "Test Org",
    })
    res = client.post("/api/auth/login", json={"email": "test@example.com", "password": "password123"})
    token = res.get_json()["token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def project(client, auth_headers):
    me = client.get("/api/auth/me", headers=auth_headers).get_json()
    org_id = me["organizations"][0]["id"]
    res = client.post("/api/projects", json={"org_id": org_id, "name": "Test Project"}, headers=auth_headers)
    return res.get_json()


@pytest.fixture
def queue(client, auth_headers, project):
    res = client.post("/api/queues", json={
        "project_id": project["id"], "name": "test-queue", "concurrency_limit": 5,
    }, headers=auth_headers)
    return res.get_json()
