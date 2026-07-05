from app.models import RetryPolicy, RetryStrategy


def make_policy(strategy, base=5, max_delay=3600):
    p = RetryPolicy(name="p", strategy=strategy, base_delay_seconds=base, max_delay_seconds=max_delay, max_retries=5)
    return p


def test_fixed_backoff_is_constant():
    p = make_policy(RetryStrategy.FIXED, base=10)
    assert p.compute_delay(1) == 10
    assert p.compute_delay(2) == 10
    assert p.compute_delay(5) == 10


def test_linear_backoff_scales_with_attempt():
    p = make_policy(RetryStrategy.LINEAR, base=5)
    assert p.compute_delay(1) == 5
    assert p.compute_delay(2) == 10
    assert p.compute_delay(3) == 15


def test_exponential_backoff_doubles():
    p = make_policy(RetryStrategy.EXPONENTIAL, base=2)
    assert p.compute_delay(1) == 2
    assert p.compute_delay(2) == 4
    assert p.compute_delay(3) == 8
    assert p.compute_delay(4) == 16


def test_exponential_backoff_respects_cap():
    p = make_policy(RetryStrategy.EXPONENTIAL, base=100, max_delay=500)
    assert p.compute_delay(10) == 500  # would be huge uncapped
