"""Spec §13.3's boundary test: the only node in the whole agent/nodes/
package that imports guard.sandbox (and therefore ever opens a DB
connection) is run_sql.
"""

import ast
from pathlib import Path


def test_only_run_sql_imports_guard_sandbox():
    nodes_dir = Path("agent/nodes")
    offenders = []
    for path in sorted(nodes_dir.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imports_sandbox = any(
            isinstance(node, ast.ImportFrom)
            and node.module is not None
            and node.module.startswith("guard.sandbox")
            for node in ast.walk(tree)
        )
        if imports_sandbox:
            offenders.append(path.name)

    assert offenders == ["run_sql.py"]
