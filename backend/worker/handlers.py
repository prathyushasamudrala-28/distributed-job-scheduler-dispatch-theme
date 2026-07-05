"""
Pluggable job execution logic.

In a real system, this is where you'd dispatch to actual business logic:
send an email, resize an image, call a third-party API, run a report, etc.
For this project, `payload["task"]` selects a handler by name so the
dashboard can demonstrate success, failure, retry, and DLQ flows without
needing external integrations.

To add a real task: write a function `def my_task(payload: dict) -> dict`
and register it in TASK_REGISTRY below.
"""
import random
import time


def task_noop(payload):
    """Always succeeds immediately. Good default / smoke test."""
    return {"message": "no-op complete", "echo": payload}


def task_simulate_work(payload):
    """Sleeps for `duration_seconds` (default 1) to simulate real work."""
    duration = float(payload.get("duration_seconds", 1))
    time.sleep(min(duration, 30))
    return {"message": f"worked for {duration}s"}


def task_flaky(payload):
    """Fails with the probability given in payload['failure_rate']
    (default 0.5). Useful for demoing retries and the Dead Letter Queue."""
    failure_rate = float(payload.get("failure_rate", 0.5))
    if random.random() < failure_rate:
        raise RuntimeError("Simulated transient failure")
    return {"message": "flaky task succeeded"}


def task_always_fail(payload):
    """Always raises. Useful for demoing the Dead Letter Queue quickly."""
    raise RuntimeError(payload.get("error_message", "Simulated permanent failure"))


def task_http_webhook(payload):
    """Example of what a real integration would look like."""
    import urllib.request
    url = payload.get("url")
    if not url:
        raise ValueError("payload.url is required for http_webhook task")
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=10) as resp:
        return {"status_code": resp.status}


TASK_REGISTRY = {
    "noop": task_noop,
    "simulate_work": task_simulate_work,
    "flaky": task_flaky,
    "always_fail": task_always_fail,
    "http_webhook": task_http_webhook,
}


def run_job_handler(job_type: str, payload: dict) -> dict:
    task_name = (payload or {}).get("task", "noop")
    handler = TASK_REGISTRY.get(task_name)
    if not handler:
        raise ValueError(f"Unknown task '{task_name}'. Known tasks: {list(TASK_REGISTRY.keys())}")
    return handler(payload)
