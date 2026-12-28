"""Plans on disk: one JSON file per plan, and one function that says what state each is in.

This runs nothing and schedules nothing. A plan is a HOTL document plus the attempts someone recorded against it.
`state()` is worked out from the file every time it is read, so nothing has to stay running for a stall to show.
See profiles/plan-loop.md.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import socket
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .run_record import SCHEMA_ID, validate_run_record
from .validator import validate

PLAN_SCHEMA = "aodl.plan.v1"
METHODS = json.loads((Path(__file__).parent / "methods.json").read_text(encoding="utf-8"))
BY_ID = {m["id"]: m for m in METHODS["methods"]}
ALIAS = {a: m["id"] for m in METHODS["methods"] for a in (m["id"], *m["aliases"])}
MAX_AGENTS = 64
CLOSED = {"done", "failed", "abandoned", "delivered", "accepted", "cancelled", "parked"}
# States that need someone to act, most urgent first. Everything else is fine as it is.
ATTENTION = ("CORRUPT", "DEAD", "STUCK", "PLATEAU", "WAITING ON A PERSON", "INVALID", "SILENT", "NOT STARTED")
STALE = ("INVALID", "SILENT", "NOT STARTED")  # nobody is working on these; old ones can be closed together


class PlanError(Exception):
    """A request that cannot be carried out. The message says what to do instead."""


def home() -> Path:
    return Path(os.environ.get("AODL_FLOW_HOME") or Path.home() / ".local/state/aodl-flow")


# --- documents ------------------------------------------------------------------------------------------------

def document(plan_id: str, method: str, agents: int, patience: int, checked_by: str, source_hash: str) -> dict:
    """The smallest HOTL 0.2 graph for a method. The checker is always its own node."""
    shape = BY_ID[method]["shape"]
    nodes: list[dict] = []
    edges: list[dict] = []

    def node(ident: str, kind: str, *caps: str) -> str:
        grants = [*caps, "execute"]
        nodes.append({"id": ident, "kind": kind, "capabilities": grants, "authorityCeiling": list(grants),
                      "lifecycle": "declared", "ports": [{"id": "in", "direction": "in", "schema": "Task"},
                                                         {"id": "out", "direction": "out", "schema": "Task"}]})
        return ident

    def edge(relation: str, frm: str, to: str, retries: int = 0) -> None:
        edges.append({"id": f"e-{frm}-{to}-{relation}", "relation": relation, "from": frm, "to": to,
                      "fromPort": "out", "toPort": "in",
                      "delivery": {"order": "ordered", "idempotent": True, "timeoutMs": 60000, "maxRetries": retries},
                      "authority": {"grant": ["execute"], "delegationDepth": 0},
                      "provenance": {"sourceHash": source_hash}})

    kinds, policy, last = ["sequence"], {"fanIn": "all"}, "check"
    node("goal", "task")
    if shape == "person":
        kinds, last = ["human_gate"], "person"
        node("person", "humanGate")
        edge("control", "goal", "person")
    else:
        workers = [node(f"w{i}", "executor") for i in range(1, agents + 1)]
        node("check", "humanGate" if checked_by == "person" else "verifier")
        verify = "control" if checked_by == "person" else "verification"
        if shape in ("solo", "loop", "chain"):
            for frm, to in zip(["goal", *workers], workers):
                edge("dependency", frm, to)
            edge(verify, workers[-1], "check", patience if shape == "loop" else 0)
            if shape == "loop":
                kinds.append("retry")
        elif shape == "lead":
            edge("dependency", "goal", workers[0])
            for w in workers[1:]:
                edge("delegation", workers[0], w)
                edge(verify, w, "check")
            kinds = ["supervisor", "fanout"]
        else:
            for w in workers:
                edge("dependency", "goal", w)
            kinds = ["fanout", "reducer"]
            if shape == "split":
                node("merge", "executor")
                for w in workers:
                    edge("data", w, "merge")
                edge(verify, "merge", "check")
                policy = {"fanIn": "reducer", "reducer": "merge"}
            else:
                for w in workers:
                    edge(verify, w, "check")
                policy = {"fanIn": "reducer", "reducer": "check"}
            if shape == "board":
                node("board", "stateStore", "store")
                for w in workers:
                    edge("data", w, "board")
                    edge("observation", "board", w)
                kinds.append("retry")
        if checked_by == "person":
            kinds.append("human_gate")
    return {"specVersion": "0.2", "graphId": plan_id, "revision": 0,
            "intentGraph": {"nodes": nodes, "edges": edges},
            "policies": {"kinds": kinds, **policy, "dynamic": {"allowed": False, "maxChildren": 0, "maxDepth": 0}},
            "constraints": {"budgets": {"children": agents, "attention": int(last == "person" or checked_by == "person")},
                            "termination": {"on": f"{last}.succeeded"}},
            "provenance": {"source": "aodl-plan", "sourceHash": source_hash}}


def _sha(obj: object) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


# --- files ----------------------------------------------------------------------------------------------------

def path_of(plan_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.:-]{0,127}", plan_id):
        raise PlanError(f"not a plan id: {plan_id!r}")
    return home() / "contracts" / f"{plan_id}.json"


def load(plan_id: str) -> dict:
    p = path_of(plan_id)
    try:
        plan = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise PlanError(f"no plan {plan_id} in {p.parent}. `aodl status --all` lists them") from None
    except ValueError as e:
        raise PlanError(f"{p} is corrupt: {e}. Restore it or delete it") from None
    if not isinstance(plan, dict):
        raise PlanError(f"{p} is corrupt: not a JSON object")
    return plan


def _write(plan: dict) -> None:
    p = path_of(plan["id"])
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(plan, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


@contextmanager
def _locked():
    home().mkdir(parents=True, exist_ok=True)
    with open(home() / ".lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


@contextmanager
def editing(plan_id: str, any_kind: bool = False):
    """Load, change, save under one lock, so two agents recording at once cannot lose an attempt."""
    with _locked():
        plan = load(plan_id)
        if not any_kind and plan.get("schema") != PLAN_SCHEMA:
            raise PlanError(f"{plan_id} was made by a harness plugin, which owns its attempts. "
                            "Here you can only `aodl status` or `aodl close` it")
        if plan.get("status") in CLOSED:
            raise PlanError(f"{plan_id} is already closed ({plan['status']})")
        yield plan
        _write(plan)


def all_plans() -> list[tuple[Path, dict | None, str]]:
    """Every plan file as (path, plan or None, error). A file that cannot be read is returned, never skipped."""
    out: list[tuple[Path, dict | None, str]] = []
    for p in sorted((home() / "contracts").glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(d, dict) or not isinstance(d.get("id"), str):
                raise ValueError("no plan id")
            out.append((p, d, ""))
        except (OSError, ValueError) as e:
            out.append((p, None, str(e)))
    return out


# --- the loop -------------------------------------------------------------------------------------------------

def new_plan(goal: str, method: str, why: str, check: str, checked_by: str, worker: str, agents: int | None,
             patience: int, better: str | None, min_gain: float, start_within: float,
             silent_after: float, parent: str | None, suite: str, models: list[str]) -> dict:
    for name, text in (("goal", goal), ("--why", why), ("--check", check)):
        if not text.strip():
            raise PlanError(f"{name} is empty")
    if method not in BY_ID:
        raise PlanError(f"unknown method {method!r}. Pick one of: {', '.join(BY_ID)}")
    if worker.strip().lower() == checked_by.strip().lower():
        raise PlanError(f"{worker!r} cannot check its own work. Give --checked-by a script, another agent or a person")
    n = agents or BY_ID[method]["agents"]
    if not 1 <= n <= MAX_AGENTS:
        raise PlanError(f"--agents must be 1 to {MAX_AGENTS}")
    if BY_ID[method]["shape"] in ("solo", "loop", "person") and n != 1:
        raise PlanError(f"{method} is one agent. For {n} agents pick another method")
    if BY_ID[method]["shape"] not in ("solo", "loop", "person") and n < 2:
        raise PlanError(f"{method} needs at least 2 agents")
    if patience < 1:
        raise PlanError("--patience must be at least 1")
    now = time.time()
    slug = re.sub(r"[^a-z0-9]+", "-", goal.lower()).strip("-")[:28].strip("-") or "plan"
    with _locked():
        if parent:
            load(parent)
        base = time.strftime("p%m%d-%H%M%S-", time.localtime(now)) + slug
        plan_id, k = base, 1
        while path_of(plan_id).exists():
            k += 1
            plan_id = f"{base}-{k}"
        doc = document(plan_id, method, n, patience, checked_by, _sha([goal, method, n, now]))
        issues = [str(i) for i in validate(doc)]
        if issues:
            raise PlanError("the plan does not validate: " + "; ".join(issues))
        plan = {"schema": PLAN_SCHEMA, "id": plan_id, "created": now, "source": "aodl", "goal": goal,
                "pattern": method, "agents": n, "why": why, "check": check, "checked_by": checked_by,
                "worker": worker, "patience": patience, "better": better, "min_gain": min_gain,
                "start_within": start_within, "silent_after": silent_after, "parent": parent, "suite": suite,
                "models": models, "cwd": os.getcwd(), "revision": 0, "status": "drafted", "valid": True,
                "issues": [], "aodl": doc, "started": None, "attempts": [], "changes": []}
        _write(plan)
    return plan


def start(plan_id: str, by: str, pid: int | None) -> dict:
    with editing(plan_id) as plan:
        plan["started"] = {"t": time.time(), "by": by, "pid": pid, "host": socket.gethostname()}
        plan["status"] = "running"
    return plan


def record(plan_id: str, passed: bool | None, score: float | None, note: str, tokens: int | None,
           broken: bool) -> dict:
    with editing(plan_id) as plan:
        if score is not None and plan["better"] is None:
            raise PlanError("this plan has no --better, so a score has no direction. Record --passed or --failed")
        if not broken and passed is None and score is None:
            raise PlanError("say what the check returned: --passed, --failed, --score N, or --broken "
                            "when the check itself did not run")
        if not plan["started"]:
            plan["started"] = {"t": time.time(), "by": plan["worker"], "pid": None, "host": socket.gethostname()}
        plan["status"] = "running"
        plan["attempts"].append({"t": time.time(), "rev": plan["revision"], "method": plan["pattern"],
                                 "agents": plan["agents"], "valid": not broken, "passed": passed, "score": score,
                                 "tokens": tokens, "note": note})
    return plan


def _improved(plan: dict, a: dict, best: float | None) -> bool:
    if a["score"] is None:
        return a["passed"] is True
    if best is None:
        return True
    gain = best - a["score"] if plan["better"] == "lower" else a["score"] - best
    return gain > plan["min_gain"]


def progress(plan: dict) -> dict:
    """Best score, how many attempts in a row did not improve, and how many changes in a row did not help."""
    best, flat, rev, passed = None, 0, 0, False
    helped: dict[int, bool] = {}
    for a in plan["attempts"]:
        if a["rev"] != rev:  # a change of plan starts a fresh count of ties, but keeps the best so far
            rev, flat = a["rev"], 0
        better = a["valid"] and _improved(plan, a, best)
        helped[rev] = helped.get(rev, False) or better
        flat = 0 if better else flat + 1
        if better and a["score"] is not None:
            best = a["score"]
        passed = passed or a["passed"] is True
    fruitless = 0
    for r in sorted((r for r in helped if r > 0), reverse=True):
        if helped[r]:
            break
        fruitless += 1
    plateau = not passed and plan["revision"] in helped and flat >= plan["patience"]
    return {"best": best, "flat": flat, "fruitless": fruitless, "passed": passed, "plateau": plateau,
            "attempts": len(plan["attempts"])}


def next_move(plan: dict, p: dict) -> str:
    """What a plateau calls for. It widens with each change that did not help."""
    if p["fruitless"] == 0:
        return ("do not retry. Name the bottleneck (specification, observability, knowledge or capability) and change "
                f"the plan: aodl change {plan['id']} --bottleneck B --to METHOD --what \"...\"")
    if p["fruitless"] == 1:
        return ("one change already failed, so widen the loop: look outside this approach (scout, council, another "
                f"model family), then aodl change {plan['id']} --bottleneck B --to METHOD --what \"...\"")
    return (f"{p['fruitless']} changes in a row did not help. Ask a person: aodl brief {plan['id']} "
            "--question \"...\" --help-wanted \"...\"")


def change(plan_id: str, bottleneck: str, to: str | None, what: str, agents: int | None) -> dict:
    if bottleneck not in METHODS["bottlenecks"]:
        raise PlanError(f"--bottleneck must be one of: {', '.join(METHODS['bottlenecks'])}")
    if not what.strip():
        raise PlanError("--what is empty: say what will be different")
    with editing(plan_id) as plan:
        method = to or plan["pattern"]
        if method not in BY_ID:
            raise PlanError(f"unknown method {method!r}. Pick one of: {', '.join(BY_ID)}")
        same = method == plan["pattern"] and agents in (None, plan["agents"])
        if same and bottleneck == "capability":
            raise PlanError("same method and size for a capability bottleneck is a retry. Change --to or --agents")
        if any(c["what"].strip().lower() == what.strip().lower() for c in plan["changes"]):
            raise PlanError("this exact change was already tried")
        n = agents or (plan["agents"] if method == plan["pattern"] else BY_ID[method]["agents"])
        single = BY_ID[method]["shape"] in ("solo", "loop", "person")
        if not 1 <= n <= MAX_AGENTS or single != (n == 1):
            raise PlanError(f"{method} cannot run with {n} agents")
        doc = document(plan["id"], method, n, plan["patience"], plan["checked_by"],
                       _sha([plan["goal"], method, n, what]))
        doc["revision"] = plan["revision"] + 1
        issues = [str(i) for i in validate(doc)]
        if issues:
            raise PlanError("the changed plan does not validate: " + "; ".join(issues))
        plan["changes"].append({"t": time.time(), "bottleneck": bottleneck, "from": plan["pattern"], "to": method,
                                "what": what})
        plan.update(pattern=method, agents=n, revision=plan["revision"] + 1, aodl=doc, status="running")
        plan.pop("brief", None)
    return plan


def brief(plan_id: str, question: str, help_wanted: str) -> tuple[dict, Path]:
    if not question.strip() or not help_wanted.strip():
        raise PlanError("a brief needs an exact --question and the smallest --help-wanted")
    with editing(plan_id) as plan:
        if not plan["attempts"]:
            raise PlanError("nothing was tried yet, so there is no evidence to show anyone")
        p = progress(plan)
        lines = [f"# Help wanted: {plan['goal']}", "", f"**Question:** {question}", "",
                 f"**Smallest useful help:** {help_wanted}", "", f"**Done means:** {plan['check']}", "",
                 f"**Best so far:** {p['best'] if p['best'] is not None else 'never passed'} "
                 f"after {p['attempts']} attempts", "", "## What was tried", ""]
        for rev in range(plan["revision"] + 1):
            if rev:
                c = plan["changes"][rev - 1]
                lines.append(f"- Change {rev} ({c['bottleneck']}): {c['what']}")
            else:
                lines.append(f"- First plan: {plan['why']}")
            for a in (a for a in plan["attempts"] if a["rev"] == rev):
                lines.append(f"  - {a['method']} x{a['agents']}: {result_text(a)}" + (f". {a['note']}" if a["note"] else ""))
        out = home() / "briefs" / f"{plan['id']}.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("\n".join(lines) + "\n", encoding="utf-8")
        plan["brief"] = {"t": time.time(), "path": str(out), "question": question}
        plan["status"] = "waiting"
    return plan, out


def result_text(a: dict) -> str:
    if not a["valid"]:
        return "the check did not run"
    word = {True: "passed", False: "failed", None: ""}[a["passed"]]
    return ", ".join(x for x in (word, f"score {a['score']:g}" if a["score"] is not None else "") if x)


def close(plan_id: str, outcome: str, note: str) -> dict:
    with editing(plan_id, any_kind=True) as plan:
        if plan.get("schema") == PLAN_SCHEMA:
            if outcome == "done" and not any(a["valid"] and (a["passed"] or a["score"] is not None)
                                             for a in plan["attempts"]):
                raise PlanError("no recorded attempt passed or scored, so this is not done. "
                                "Record the check result first, or close --as failed")
            _append_records(run_records(plan))
        plan["status"] = outcome
        plan["closed"] = {"t": time.time(), "note": note}
    return plan


# --- run records ----------------------------------------------------------------------------------------------

COORDINATION = {"solo": "none", "loop": "sequential", "chain": "sequential", "many": "none", "split": "none",
                "lead": "lead", "board": "shared-board", "person": "none"}


def run_records(plan: dict) -> list[dict]:
    """One aodl.run_record.v1 per method that was tried, so failures teach as much as the final success."""
    out = []
    for rev in range(plan["revision"] + 1):
        tries = [a for a in plan["attempts"] if a["rev"] == rev]
        if not tries:
            continue
        ok = [a for a in tries if a["valid"]]
        scores = [a["score"] for a in ok if a["score"] is not None]
        score = (min(scores) if plan["better"] == "lower" else max(scores)) if scores else None
        flags = [a["passed"] for a in ok if a["passed"] is not None]
        tokens = [a["tokens"] for a in tries]
        method, n = tries[-1]["method"], tries[-1]["agents"]
        how = "escalation" if method == "escalate" else COORDINATION[BY_ID[method]["shape"]]
        rec = {"schema": SCHEMA_ID, "runId": f"{plan['id']}/r{rev}",
               "pattern": {"id": method, "agents": n, "teams": n if how == "none" else 1, "coordination": how},
               "contract": {"graphId": plan["id"], "revision": rev, "sha256": _sha(plan["aodl"])}
               if rev == plan["revision"] else None,
               "task": {"suite": plan["suite"], "id": plan["id"], "split": None},
               "models": plan["models"] or ["not recorded"],
               "outcome": {"valid": bool(ok), "passed": any(flags) if flags else None, "score": score,
                           "direction": None if score is None else "minimize" if plan["better"] == "lower" else "maximize",
                           "verifier": plan["check"]},
               "cost": {"usd": None, "wallSeconds": None, "modelCalls": None,
                        "tokens": sum(tokens) if all(tokens) else None},
               "source": {"kind": "aodl-plan", "ref": plan["id"], "sha256": _sha(tries)}}
        issues = validate_run_record(rec)
        if issues:
            raise PlanError("the run record does not validate: " + "; ".join(map(str, issues)))
        out.append(rec)
    return out


def _append_records(records: list[dict]) -> None:
    if records:
        p = home() / "records" / "plans.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.writelines(json.dumps(r, sort_keys=True) + "\n" for r in records)


def read_records() -> tuple[list[dict], list[str]]:
    """All records in <home>/records/*.jsonl, and one problem line per row that is not a valid record."""
    good, bad = [], []
    for p in sorted((home() / "records").glob("*.jsonl")):
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
                issues = validate_run_record(rec)
            except ValueError as e:
                issues = [e]
            if issues:
                bad.append(f"{p.name}:{n}: {issues[0]}")
            else:
                good.append(rec)
    return good, bad


# --- state ----------------------------------------------------------------------------------------------------

def _ago(seconds: float) -> str:
    m = max(0, seconds) / 60
    return f"{m:.0f} min" if m < 90 else f"{m / 60:.0f} h" if m < 48 * 60 else f"{m / 1440:.0f} days"


def _alive(started: dict) -> bool | None:
    if not started.get("pid") or started.get("host") != socket.gethostname():
        return None
    try:
        os.kill(started["pid"], 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def board_cards(ids: list[str]) -> dict[str, tuple[str, list[str]]] | str:
    """{card: (status, unfinished parents)} from the Hermes board, read-only. A string is the reason it failed."""
    db = Path(os.environ.get("HERMES_KANBAN_DB") or Path.home() / ".hermes" / "kanban.db")
    if not db.exists():
        return f"no Hermes board at {db}"
    marks = ",".join("?" * len(ids))
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        try:
            cards = {i: (s, []) for i, s in con.execute(f"select id, status from tasks where id in ({marks})", ids)}
            for child, parent, status in con.execute(
                    "select l.child_id, l.parent_id, t.status from task_links l join tasks t on t.id = l.parent_id "
                    f"where l.child_id in ({marks}) and t.status not in ('done', 'archived')", ids):
                cards[child][1].append(f"{parent} ({status})")
        finally:
            con.close()
    except (sqlite3.Error, KeyError) as e:
        return f"cannot read the Hermes board: {e}"
    return cards


def _plugin_state(c: dict, now: float) -> tuple[str, str]:
    """State of a contract a harness plugin made. It is read from the board, not from the plugin's own flag."""
    status = c.get("status")
    d = c.get("dispatch") if isinstance(c.get("dispatch"), dict) else {}
    if not c.get("valid"):
        return "INVALID", "; ".join(str(i) for i in c.get("issues") or ["no reason saved"])[:160]
    age = now - float(d.get("t") or c.get("created") or 0)
    cards = [x["card"] for x in d.get("cards") or [] if isinstance(x, dict) and x.get("card")]
    if cards:
        seen = board_cards(cards)
        if isinstance(seen, str):
            return "STUCK", seen
        done = [i for i in cards if seen.get(i, ("missing",))[0] in ("done", "archived")]
        if len(done) == len(cards):
            return "DONE", f"all {len(cards)} cards finished"
        left = [i for i in cards if i not in done]
        busy = [i for i in left if seen.get(i, ("missing",))[0] in ("running", "ready", "review")]
        text = f"{len(done)} of {len(cards)} cards done; "
        if busy:
            return "RUNNING", text + f"{len(busy)} active"
        first = left[0]
        state, parents = seen.get(first, ("missing", []))
        outside = [p for p in parents if p.split()[0] not in left]
        return "STUCK", text + f"{first} is {state}" + (f", waiting on {', '.join(outside or parents)}" if parents else "")
    if status == "awaiting-operator":
        return "WAITING ON A PERSON", f"for a pick or a yes, {_ago(age)}"
    if status == "drafted":
        return ("NOT STARTED" if age > 1800 else "DRAFT"), f"planned {_ago(age)} ago, never handed to anyone"
    if age > 3600:
        return "SILENT", f"handed to {d.get('target') or 'nobody'} {_ago(age)} ago, no result came back"
    return "RUNNING", f"handed to {d.get('target') or 'nobody'} {_ago(age)} ago"


def state(plan: dict, now: float | None = None) -> tuple[str, str, str]:
    """(state, why, next move) for any plan file."""
    now = now or time.time()
    if plan.get("status") in CLOSED:
        note = (plan.get("closed") or {}).get("note") or ""
        return plan["status"].upper(), note, ""
    if plan.get("schema") != PLAN_SCHEMA:
        name, why = _plugin_state(plan, now)
        move = {"STUCK": "unblock that card, or close this", "RUNNING": "", "DRAFT": "start it", "DONE": ""}.get(
            name, f"start it again, or aodl close {plan['id']} --as abandoned --note \"...\"")
        return name, why, move
    issues = [str(i) for i in validate(plan.get("aodl"))]
    if issues:
        return "INVALID", "; ".join(issues)[:160], "fix the file or plan again"
    p = progress(plan)
    if plan["status"] == "waiting":
        b = plan["brief"]
        return "WAITING ON A PERSON", f"{_ago(now - b['t'])}: {b['question']}", f"send {b['path']}"
    if not plan["started"]:
        age = now - plan["created"]
        late = age > plan["start_within"] * 60
        return ("NOT STARTED" if late else "DRAFT"), f"planned {_ago(age)} ago", f"aodl start {plan['id']}, or close it"
    best = "" if p["best"] is None else f", best {p['best']:g}"
    if p["passed"]:
        return "PASSED", f"after {p['attempts']} attempts{best}", f"aodl close {plan['id']} --as done"
    if p["plateau"]:
        return "PLATEAU", f"{p['flat']} attempts in a row without progress{best}", next_move(plan, p)
    last = max([plan["started"]["t"], *(a["t"] for a in plan["attempts"]), *(c["t"] for c in plan["changes"])])
    quiet = now - last
    if last == plan["started"]["t"] and _alive(plan["started"]) is False:
        return "DEAD", f"process {plan['started']['pid']} is gone, no result recorded", "record what it left, then start again"
    if quiet > plan["silent_after"] * 60:
        return "SILENT", f"nothing recorded for {_ago(quiet)}", "check the worker, then record or start again"
    return "RUNNING", f"{p['attempts']} attempts{best}, last sign {_ago(quiet)} ago", ""


def overview() -> list[dict]:
    """One row per plan, most urgent first, newest first inside a state."""
    now, rows = time.time(), []
    for p, plan, err in all_plans():
        if plan is None:
            rows.append({"id": p.stem, "state": "CORRUPT", "why": err, "next": f"restore or delete {p}", "goal": "",
                         "method": "", "agents": 0, "created": p.stat().st_mtime, "parent": None})
            continue
        try:
            name, why, move = state(plan, now)
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            name, why, move = "CORRUPT", f"unexpected shape: {type(e).__name__} {e}", f"restore or delete {p}"
        rows.append({"id": plan["id"], "state": name, "why": why, "next": move, "goal": str(plan.get("goal") or ""),
                     "method": plan.get("pattern"), "agents": plan.get("agents"),
                     "created": float(plan.get("created") or 0), "parent": plan.get("parent")})
    order = {s: i for i, s in enumerate((*ATTENTION, "PASSED", "RUNNING", "DRAFT"))}
    return sorted(rows, key=lambda r: (order.get(r["state"], 99), -r["created"]))


def results_by_suite(records: list[dict]) -> list[dict]:
    """Past runs grouped by what they can be compared on: same suite, split and check (and same task for scores)."""
    groups: dict[tuple, dict[tuple, list[dict]]] = {}
    for r in records:
        o, t = r["outcome"], r["task"]
        scored = o["passed"] is None
        key = (t["suite"], t["split"] or "", t["id"] if scored and o["score"] is not None else "", o["verifier"])
        arm = (r["pattern"]["id"], r["pattern"]["agents"], "+".join(r["models"]))
        groups.setdefault(key, {}).setdefault(arm, []).append(r)
    out = []
    for (suite, split, task, _), arms in groups.items():
        rows = []
        for (pattern, agents, models), rs in arms.items():
            ok = [r["outcome"] for r in rs if r["outcome"]["valid"]]
            if not ok:
                rows.append({"pattern": pattern, "agents": agents, "models": models, "n": len(rs), "value": None,
                             "kind": "all invalid", "tokens": None})
                continue
            passes = [o["passed"] for o in ok if o["passed"] is not None]
            values = [float(x) for x in passes] or [o["score"] for o in ok]
            # an invalid run counts as a failure when the measure is a pass rate, and is left out of a mean score
            n = len(rs) if passes else len(ok)
            tokens = [r["cost"]["tokens"] for r in rs]
            rows.append({"pattern": pattern, "agents": agents, "models": models, "n": n, "value": sum(values) / n,
                         "kind": "passed" if passes else ok[0]["direction"],
                         "tokens": sum(tokens) / len(tokens) if all(tokens) else None})
        low = any(r["kind"] == "minimize" for r in rows)
        rows.sort(key=lambda r: (r["value"] is None, (r["value"] or 0) * (1 if low else -1)))
        out.append({"suite": suite, "split": split, "task": task, "arms": rows})
    return out
