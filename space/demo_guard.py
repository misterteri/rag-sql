"""Cost/abuse guards for the public rag-sql demo. Pure stdlib; all limits
fail closed. Adapted from rag-epub's verified demo_guard (design doc
2026-07-11-hf-space-deployment-design.md §5); no check_generate -- rag-sql
has no second spend surface.

One call type draws down the daily budget: an answer costs 2 guaranteed
Gemini Flash calls (generate_sql, make_chart) + up to REPAIR_RETRY_CAP=3
repair calls = 5 worst-case Flash calls/question (scope_gate is Flash-Lite,
unlimited RPD, never binds). Confirmed free-tier ceilings: Flash 10,000 RPD /
1,000 RPM. DAILY_QUERY_BUDGET=200 -> 1,000 worst-case Flash calls/day =
exactly 10% of the RPD ceiling -- this project's standing
10x-headroom-under-the-binding-ceiling convention (agent/config.py's
GEMINI_RATE_LIMIT_RPM derivation). Per-IP/burst are half rag-epub's values:
each answer is several chained sequential Gemini calls, not one quick call.

Enforcement order (broadest scope first, all fail-closed under one _lock):
daily budget -> global burst window -> per-IP window. Single Gradio CPU
process, so a threading.Lock around read-check-write is sufficient --
Redis/distributed state would solve a problem this deployment doesn't have.
The budget is a ceiling, not a floor: if Gemini's own quota is stricter it
just binds first (the app's backend-unavailable message covers that path).

NOT a content moderator: out-of-scope questions are scope_gate's job and
malicious SQL is guard/parser.py + guard/sandbox.py's job. This module
throttles cost/rate/abuse only.
"""
import threading
import time
from collections import defaultdict, deque

DAILY_QUERY_BUDGET = 200
PER_IP_MAX = 5
PER_IP_WINDOW_SEC = 60
GLOBAL_BURST_MAX = 10
GLOBAL_BURST_WINDOW_SEC = 60
MAX_QUESTION_CHARS = 500

_lock = threading.Lock()
_day = None
_today_count = 0
_ip_hits: dict = defaultdict(deque)
_global_hits: deque = deque()


class DemoLimitError(Exception):
    """Refusal; the message is shown to the visitor."""


def client_ip(request) -> str:
    """Visitor IP behind the HF Spaces reverse proxy. Trust the LAST
    X-Forwarded-For hop -- the one HF's own proxy appends -- NOT the first,
    which is client-supplied and trivially spoofable. Falls back to the
    direct peer."""
    if request is None:
        return "unknown"
    fwd = (request.headers or {}).get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[-1].strip()
    client = getattr(request, "client", None)
    return getattr(client, "host", "unknown")


def _reset() -> None:
    global _day, _today_count
    with _lock:
        _day, _today_count = None, 0
        _ip_hits.clear()
        _global_hits.clear()


def check(ip: str, question: str) -> None:
    global _day, _today_count
    q = (question or "").strip()
    if not q:
        raise DemoLimitError("Please enter a question.")
    if len(q) > MAX_QUESTION_CHARS:
        raise DemoLimitError(f"Question too long (max {MAX_QUESTION_CHARS} characters).")
    with _lock:
        now = time.time()
        day = time.strftime("%Y-%m-%d", time.gmtime(now))
        if day != _day:
            _day, _today_count = day, 0
        if _today_count >= DAILY_QUERY_BUDGET:
            raise DemoLimitError(
                "This public demo hit its daily query budget. "
                "Clone the repo to run it locally without limits 🙂")
        while _global_hits and _global_hits[0] <= now - GLOBAL_BURST_WINDOW_SEC:
            _global_hits.popleft()
        if len(_global_hits) >= GLOBAL_BURST_MAX:
            raise DemoLimitError(
                "The demo is handling a burst of traffic right now — "
                "please try again in a minute.")
        hits = _ip_hits[ip]
        while hits and hits[0] <= now - PER_IP_WINDOW_SEC:
            hits.popleft()
        if len(hits) >= PER_IP_MAX:
            raise DemoLimitError(
                f"Slow down — max {PER_IP_MAX} questions per minute per visitor.")
        hits.append(now)
        _global_hits.append(now)
        _today_count += 1
