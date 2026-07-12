from dataclasses import dataclass, field


@dataclass(frozen=True)
class GuardrailVerdict:
    allowed: bool
    category: str
    rendered_sql: str | None
    reason: str


@dataclass(frozen=True)
class StageEvent:
    stage: str
    status: str
    payload: dict = field(default_factory=dict)
