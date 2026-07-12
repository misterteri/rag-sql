"""Unit tests for the Space's answer() handler (design doc
2026-07-11-hf-space-deployment-design.md §4/§10) -- run_agent is always
monkeypatched, no Gradio server is launched, no network, no key.
"""

import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "space"))
import app
import demo_guard
from agent.graph import AgentTimeoutError


@pytest.fixture(autouse=True)
def fresh():
    demo_guard._reset()


def _req(ip: str):
    return type("Req", (), {"headers": {"x-forwarded-for": ip}, "client": None})()


def _success_state(**overrides):
    state = {
        "sql": "SELECT country, COUNT(*) AS n FROM vendors GROUP BY country",
        "guard_error": None,
        "rows": [("DE", 5), ("SG", 3)],
        "columns": ["country", "n"],
        "chart_config": {"chart_type": "bar", "x": "country", "y": "n", "title": "Vendors by country"},
        "repair_count": 0,
        "scope_reasoning": "",
    }
    state.update(overrides)
    return state


def test_demo_limit_short_circuits_before_run_agent(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("run_agent must not be called on a guard refusal")

    monkeypatch.setattr(app, "run_agent", boom)
    md, df, bar, line = app.answer("x" * (demo_guard.MAX_QUESTION_CHARS + 1), _req("1.1.1.1"))
    assert "too long" in md
    assert df["visible"] is False and bar["visible"] is False and line["visible"] is False


def test_interrupt_renders_refusal(monkeypatch):
    monkeypatch.setattr(
        app, "run_agent",
        lambda *a, **k: {"__interrupt__": ("paused",), "scope_reasoning": "not about procurement data"},
    )
    md, df, bar, line = app.answer("what is the meaning of life?", _req("2.2.2.2"))
    assert "Out of scope" in md
    assert "not about procurement data" in md
    assert df["visible"] is False


def test_guard_error_renders_verdict(monkeypatch):
    monkeypatch.setattr(
        app, "run_agent",
        lambda *a, **k: _success_state(
            guard_error="non_select: only SELECT statements are allowed",
            rows=None, columns=None, chart_config=None, repair_count=3,
        ),
    )
    md, df, bar, line = app.answer("drop the vendors table", _req("3.3.3.3"))
    assert "Guardrail verdict: blocked" in md
    assert "non_select" in md
    assert df["visible"] is False


def test_empty_result_renders_zero_rows_message(monkeypatch):
    monkeypatch.setattr(
        app, "run_agent",
        lambda *a, **k: _success_state(guard_error="empty_result", rows=[], chart_config=None),
    )
    md, df, bar, line = app.answer("vendors on the moon?", _req("4.4.4.4"))
    assert "0 rows" in md
    assert df["visible"] is False


def test_success_builds_dataframe_and_bar_chart(monkeypatch):
    monkeypatch.setattr(app, "run_agent", lambda *a, **k: _success_state())
    md, df, bar, line = app.answer("vendors by country", _req("5.5.5.5"))
    assert "Guardrail verdict: allowed" in md
    assert "SELECT" in md  # the SQL is shown
    assert df["visible"] is True
    assert list(df["value"].columns) == ["country", "n"]
    assert bar["visible"] is True and bar["x"] == "country" and bar["y"] == "n"
    assert line["visible"] is False


def test_timeout_renders_friendly_message(monkeypatch):
    def slow(*a, **k):
        raise AgentTimeoutError("agent exceeded the 90s wall-clock budget")

    monkeypatch.setattr(app, "run_agent", slow)
    md, df, bar, line = app.answer("a very hard question", _req("6.6.6.6"))
    assert "budget" in md
    assert df["visible"] is False


def test_backend_error_renders_friendly_message(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("429 RESOURCE_EXHAUSTED")

    monkeypatch.setattr(app, "run_agent", boom)
    md, df, bar, line = app.answer("anything", _req("7.7.7.7"))
    assert "unavailable" in md
    assert "429" not in md  # no internals leak to the visitor


def test_chart_updates_exact_match():
    df = pd.DataFrame([("DE", 5)], columns=["country", "n"])
    bar, line = app._chart_updates({"chart_type": "line", "x": "country", "y": "n", "title": "t"}, df)
    assert bar["visible"] is False and line["visible"] is True


def test_chart_updates_positional_fallback_on_two_columns():
    df = pd.DataFrame([("DE", 5)], columns=["country", "n"])
    bar, line = app._chart_updates({"chart_type": "bar", "x": "nation", "y": "count", "title": "t"}, df)
    assert bar["visible"] is True and bar["x"] == "country" and bar["y"] == "n"


def test_chart_updates_degrades_to_table_when_unresolvable():
    df = pd.DataFrame([(1, "a", 2.0)], columns=["a", "b", "c"])
    bar, line = app._chart_updates({"chart_type": "bar", "x": "zz", "y": "yy", "title": "t"}, df)
    assert bar["visible"] is False and line["visible"] is False


def test_chart_updates_table_type_hides_both():
    df = pd.DataFrame([("DE", 5)], columns=["country", "n"])
    bar, line = app._chart_updates({"chart_type": "table", "x": "country", "y": "n", "title": "t"}, df)
    assert bar["visible"] is False and line["visible"] is False


def test_examples_are_frozen_and_within_limits():
    assert len(app.EXAMPLE_QUESTIONS) == 6
    assert all(len(q) <= demo_guard.MAX_QUESTION_CHARS for q in app.EXAMPLE_QUESTIONS)
