"""One task-specific instruction block, selected without another model call."""

from .config import require

WORKFLOWS = {
    "vanilla": "",
    "implementation": "Inspect the affected interface and its closest tests first. "
    "Implement the smallest complete change and run focused checks.",
    "scoped-fix": "Inspect the target and nearest caller. Use apply_patch and one focused "
    "smoke check. The independent grader runs separately.",
    "debugging": "Find a local reproduction. Test one plausible cause at a time, and use "
    "new evidence before retrying a failed approach. Verify the original failure and a regression.",
    "refactoring": "Identify observable behavior and its existing checks first. "
    "Preserve that behavior, apply the requested structural change, and rerun the checks.",
    "architecture": "Inspect existing boundaries and callers. Record the constraints, "
    "viable options and chosen trade-offs in the requested artifact.",
    "testing": "Identify uncovered behavior and add deterministic cases for normal, edge "
    "and regression paths. Check that the cases distinguish correct and incorrect behavior.",
    "review": "Read the affected diff and callers. Prioritize concrete correctness and "
    "test gaps with file locations and evidence. Record findings in the requested artifact.",
    "exploration": "Search for named entry points first, follow the closest callers, and "
    "record file-level evidence and remaining unknowns in the requested artifact.",
}
CATEGORIES = {
    "bug_fix": "debugging",
    "integration": "debugging",
    "validation": "testing",
    "refactor": "refactoring",
    "architecture": "architecture",
    "review": "review",
    "exploration": "exploration",
    "testing": "testing",
}
LEVELS = ("economy", "balanced", "intensive")


def workflow(task, name):
    if name == "auto":
        name = CATEGORIES.get(task.get("category"), "implementation")
        if (
            task.get("category") == "bug_fix"
            and len(task.get("allowed_paths", ())) == 1
            and task.get("difficulty") not in ("medium", "hard")
        ):
            name = "scoped-fix"
    require(name in WORKFLOWS, "unknown workflow")
    return name, WORKFLOWS[name]


def validate_routing(mapping):
    require(
        isinstance(mapping, dict)
        and all(
            isinstance(name, str) and name and tier in LEVELS for name, tier in mapping.items()
        ),
        "routing must map task categories to intelligence levels",
    )
    return mapping


def level(task, risk="auto", routing=None):
    if risk == "auto" and routing and task.get("category") in routing:
        return routing[task["category"]]
    if risk == "auto":
        high = (
            task.get("category") in {"architecture", "review"} or task.get("difficulty") == "hard"
        )
        medium = (
            task.get("category") in {"integration", "refactor"}
            or task.get("difficulty") == "medium"
        )
        risk = "high" if high else "medium" if medium else "low"
    require(risk in ("low", "medium", "high"), "invalid risk")
    return dict(zip(("low", "medium", "high"), LEVELS))[risk]
