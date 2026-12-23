import ast
from pathlib import Path
import priority

rows = [
    {"id": "b", "due": "2025-01-01"},
    {"id": "a", "urgent": True},
    {"id": "c", "due": None},
    {"id": "d", "urgent": True, "due": "2025-02-01"},
    {"id": "a", "due": "2025-01-01"},
    {"id": "a", "due": "2025-01-01", "note": 1},
]
assert priority.ordered([]) == []
assert priority.next_job(iter([])) is None
assert priority.ordered(iter(rows)) == [rows[i] for i in (3, 1, 4, 5, 0, 2)]
assert priority.next_job(iter(rows)) is rows[3]
assert priority.next_job(rows[4:]) is rows[4]
tree = ast.parse(Path(priority.__file__).read_text())
functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
assert "priority_key" in functions, "missing shared priority key"
for name, op in (("ordered", "sorted"), ("next_job", "min")):
    calls = [node for node in ast.walk(functions[name]) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Name) and node.func.id == op]
    assert len(calls) == 1
    assert any(kw.arg == "key" and isinstance(kw.value, ast.Name)
               and kw.value.id == "priority_key" for kw in calls[0].keywords)
priority.priority_key = lambda row: row["id"]
assert priority.ordered(rows) == sorted(rows, key=priority.priority_key)
assert priority.next_job(rows) is rows[1]
