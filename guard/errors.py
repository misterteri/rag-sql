"""Exception types shared across the guard layer."""


class GuardrailError(Exception):
    """Raised when SQL fails a guard-layer static check.

    ``category`` identifies which check failed, e.g.:
      - ``"parse_error"``: sqlglot could not parse the SQL at all.
      - ``"stacked"``: parsing produced zero or more than one statement
        (this is what kills ``;``-stacked / smuggled statements).
      - ``"non_select"``: the statement is not a pure read-only
        SELECT/UNION/CTE-of-selects shape (DDL, DML, PRAGMA, ATTACH, ...).
    """

    def __init__(self, category: str, message: str = ""):
        super().__init__(message or category)
        self.category = category
