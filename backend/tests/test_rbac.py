"""
Tests for role-based access control. The seeded `auth_headers` user is
always an OWNER of their own org (see conftest.py's register flow), so
these tests create a second, lower-privileged member to exercise the
actual permission boundaries.
"""
import pytest
from app.extensions import db
from app.models import OrganizationMember, OrgRole


def _make_member_user(client, org_id, email, role="member"):
    """Registers a brand-new user (which creates their own org) and then
    adds them to the target org at the given role, bypassing the API so
    the test doesn't depend on add_member also being correct."""
    reg = client.post("/api/auth/register", json={
        "email": email, "password": "password123", "name": "Second User",
        "organization_name": "Unused Org",
    })
    user_id = reg.get_json()["user"]["id"]
    token = reg.get_json()["token"]

    from app import create_app
    app = client.application
    with app.app_context():
        db.session.add(OrganizationMember(org_id=org_id, user_id=user_id, role=OrgRole(role)))
        db.session.commit()

    return {"Authorization": f"Bearer {token}"}


def test_owner_can_create_queue(client, auth_headers, project):
    res = client.post("/api/queues", json={"project_id": project["id"], "name": "q1"}, headers=auth_headers)
    assert res.status_code == 201


def test_member_cannot_create_queue(client, auth_headers, project):
    member_headers = _make_member_user(client, project["org_id"], "member1@example.com", role="member")
    res = client.post("/api/queues", json={"project_id": project["id"], "name": "q1"}, headers=member_headers)
    assert res.status_code == 403
    assert res.get_json()["error"]["code"] == "INSUFFICIENT_ROLE"


def test_member_can_view_but_not_pause_queue(client, auth_headers, project, queue):
    member_headers = _make_member_user(client, project["org_id"], "member2@example.com", role="member")
    # can view
    res = client.get(f"/api/queues/{queue['id']}", headers=member_headers)
    assert res.status_code == 200
    # cannot pause
    res = client.post(f"/api/queues/{queue['id']}/pause", headers=member_headers)
    assert res.status_code == 403


def test_admin_can_pause_queue(client, auth_headers, project, queue):
    admin_headers = _make_member_user(client, project["org_id"], "admin1@example.com", role="admin")
    res = client.post(f"/api/queues/{queue['id']}/pause", headers=admin_headers)
    assert res.status_code == 200


def test_member_can_create_job(client, auth_headers, project, queue):
    """Day-to-day job operations are open to any member, not just admins."""
    member_headers = _make_member_user(client, project["org_id"], "member3@example.com", role="member")
    res = client.post("/api/jobs", json={
        "queue_id": queue["id"], "type": "immediate", "payload": {},
    }, headers=member_headers)
    assert res.status_code == 201


def test_member_cannot_rotate_project_api_key(client, auth_headers, project):
    member_headers = _make_member_user(client, project["org_id"], "member4@example.com", role="member")
    res = client.post(f"/api/projects/{project['id']}/rotate-key", headers=member_headers)
    assert res.status_code == 403


def test_only_owner_can_change_roles(client, auth_headers, project):
    admin_headers = _make_member_user(client, project["org_id"], "admin2@example.com", role="admin")
    members_res = client.get(f"/api/organizations/{project['org_id']}/members", headers=auth_headers)
    target = next(m for m in members_res.get_json()["data"] if m["email"] == "admin2@example.com")

    # an admin (not owner) cannot promote/demote others
    res = client.patch(f"/api/organizations/{project['org_id']}/members/{target['membership_id']}",
                        json={"role": "member"}, headers=admin_headers)
    assert res.status_code == 403

    # the owner can
    res = client.patch(f"/api/organizations/{project['org_id']}/members/{target['membership_id']}",
                        json={"role": "member"}, headers=auth_headers)
    assert res.status_code == 200
    assert res.get_json()["role"] == "member"


def test_cannot_remove_the_original_owner(client, auth_headers, project):
    members_res = client.get(f"/api/organizations/{project['org_id']}/members", headers=auth_headers)
    owner_member = members_res.get_json()["data"][0]
    res = client.delete(f"/api/organizations/{project['org_id']}/members/{owner_member['membership_id']}",
                         headers=auth_headers)
    assert res.status_code == 409


def test_non_member_cannot_grant_owner_role(client, auth_headers, project):
    admin_headers = _make_member_user(client, project["org_id"], "admin3@example.com", role="admin")
    res = client.post(f"/api/organizations/{project['org_id']}/members",
                       json={"email": "someone@example.com", "role": "owner"}, headers=admin_headers)
    assert res.status_code == 403
    assert res.get_json()["error"]["code"] == "INSUFFICIENT_ROLE"
