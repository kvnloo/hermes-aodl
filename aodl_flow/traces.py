"""Turn finished experiment ledgers into `aodl.run_record.v1` records.

The record shape and its checks belong to AODL (`aodl_contract.validate_run_record`,
profiles/orchestration-evidence.md). This module only maps five ledger formats onto it:

  escalation   JSONL, one row per task and arm (arm_id, passed, measured_usd, ...)
  arena        JSONL, one row per policy and task (policy_id, verified_pass, total_usd, ...)
  teams-csv    samples.csv from modal-projects/parallel-agent-teams-scaling
  edgebench    one report.json written by `sforge eval`
  table        CSV with one row per run or per arm, for any other experiment (columns: TABLE_COLUMNS)

Records carry no prompts, answers or transcripts. A value the ledger does not hold is null.
An arm this module does not know raises, so a new pattern is never filed under a wrong shape.

  python3 -m aodl_flow.traces escalation ledger.jsonl --ref campaign-1000 > records.jsonl
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Callable, Iterator

SCHEMA_ID = "aodl.run_record.v1"

# arm -> (pattern id, agents, teams, coordination, models). Taken from the runners, not from arm names.
_H, _S = "haiku", "sonnet"
ESCALATION_ARMS = {
    "A0_solo_fast": ("solo", 1, 1, "none", [_H]),
    "A0_haiku_solo": ("solo", 1, 1, "none", [_H]),
    "L4_k1_solo": ("solo", 1, 1, "none", [_H]),
    "A1_retry_k2": ("retry", 1, 1, "sequential", [_H]),
    "L4_base": ("retry", 1, 1, "sequential", [_H]),
    "A2_haiku_repair": ("repair", 1, 1, "sequential", [_H]),
    "A3_sonnet_always": ("repair", 1, 1, "sequential", [_S]),
    "A2_repair_critic": ("repair-critic", 2, 1, "sequential", [_H]),
    "L4_k2_repair": ("repair-critic", 2, 1, "sequential", [_H]),
    # Sonnet always reviews the draft here; only A4 escalates on a failed check.
    "A3_frontier_escalate": ("draft-then-review", 2, 1, "sequential", [_H, _S]),
    "A4_oracle_gated_escalate": ("escalate-on-failure", 2, 1, "escalation", [_H, _S]),
}
# Knob sweeps (training, embedding, contract rows), not orchestration patterns.
ESCALATION_SKIP = frozenset({"L0_base", "L0_k16_thomp", "L0_teach35", "L1_base", "L1_k2_fast", "L2_base", "L2_fid30"})

ARENA_POLICIES = {
    "BottomUpP1Cascade": ("vote-then-escalate", "escalation"),
    "ThreeTierCascade": ("three-tier-cascade", "escalation"),
    "TopDownFrontierOffload": ("plan-then-offload", "lead"),
    "RepoLocalizeAndRace": ("localize-then-race", "escalation"),
}
# Keys inside an arena policy id: roles name a model, settings do not. Any other key raises.
ARENA_ROLES = frozenset({"solver", "proposer", "mid", "escalate", "planner", "offload", "finalizer", "localizer", "residual"})
ARENA_SETTINGS = frozenset({"diffprobe", "stress_probe", "slice_fetch", "v"})
VOTE_SAMPLES = 8  # a lone proposer samples this many answers, then votes
TEAM_ARMS = {"solo": ("solo", "none"), "forum": ("shared-board-team", "shared-board"), "orch": ("lead-workers", "lead")}


class UnknownPattern(ValueError):
    """The ledger names an arm this module has no shape for."""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _count(value: Any) -> int | None:
    """Ledgers write 0 or blank for a count nobody took."""
    n = int(float(value)) if value not in (None, "") else 0
    return n if n > 0 else None


def _num(value: Any) -> float | None:
    if value in (None, ""):
        return None
    x = float(value)
    return x if math.isfinite(x) else None


def _record(run_id, pattern, task, models, outcome, cost, source) -> dict:
    keys = lambda names, values: dict(zip(names, values))  # noqa: E731
    return {
        "schema": SCHEMA_ID,
        "runId": run_id,
        "pattern": keys(("id", "agents", "teams", "coordination"), pattern),
        "contract": None,
        "task": keys(("suite", "id", "split"), task),
        "models": models,
        "outcome": keys(("valid", "passed", "score", "direction", "verifier"), outcome),
        "cost": keys(("usd", "wallSeconds", "tokens", "modelCalls"), cost),
        "source": keys(("kind", "ref", "sha256"), source),
    }


def _jsonl(path: Path) -> Iterator[tuple[dict, str]]:
    for line in path.read_bytes().splitlines():
        if line.strip():
            yield json.loads(line), _sha(line)


def from_escalation(path: Path, ref: str) -> Iterator[dict]:
    for row, sha in _jsonl(path):
        arm = row["arm_id"]
        if arm in ESCALATION_SKIP:
            continue
        if arm not in ESCALATION_ARMS:
            raise UnknownPattern(f"escalation arm {arm!r}")
        *pattern, models = ESCALATION_ARMS[arm]
        failed = bool(row.get("api_failed"))
        yield _record(
            row["exp_id"], pattern, (row["lane_slug"], row["task_id"], row.get("split")), list(models),
            (not failed, None if failed else bool(row["passed"]), None, None, row["oracle_kind"]),
            (_num(row.get("measured_usd")), _num(row.get("measured_wall_sec")), None, _count(row.get("n_model_calls"))),
            ("escalation-ledger", ref, sha))


def from_arena(path: Path, ref: str) -> Iterator[dict]:
    for row, sha in _jsonl(path):
        m = re.fullmatch(r"(\w+)\[(.*)\]", row["policy_id"])
        raw_parts = [p for p in m[2].split(",") if p] if (m and m[2]) else []
        if not m or not raw_parts or any("=" not in p for p in raw_parts):
            raise UnknownPattern(f"arena policy {row['policy_id']!r}")
        args = [p.split("=", 1) for p in raw_parts]
        if any(k not in ARENA_ROLES | ARENA_SETTINGS or not v for k, v in args):
            raise UnknownPattern(f"arena policy {row['policy_id']!r}")
        role_keys = [k for k, _ in args if k in ARENA_ROLES]
        models = list(dict.fromkeys(v for k, v in args if k in ARENA_ROLES))
        if not models:
            raise UnknownPattern(f"arena policy {row['policy_id']!r}")
        n = teams = 1
        if m[1] in ARENA_POLICIES:
            name, how = ARENA_POLICIES[m[1]]
            n = len(models)  # a cascade counts its models, not each model's samples
        elif m[1].endswith("Solo") and len(role_keys) == 1 and role_keys[0] in ("solver", "proposer"):
            name, how = ("solo" if role_keys[0] == "solver" else "vote"), "none"
            if name == "vote":
                n = teams = VOTE_SAMPLES
        else:
            raise UnknownPattern(f"arena policy {row['policy_id']!r}")
        # The same shape with another setting is another policy, so it keeps its own name.
        name += "".join("-" + (k + v if k == "v" else k) for k, v in args if k in ARENA_SETTINGS)
        frontier, small = row.get("frontier_tokens") or 0, row.get("slm_tokens") or 0
        # Every policy but FrontierSolo calls a small model, so 0 there means nobody counted.
        tokens = None if not small and m[1] != "FrontierSolo" else _count(frontier + small)
        usd = _num(row.get("total_usd"))
        wall_ms = _num(row.get("total_wall_ms"))
        if (usd is not None and usd < 0) or (wall_ms is not None and wall_ms < 0):
            raise ValueError(f"negative arena cost for {row['run_id']!r}")
        yield _record(
            row["run_id"], (name, n, teams, how),
            (row["benchmark"], row["task_id"], None), models,
            (True, bool(row["verified_pass"]), None, None, row["oracle_kind"]),
            # total_usd is API spend. Local compute was never priced, so 0 is unknown, not free.
            (usd or None, (wall_ms or 0) / 1000 or None, tokens, None),
            ("arena-receipts", ref, sha))


def from_teams_csv(path: Path, ref: str) -> Iterator[dict]:
    with path.open(newline="", encoding="utf-8") as fh:
        for i, row in enumerate(csv.DictReader(fh)):
            if row["arm"] not in TEAM_ARMS:
                raise UnknownPattern(f"teams arm {row['arm']!r}")
            name, how = TEAM_ARMS[row["arm"]]
            size = int(row["team_size"])
            tokens = sum(_count(row.get(k)) or 0 for k in ("input_tokens", "cache_read_tokens", "output_tokens"))
            score = _num(row["score"])
            yield _record(
                f"teams-{i:05d}", (name, size, 1, how if size > 1 else "none"),
                ("parallel-agent-teams", row["task"], None), [row["model"]],
                (score is not None, None, score, None if score is None else "maximize", "parallel-agent-teams grader"),
                (None, None, _count(tokens), None),
                ("parallel-agent-teams-csv", ref, _sha(json.dumps(row, sort_keys=True).encode())))


def from_edgebench(path: Path, ref: str, *, pattern=("solo", 1, 1, "none"), models=("unknown",)) -> Iterator[dict]:
    """The report does not say what produced the submission, so the caller names the pattern and models."""
    raw = path.read_bytes()
    row = json.loads(raw)
    score, valid = _num(row.get("score")), row.get("valid") is True
    said = re.search(r"\b(lower|higher) is better\b", row.get("summary") or "", re.I)
    if valid and (score is None or not said):
        raise ValueError(f"{path.name}: a valid report needs a score and a stated direction")
    if not said:
        score = None
    yield _record(
        row["submission_id"], pattern, ("edgebench", row["task_id"], None), list(models),
        (valid, None, score, None if score is None else {"lower": "minimize", "higher": "maximize"}[said[1].lower()], "sforge eval"),
        (None, None, None, None), ("edgebench-report", ref, _sha(raw)))


TABLE_COLUMNS = ("run_id", "pattern", "agents", "teams", "coordination", "suite", "task", "split", "models", "valid",
                 "passed", "score", "direction", "verifier", "usd", "wall_seconds", "tokens", "model_calls",
                 "source_kind", "source_sha256")


def from_table(path: Path, ref: str) -> Iterator[dict]:
    """Blank means unknown. `models` is separated by semicolons; `valid` and `passed` are true, false or blank."""
    flag = {"true": True, "false": False, "": None}
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != TABLE_COLUMNS:
            raise ValueError(f"{path.name}: the columns must be {', '.join(TABLE_COLUMNS)}")
        for row in reader:
            valid_raw = (row["valid"] or "").strip().lower()
            if valid_raw not in ("true", "false"):
                raise ValueError(f"{path.name}: valid must be true or false, got {row['valid']!r}")
            passed_raw = (row["passed"] or "").strip().lower()
            if passed_raw not in flag:
                raise ValueError(f"{path.name}: passed must be true, false or blank, got {row['passed']!r}")
            models = [m.strip() for m in row["models"].split(";") if m.strip()]
            if not models:
                raise ValueError(f"{path.name}: models must be non-empty for run {row['run_id']!r}")
            yield _record(
                row["run_id"], (row["pattern"], int(row["agents"]), int(row["teams"]), row["coordination"]),
                (row["suite"], row["task"], row["split"] or None), models,
                (flag[valid_raw], flag[passed_raw], _num(row["score"]), row["direction"] or None, row["verifier"]),
                (_num(row["usd"]), _num(row["wall_seconds"]), _count(row["tokens"]), _count(row["model_calls"])),
                (row["source_kind"], ref, row["source_sha256"]))


IMPORTERS: dict[str, Callable[..., Iterator[dict]]] = {
    "escalation": from_escalation, "arena": from_arena, "teams-csv": from_teams_csv, "edgebench": from_edgebench,
    "table": from_table}


def summarise(records: list[dict]) -> list[dict]:
    """Per suite, split, pattern, size, models and verifier (and per task when scored): runs, pass rate or mean score, and mean cost.

    A mean cost needs every valid run measured. Averaging only the known ones would skew the comparison."""
    scored_tasks = {
        (r["task"]["suite"], r["task"]["id"], r["outcome"]["verifier"])
        for r in records if r["outcome"]["score"] is not None
    }
    groups: dict[tuple, list[dict]] = {}
    for r in records:
        p = r["pattern"]
        is_scored = r["outcome"]["score"] is not None or (
            r["task"]["suite"], r["task"]["id"], r["outcome"]["verifier"]
        ) in scored_tasks
        task = r["task"]["id"] if is_scored else ""  # scores of different tasks do not average
        groups.setdefault((r["task"]["suite"], task, r["task"]["split"] or "", p["id"], p["agents"], "+".join(r["models"]),
                           r["outcome"]["verifier"]), []).append(r)
    mean = lambda xs: sum(xs) / len(xs) if xs else None  # noqa: E731
    out = []
    for (suite, task, split, pid, agents, models, verifier), rs in sorted(groups.items()):
        ok = [r for r in rs if r["outcome"]["valid"]]
        pick = lambda part, key: [r[part][key] for r in ok if r[part][key] is not None]  # noqa: E731
        full = lambda part, key: mean(pick(part, key)) if len(pick(part, key)) == len(ok) else None  # noqa: E731
        out.append({"suite": suite, "task": task or None, "split": split or None, "pattern": pid, "agents": agents, "models": models, "verifier": verifier,
                    "runs": len(rs),
                    "invalid": len(rs) - len(ok), "passRate": mean([float(x) for x in pick("outcome", "passed")]),
                    "meanScore": mean(pick("outcome", "score")),
                    "meanUsd": full("cost", "usd"), "usdRuns": len(pick("cost", "usd")),
                    "meanTokens": full("cost", "tokens"), "tokenRuns": len(pick("cost", "tokens"))})
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Ledger to aodl.run_record.v1 JSONL")
    ap.add_argument("kind", choices=sorted(IMPORTERS))
    ap.add_argument("path", type=Path)
    ap.add_argument("--ref", required=True, help="public name of the source, never a local path")
    ap.add_argument("--pattern", default="solo:1:1:none", help="edgebench only: id:agents:teams:coordination")
    ap.add_argument("--models", default="unknown", help="edgebench only: comma-separated model names")
    ap.add_argument("--summary", action="store_true", help="print one line per pattern instead of records")
    a = ap.parse_args(argv)
    extra = {}
    if a.kind == "edgebench":
        name, agents, teams, how = a.pattern.split(":")
        extra = {"pattern": (name, int(agents), int(teams), how), "models": a.models.split(",")}
    records = list(IMPORTERS[a.kind](a.path, a.ref, **extra))
    for r in summarise(records) if a.summary else records:
        print(json.dumps(r, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
