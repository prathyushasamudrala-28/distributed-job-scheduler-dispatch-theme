"""
Rate limiting is disabled during the main test run (see conftest.py /
app factory) so the rest of the suite -- especially the concurrency test,
which fires dozens of requests on purpose -- isn't flaky. This file
re-enables it just long enough to prove the limit actually triggers, then
turns it back off and clears counters so it doesn't leak into other tests.
"""
import pytest
from app.extensions import limiter


@pytest.fixture
def rate_limited_client(client):
    limiter.enabled = True
    limiter.reset()
    yield client
    limiter.reset()
    limiter.enabled = False


def test_login_is_rate_limited_after_repeated_attempts(rate_limited_client):
    payload = {"email": "nobody@example.com", "password": "wrong"}
    responses = [rate_limited_client.post("/api/auth/login", json=payload).status_code for _ in range(15)]

    # The first several should be normal 401s (bad credentials); somewhere
    # in there the limiter should kick in and start returning 429 instead.
    assert 401 in responses, "expected ordinary auth failures before the limit kicks in"
    assert 429 in responses, "expected the rate limiter to eventually block repeated login attempts"

    # Once limited, the response should use the app's standard error envelope.
    limited_index = responses.index(429)
    res = rate_limited_client.post("/api/auth/login", json=payload)
    if res.status_code == 429:
        body = res.get_json()
        assert body["error"]["code"] == "RATE_LIMITED"
