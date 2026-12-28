"""Fail-closed check for `aodl.run_record.v1`: one finished run of one orchestration pattern.

A record is evidence about a run. It is not a HOTL document and adds no HOTL field.
See profiles/orchestration-evidence.md.
"""

from __future__ import annotations

import math
import re

from .validator import Issue

SCHEMA_ID = "aodl.run_record.v1"
COORDINATION = ("none", "sequential", "shared-best", "shared-board", "lead", "escalation")
DIRECTIONS = ("maximize", "minimize")
ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")

SHAPE = {
    "record": ("schema", "runId", "pattern", "contract", "task", "models", "outcome", "cost", "source"),
    "pattern": ("id", "agents", "teams", "coordination"),
    "contract": ("graphId", "revision", "sha256"),
    "task": ("suite", "id", "split"),
    "outcome": ("valid", "passed", "score", "direction", "verifier"),
    "cost": ("usd", "wallSeconds", "tokens", "modelCalls"),
    "source": ("kind", "ref", "sha256"),
}


def _closed(value: object, name: str, issues: list[Issue]) -> dict[str, object] | None:
    if not isinstance(value, dict):
        issues.append(Issue("type", f"{name} must be an object"))
        return None
    keys = SHAPE[name]
    extra = sorted(str(k) for k in value if k not in keys)
    missing = [k for k in keys if k not in value]
    if extra:
        issues.append(Issue("closed", f"{name} has unknown fields {extra}"))
    if missing:
        issues.append(Issue("required", f"{name} is missing {missing}; write null for a value nobody measured"))
        return None
    return value


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _int(value: object, low: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= low


def _number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(value)


def validate_run_record(doc: object) -> list[Issue]:
    issues: list[Issue] = []
    rec = _closed(doc, "record", issues)
    if rec is None:
        return issues
    if rec["schema"] != SCHEMA_ID:
        issues.append(Issue("schema", f"schema must be {SCHEMA_ID}"))
    if not _text(rec["runId"]):
        issues.append(Issue("type", "runId must be a nonempty string"))

    pattern = _closed(rec["pattern"], "pattern", issues)
    if pattern is not None:
        if not isinstance(pattern["id"], str) or not ID_RE.match(pattern["id"]):
            issues.append(Issue("pattern", "pattern.id must be a lowercase id"))
        agents, teams, how = pattern["agents"], pattern["teams"], pattern["coordination"]
        counts = _int(agents, 1) and _int(teams, 1)
        if not counts:
            issues.append(Issue("pattern", "pattern.agents and pattern.teams must be integers of at least 1"))
        elif teams > agents:
            issues.append(Issue("pattern", "pattern.teams cannot exceed pattern.agents"))
        if not isinstance(how, str) or how not in COORDINATION:
            issues.append(Issue("pattern", f"unknown coordination {how!r}"))
        elif counts:
            talks = how in ("shared-best", "shared-board", "lead")
            if talks and agents == teams:
                issues.append(Issue("pattern", f"coordination {how} needs a team of at least 2 agents"))
            if how == "none" and agents != teams:
                issues.append(Issue("pattern", "agents that share nothing are separate teams: set teams equal to agents"))

    if rec["contract"] is not None:
        contract = _closed(rec["contract"], "contract", issues)
        if contract is not None:
            if not _text(contract["graphId"]) or not _int(contract["revision"], 0):
                issues.append(Issue("contract", "contract needs a graphId and a revision"))
            if not isinstance(contract["sha256"], str) or not SHA_RE.match(contract["sha256"]):
                issues.append(Issue("contract", "contract.sha256 must be a lowercase SHA-256"))

    task = _closed(rec["task"], "task", issues)
    if task is not None:
        if not _text(task["suite"]) or not _text(task["id"]):
            issues.append(Issue("task", "task.suite and task.id must be nonempty strings"))
        if task["split"] is not None and not _text(task["split"]):
            issues.append(Issue("task", "task.split must be a nonempty string or null"))

    models = rec["models"]
    if not isinstance(models, list) or not models or not all(_text(m) for m in models):
        issues.append(Issue("models", "models must be a nonempty array of model names"))

    outcome = _closed(rec["outcome"], "outcome", issues)
    if outcome is not None:
        if not isinstance(outcome["valid"], bool):
            issues.append(Issue("outcome", "outcome.valid must be true or false"))
        if outcome["passed"] is not None and not isinstance(outcome["passed"], bool):
            issues.append(Issue("outcome", "outcome.passed must be true, false or null"))
        score, direction = outcome["score"], outcome["direction"]
        if score is not None and not _number(score):
            issues.append(Issue("outcome", "outcome.score must be a finite number or null"))
        if direction is not None and direction not in DIRECTIONS:
            issues.append(Issue("outcome", f"unknown direction {direction!r}"))
        if (score is None) != (direction is None):
            issues.append(Issue("outcome", "a score needs a direction, and a direction needs a score"))
        if outcome["valid"] is True and score is None and outcome["passed"] is None:
            issues.append(Issue("outcome", "a valid run needs passed or score"))
        if outcome["valid"] is False and outcome["passed"] is True:
            issues.append(Issue("outcome", "an invalid run cannot pass"))
        if not _text(outcome["verifier"]):
            issues.append(Issue("outcome", "outcome.verifier must name what judged the run"))

    cost = _closed(rec["cost"], "cost", issues)
    if cost is not None:
        for key in ("usd", "wallSeconds"):
            if cost[key] is not None and (not _number(cost[key]) or cost[key] < 0):
                issues.append(Issue("cost", f"cost.{key} must be a nonnegative number or null"))
        for key in ("tokens", "modelCalls"):
            if cost[key] is not None and not _int(cost[key], 1):
                issues.append(Issue("cost", f"cost.{key} must be a positive integer, or null when nobody counted"))

    source = _closed(rec["source"], "source", issues)
    if source is not None:
        if not _text(source["kind"]) or not _text(source["ref"]):
            issues.append(Issue("source", "source.kind and source.ref must be nonempty strings"))
        elif source["ref"].startswith(("/", "~", "file:")):
            issues.append(Issue("source", "source.ref must not be a local path"))
        if not isinstance(source["sha256"], str) or not SHA_RE.match(source["sha256"]):
            issues.append(Issue("source", "source.sha256 must be a lowercase SHA-256 of the source row"))
    return issues
