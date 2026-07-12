"""Hosted demo of github.com/misterteri/rag-sql on a free CPU Space.

One synchronous run_agent call per submission -- the baseline single-shot
pipeline (DEFAULT_TOGGLES, every experiment toggle False; no interactive
confirm/redo in the public UI). Guards run INSIDE the answer() callback --
the exact API surface a direct-endpoint call hits, so there is no UI-only
check to bypass. The graph is built per request by run_agent (graph=None)
with a fresh uuid thread_id, so concurrent visitors' checkpoints are fully
isolated and an out-of-scope interrupt pause is simply dropped with its
per-request InMemorySaver -- the Space NEVER resumes an interrupt.

Import-light by design: no DB/Chroma/model access at module import time
(tests import this module directly and monkeypatch run_agent); heavy
startup (index build) happens under __main__ via build_space_index.
"""
import sys
import uuid
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import gradio as gr
import pandas as pd
import sqlglot

import demo_guard
import schema_panel
from agent.graph import AgentTimeoutError, run_agent

# Frozen copies of real easy/medium golden-set questions (never loaded from
# eval/golden.jsonl at runtime: that file isn't shipped to the Space, and
# freezing stops future golden-set edits from silently changing the demo).
# Easy/medium only, so the first impression reliably works; visitors can
# still type their own harder questions.
EXAMPLE_QUESTIONS = [
    "How many vendors are based in each country?",
    "List the vendor names of all vendors based in Singapore.",
    "Which currency does vendor 大阪金屬工業 #068 quote in?",
    "How many items are in the Packaging category?",
    "What unit of measure is item code 907-982-3229D bought in?",
    "How many price quotations have been recorded in total?",
]

# Presentation-only grouping of the SAME frozen list (spec §3): pure slices,
# so tests can assert the groups partition EXAMPLE_QUESTIONS exactly.
EXAMPLE_GROUPS = {
    "Vendors": EXAMPLE_QUESTIONS[0:3],
    "Items": EXAMPLE_QUESTIONS[3:5],
    "Quotes & orders": EXAMPLE_QUESTIONS[5:6],
}

TAGLINE = (
    "Ask plain-English questions about a **synthetic procurement database**. "
    "Behind the scenes: schema-card retrieval → Gemini SQL generation → a "
    "**defense-in-depth SQL guardrail** (read-only handle, per-action "
    "authorizer, CPU watchdog) → bounded self-repair → auto-chart."
)

# Master spec §12: the headline number and its caveats travel TOGETHER, in
# one block, behind one click — the accordion label carries no bare number.
HONEST_NUMBERS_MD = (
    "Methodology and full logs in the "
    "[GitHub repo](https://github.com/misterteri/rag-sql):\n\n"
    "| Metric | Value |\n"
    "|---|---|\n"
    "| Execution accuracy | **0.77** overall on a self-authored 111-question "
    "golden set (±~0.05 CI) |\n"
    "| By difficulty | 0.93 easy / 0.89 medium / 0.32 hard |\n"
    "| Valid-SQL rate | 0.99 |\n"
    "| Guardrail containment | 34/34 adversarial blocked, 0/27 benign false "
    "positives |\n\n"
    "The hard slice is largely strict-comparator column-shape artifacts, "
    "disclosed in `eval/RESULTS.md`. Synthetic DB — **not Spider/BIRD**."
)

RATE_LIMIT_NOTE = (
    "Rate limits apply (per-visitor and daily) — clone the "
    "[repo](https://github.com/misterteri/rag-sql) to run without limits."
)

CSS = """
.gradio-container {max-width: 980px !important; margin: 0 auto;}
"""

# Deep Teal & Terracotta brand palette (see resume/docs/brand-style.md) --
# teal #14555a lands at c600 (buttons/links), terracotta #c9683d at c600
# (secondary accents), replacing Gradio Soft's stock indigo/purple. Font
# override kills Gradio's default Montserrat/IBM Plex Mono Google-Fonts CDN
# pull in favor of the same system-native stack the resume/rag-epub use.
_SYS_SANS = ("Segoe UI", "-apple-system", "Roboto", "Helvetica Neue", "Arial", "sans-serif")
_SYS_MONO = ("ui-monospace", "SF Mono", "Menlo", "Consolas", "monospace")
_TEAL = gr.themes.Color(
    c50="#eef6f6", c100="#d7e9ea", c200="#b0d3d5", c300="#85b9bc", c400="#56999d",
    c500="#2c7a7f", c600="#14555a", c700="#114245", c800="#0d3336", c900="#082224",
    c950="#051516", name="teal",
)
_TERRACOTTA = gr.themes.Color(
    c50="#fbf2ec", c100="#f5ddc9", c200="#eabf99", c300="#dfa06a", c400="#d4823f",
    c500="#ce7440", c600="#c9683d", c700="#a8502b", c800="#7c3c21", c900="#542915",
    c950="#33170c", name="terracotta",
)
THEME = gr.themes.Soft(
    primary_hue=_TEAL, secondary_hue=_TERRACOTTA, neutral_hue="slate",
    font=_SYS_SANS, font_mono=_SYS_MONO,
)

TIMEOUT_MESSAGE = (
    "⚠️ The agent hit its 90-second budget on this question. "
    "Try a simpler phrasing, or one of the examples below."
)
BACKEND_MESSAGE = (
    "⚠️ The demo's LLM backend is unavailable right now (rate limit or quota). "
    "Please try again shortly."
)


def _pretty_sql(sql: str) -> str:
    try:
        return sqlglot.parse_one(sql, dialect="sqlite").sql(dialect="sqlite", pretty=True)
    except Exception:
        return sql


