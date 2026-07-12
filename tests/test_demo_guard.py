"""Tests for the Space's cost/abuse guard (design doc
2026-07-11-hf-space-deployment-design.md §5) -- rag-epub's verified test
shape: autouse reset, monkeypatched constants instead of real sleeps,
distinct fake IPs to isolate the three counters, duck-typed request
objects for the last-forwarded-hop trust logic.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "space"))
import demo_guard
from demo_guard import DemoLimitError, check, client_ip


@pytest.fixture(autouse=True)
def fresh():
    demo_guard._reset()


def test_agreed_constants_pinned():
    # Spec §5.1's derivation table -- 10x headroom under the confirmed
    # Gemini free-tier ceilings. Drift here is a spec change, not a tweak.
    assert demo_guard.DAILY_QUERY_BUDGET == 200
    assert demo_guard.PER_IP_MAX == 5
    assert demo_guard.PER_IP_WINDOW_SEC == 60
    assert demo_guard.GLOBAL_BURST_MAX == 10
    assert demo_guard.GLOBAL_BURST_WINDOW_SEC == 60
    assert demo_guard.MAX_QUESTION_CHARS == 500


def test_empty_question_refused():
    with pytest.raises(DemoLimitError):
        check("1.2.3.4", "   ")


def test_overlong_question_refused():
    with pytest.raises(DemoLimitError):
        check("1.2.3.4", "x" * (demo_guard.MAX_QUESTION_CHARS + 1))


def test_per_ip_rate_limit():
    for _ in range(demo_guard.PER_IP_MAX):
        check("1.2.3.4", "how many vendors are there?")
    with pytest.raises(DemoLimitError, match="Slow down"):
        check("1.2.3.4", "how many vendors are there?")
    check("5.6.7.8", "how many vendors are there?")  # other visitor unaffected


def test_global_daily_budget(monkeypatch):
    monkeypatch.setattr(demo_guard, "DAILY_QUERY_BUDGET", 3)
    for i in range(3):
        check(f"9.9.9.{i}", "q?")  # distinct IPs dodge the per-IP limit
    with pytest.raises(DemoLimitError, match="daily"):
        check("9.9.9.99", "q?")


def test_global_burst_window(monkeypatch):
    monkeypatch.setattr(demo_guard, "GLOBAL_BURST_MAX", 4)
    for i in range(4):
        check(f"10.0.0.{i}", "q?")  # distinct IPs so per-IP never binds
    with pytest.raises(DemoLimitError, match="burst"):
        check("10.0.1.1", "q?")


def test_client_ip_trusts_last_forwarded_hop():
    # HF's own reverse proxy APPENDS the real connecting IP as the LAST hop;
    # the FIRST hop is client-supplied and trivially spoofable
    # (curl -H 'X-Forwarded-For: 8.8.8.8'), so trust the last, never the first.
    class Req:
        headers = {"x-forwarded-for": "203.0.113.7, 10.0.0.1"}
        client = type("C", (), {"host": "10.0.0.1"})()

    assert client_ip(Req()) == "10.0.0.1"

    class Bare:
        headers = {}
        client = type("C", (), {"host": "10.0.0.2"})()

    assert client_ip(Bare()) == "10.0.0.2"
    assert client_ip(None) == "unknown"
