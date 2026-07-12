"""Few-shot example store: the sole source of few-shot SQL examples and of
``FEW_SHOT_TOP_K``.

Background (reproduction guide A3 + part C#4 + trap #5): the original
production system's few-shot bank was 18 flat ``input``/``output`` pairs of
real, non-trivial Oracle 11g SQL (window functions, CTEs, UNION,
alternate-parts joins) tied to concrete item codes. This module reproduces
that density but rewrites every example to valid SQLite syntax (see
``data/few_shot_examples.yaml``), since the target system is SQLite, not
Oracle.

Trap #5 fix: the original defined top-k as a default parameter of ``None``
three call-frames deep, which silently defeated an intended ``top_k=3`` at
the call site. Here ``FEW_SHOT_TOP_K`` is the **single source of truth** --
every consumer of few-shot k (this milestone and later ones) must import and
use this constant rather than re-declaring or defaulting the value anywhere
else.
"""

from __future__ import annotations

import yaml

FEW_SHOT_TOP_K = 3  # single source of truth for few-shot k (no None-defeated default)

_DEFAULT_PATH = "data/few_shot_examples.yaml"


def load_few_shot(path: str = _DEFAULT_PATH) -> list[dict]:
    """Load the few-shot examples as a flat list of ``{"input": str, "output": str}``.

    Opened as utf-8 explicitly so CJK vendor-name literals embedded in example
    SQL round-trip without mangling.
    """
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)