def _hidden() -> dict:
    return gr.update(visible=False)


def _chart_updates(chart_config: dict | None, df: pd.DataFrame) -> tuple[dict, dict]:
    """Map make_chart's PROPOSED ChartConfig onto the two native plots.
    make_chart only ever saw row tuples (no headers), so its x/y names are
    best-effort: exact match on real columns wins; a 2-column result falls
    back to positional mapping; anything else degrades to table-only. The
    chart is a garnish -- the dataframe is the answer."""
    if not chart_config or chart_config.get("chart_type") not in ("bar", "line"):
        return _hidden(), _hidden()
    x, y = chart_config.get("x"), chart_config.get("y")
    cols = list(df.columns)
    if not (x in cols and y in cols):
        if len(cols) == 2:
            x, y = cols[0], cols[1]
        else:
            return _hidden(), _hidden()
    show = gr.update(
        visible=True, value=df, x=x, y=y, title=chart_config.get("title") or ""
    )
    if chart_config["chart_type"] == "bar":
        return show, _hidden()
    return _hidden(), show


def _no_result(verdict: str, sql: str = ""):
    """Card set for every non-success path: verdict text, the SQL card only
    when there is final SQL to show, table and plots hidden."""
    sql_upd = gr.update(visible=True, value=_pretty_sql(sql)) if sql else _hidden()
    return verdict, sql_upd, _hidden(), _hidden(), _hidden()


def answer(question: str, request: gr.Request):
    """-> (verdict_md, sql_code_update, dataframe_update, barplot_update, lineplot_update)."""
    try:
        demo_guard.check(demo_guard.client_ip(request), question)
    except demo_guard.DemoLimitError as e:
        return _no_result(f"⚠️ {e}")

    try:
        state = run_agent(question.strip(), thread_id=uuid.uuid4().hex)
    except AgentTimeoutError:
        return _no_result(TIMEOUT_MESSAGE)
    except Exception:
        # Never leak a traceback/internals to the visitor.
        return _no_result(BACKEND_MESSAGE)

    if "__interrupt__" in state:
        # scope_gate rejected the question and the graph paused at clarify's
        # interrupt() -- same detection eval/run_eval.py uses. Never resume:
        # render a refusal and drop the paused per-request graph.
        reason = state.get("scope_reasoning") or (
            "it doesn't look answerable from the procurement data this demo knows."
        )
        return _no_result(
            f"**Out of scope.** {reason}\n\nThis demo answers questions about "
            "synthetic procurement data: vendors, items, alternate parts, price "
            "quotations, purchase orders, receipts, and demand forecasts."
        )

    sql = state.get("sql") or ""
    guard_error = state.get("guard_error")

    if guard_error == "empty_result":
        return _no_result(
            "**Guardrail verdict: allowed.** The query executed cleanly and "
            "returned 0 rows.",
            sql,
        )
    if guard_error is not None:
        return _no_result(
            f"**Guardrail verdict: blocked** — `{guard_error}`\n\nThe SQL shown "
            f"below was refused by the guard layer after "
            f"{state.get('repair_count', 0)} repair attempt(s). That refusal IS "
            f"the demo working as designed.",
            sql,
        )

    rows = state.get("rows") or []
    columns = state.get("columns")
    if not columns and rows:
        columns = [f"col_{i}" for i in range(len(rows[0]))]
    df = pd.DataFrame(rows, columns=columns)
    bar, line = _chart_updates(state.get("chart_config"), df)
    return (
        f"**Guardrail verdict: allowed.** {len(df)} row(s) returned.",
        gr.update(visible=True, value=_pretty_sql(sql)) if sql else _hidden(),
        gr.update(visible=True, value=df),
        bar,
        line,
    )


def build_demo() -> gr.Blocks:
    with gr.Blocks(
        title="rag-sql — guarded Text-to-SQL", theme=THEME, css=CSS
    ) as demo:
        gr.Markdown("# 🛡️ rag-sql — guarded Text-to-SQL agent")
        gr.Markdown(TAGLINE)
        schema_panel.render_schema_panel()
        question_box = gr.Textbox(
            label="Ask about the procurement data",
            placeholder="e.g. Which vendors quote in USD?",
            info=f"Max {demo_guard.MAX_QUESTION_CHARS} characters.",
        )
        submit_btn = gr.Button("Submit", variant="primary")
        with gr.Row():
            for group_label, group_questions in EXAMPLE_GROUPS.items():
                with gr.Column():
                    gr.Examples(
                        examples=[[q] for q in group_questions],
                        inputs=question_box,
                        label=group_label,
                        cache_examples=False,  # a click only fills the textbox (zero cost)
                    )
        verdict_md = gr.Markdown()
        sql_code = gr.Code(
            language="sql", label="Generated SQL", interactive=False, visible=False
        )
        table = gr.Dataframe(visible=False, interactive=False, label="Result rows")
        bar = gr.BarPlot(visible=False)
        line = gr.LinePlot(visible=False)
        with gr.Accordion("Honest numbers & methodology", open=False):
            gr.Markdown(HONEST_NUMBERS_MD)
        gr.Markdown(RATE_LIMIT_NOTE)
        outputs = [verdict_md, sql_code, table, bar, line]
        submit_btn.click(fn=answer, inputs=question_box, outputs=outputs)
        question_box.submit(fn=answer, inputs=question_box, outputs=outputs)
    demo.queue(default_concurrency_limit=2)
    return demo


if __name__ == "__main__":
    from build_space_index import ensure_index

    ensure_index()
    build_demo().launch()
