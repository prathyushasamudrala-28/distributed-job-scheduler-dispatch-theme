import time


def test_register_and_login(client):
    res = client.post("/api/auth/register", json={
        "email": "a@b.com", "password": "password123", "name": "A", "organization_name": "Org A",
    })
    assert res.status_code == 201
    assert "token" in res.get_json()

    res = client.post("/api/auth/login", json={"email": "a@b.com", "password": "password123"})
    assert res.status_code == 200

    res = client.post("/api/auth/login", json={"email": "a@b.com", "password": "wrong"})
    assert res.status_code == 401
    assert res.get_json()["error"]["code"] == "INVALID_CREDENTIALS"


def test_duplicate_email_rejected(client):
    payload = {"email": "dup@b.com", "password": "password123", "name": "A", "organization_name": "Org A"}
    assert client.post("/api/auth/register", json=payload).status_code == 201
    res = client.post("/api/auth/register", json=payload)
    assert res.status_code == 409
    assert res.get_json()["error"]["code"] == "EMAIL_TAKEN"


def test_missing_fields_returns_422(client):
    res = client.post("/api/auth/register", json={"email": "x@y.com"})
    assert res.status_code == 422
    assert res.get_json()["error"]["code"] == "VALIDATION_ERROR"


def test_create_queue_requires_org_membership(client, auth_headers, project):
    res = client.post("/api/queues", json={"project_id": project["id"], "name": "q1"}, headers=auth_headers)
    assert res.status_code == 201
    body = res.get_json()
    assert body["name"] == "q1"
    assert body["concurrency_limit"] == 5  # default


def test_unauthenticated_request_rejected(client, project):
    res = client.post("/api/queues", json={"project_id": project["id"], "name": "q1"})
    assert res.status_code == 401


def test_create_immediate_job(client, auth_headers, queue):
    res = client.post("/api/jobs", json={
        "queue_id": queue["id"], "type": "immediate", "payload": {"task": "noop"},
    }, headers=auth_headers)
    assert res.status_code == 201
    body = res.get_json()
    assert body["status"] == "queued"
    assert body["type"] == "immediate"


def test_create_delayed_job_sets_run_at_in_future(client, auth_headers, queue):
    res = client.post("/api/jobs", json={
        "queue_id": queue["id"], "type": "delayed", "delay_seconds": 60, "payload": {},
    }, headers=auth_headers)
    assert res.status_code == 201
    body = res.get_json()
    assert body["status"] == "scheduled"
    assert body["run_at"] is not None


def test_create_recurring_job_returns_scheduled_definition(client, auth_headers, queue):
    res = client.post("/api/jobs", json={
        "queue_id": queue["id"], "type": "recurring", "cron_expression": "* * * * *", "payload": {},
    }, headers=auth_headers)
    assert res.status_code == 201
    body = res.get_json()
    assert "scheduled_job" in body
    assert body["scheduled_job"]["cron_expression"] == "* * * * *"


def test_invalid_cron_expression_rejected(client, auth_headers, queue):
    res = client.post("/api/jobs", json={
        "queue_id": queue["id"], "type": "recurring", "cron_expression": "not a cron", "payload": {},
    }, headers=auth_headers)
    assert res.status_code == 422


def test_create_batch_job_creates_multiple_jobs(client, auth_headers, queue):
    res = client.post("/api/jobs", json={
        "queue_id": queue["id"], "type": "batch",
        "items": [{"n": 1}, {"n": 2}, {"n": 3}],
    }, headers=auth_headers)
    assert res.status_code == 201
    body = res.get_json()
    assert len(body["jobs"]) == 3
    assert all(j["batch_id"] == body["batch_id"] for j in body["jobs"])


def test_idempotency_key_prevents_duplicate(client, auth_headers, queue):
    payload = {"queue_id": queue["id"], "type": "immediate", "payload": {}, "idempotency_key": "abc-123"}
    res1 = client.post("/api/jobs", json=payload, headers=auth_headers)
    res2 = client.post("/api/jobs", json=payload, headers=auth_headers)
    assert res1.status_code == 201
    assert res2.status_code == 200
    assert res1.get_json()["id"] == res2.get_json()["id"]


def test_retry_only_allowed_on_failed_or_dead_jobs(client, auth_headers, queue):
    res = client.post("/api/jobs", json={
        "queue_id": queue["id"], "type": "immediate", "payload": {},
    }, headers=auth_headers)
    job_id = res.get_json()["id"]
    # freshly-created job is QUEUED, not FAILED/DEAD_LETTER
    retry_res = client.post(f"/api/jobs/{job_id}/retry", headers=auth_headers)
    assert retry_res.status_code == 409
    assert retry_res.get_json()["error"]["code"] == "INVALID_STATE"


def test_cancel_job(client, auth_headers, queue):
    res = client.post("/api/jobs", json={
        "queue_id": queue["id"], "type": "immediate", "payload": {},
    }, headers=auth_headers)
    job_id = res.get_json()["id"]
    cancel_res = client.post(f"/api/jobs/{job_id}/cancel", headers=auth_headers)
    assert cancel_res.status_code == 200
    assert cancel_res.get_json()["status"] == "cancelled"


def test_pause_and_resume_queue(client, auth_headers, queue):
    res = client.post(f"/api/queues/{queue['id']}/pause", headers=auth_headers)
    assert res.get_json()["is_paused"] is True
    res = client.post(f"/api/queues/{queue['id']}/resume", headers=auth_headers)
    assert res.get_json()["is_paused"] is False


def test_job_not_found_returns_404(client, auth_headers):
    res = client.get("/api/jobs/00000000-0000-0000-0000-000000000000", headers=auth_headers)
    assert res.status_code == 404
    assert res.get_json()["error"]["code"] == "NOT_FOUND"


def test_pagination_envelope(client, auth_headers, queue):
    for i in range(3):
        client.post("/api/jobs", json={"queue_id": queue["id"], "type": "immediate", "payload": {}}, headers=auth_headers)
    res = client.get(f"/api/jobs?queue_id={queue['id']}&page=1&page_size=2", headers=auth_headers)
    body = res.get_json()
    assert len(body["data"]) == 2
    assert body["pagination"]["total"] == 3
    assert body["pagination"]["pages"] == 2
