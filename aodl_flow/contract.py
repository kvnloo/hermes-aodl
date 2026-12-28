"""Phrase -> AODL contract: pick a pattern, build the hotl-0.2 graph, validate it with kvnloo/aodl's fail-closed
validator, compile it with the Hermes dry-run compiler, attach the user's say-points, store it.

The spec is the exact copy of kvnloo/aodl in `_spec/` (tests/test_bundled_spec.py compares the two), unless config
`aodl_root` or $AODL_ROOT names a checkout. A path that is named but wrong is an error, never a silent fallback.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import time
from pathlib import Path

from . import patterns, say, topology, workflows
from .ir import Graph, safe_id, sha256
from .parse import Request, parse

BUNDLED_SPEC = Path(__file__).resolve().parent / "_spec"


def find_aodl_root(configured: str = "") -> str:
    """Where the spec is: explicit config, then $AODL_ROOT, then the bundled copy."""
    named = configured or os.environ.get("AODL_ROOT", "")
    root = Path(named).expanduser().resolve() if named else BUNDLED_SPEC
    if not (root / "aodl_contract" / "validator.py").exists():
        raise FileNotFoundError(f"AODL spec not found at {root}. Fix or clear plugins.entries.aodl.settings.aodl_root "
                                "and $AODL_ROOT; with both empty the bundled copy is used")
    return str(root)


# XDG state dir: contracts, events, taste memory, dream rounds, optional say-policy override
STORE = Path(os.environ.get("AODL_FLOW_HOME", str(Path.home() / ".local/state/aodl-flow")))


# --- spec access ----------------------------------------------------------------------------------------------

def _use_spec(root: str) -> Path:
    """Make `import aodl_contract` mean the spec at this root."""
    r = Path(find_aodl_root(root))
    loaded = sys.modules.get("aodl_contract")
    if loaded and Path(loaded.__file__).resolve().parent.parent != r:
        for name in [m for m in sys.modules if m.split(".")[0] == "aodl_contract"]:
            del sys.modules[name]
    if sys.path[:1] != [str(r)]:
        sys.path[:] = [str(r), *(p for p in sys.path if p != str(r))]
    return r


def shared(root: str = ""):
    """The harness-neutral aodl command as a module: the methods guide, past results and the status view."""
    _use_spec(root)
    from aodl_contract import tool  # noqa: PLC0415
    return tool


def _load_spec(root: str):
    """Return (validate, compile_document) from the AODL spec, or raise with a plain reason."""
    r = _use_spec(root)
    from aodl_contract import validate  # noqa: PLC0415
    spec = importlib.util.spec_from_file_location("aodl_hermes_compiler", r / "compiler" / "hermes.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(mod)
    return validate, mod.compile_document


# --- pattern choice -------------------------------------------------------------------------------------------

def choose(req: Request, decision: dict, wf: dict | None = None) -> tuple[str, str]:
    """(pattern id, why). The user's words win; then taste; then a strong workflow-dictionary match; then size."""
    if req.pattern:
        p = patterns.get(req.pattern)
        if not p.runnable:
            return p.fallback, (f"you said '{req.pattern_said or p.name}'; the Hermes compiler stops on "
                                f"{p.id} ({p.source}), so this runs as {patterns.get(p.fallback).name}")
        if req.pattern == "best_of_n" and decision["taste"]:
            return "dream_loop", f"you said '{req.pattern_said}' on a taste call -> dream loop (you pick)"
        return req.pattern, f"you said '{req.pattern_said or p.name}'"
    if decision["taste"]:
        return "dream_loop", f"taste call ({req.taste or 'you want to pick'}) -> render variants, you pick"
    if wf and wf.get("match") == "strong" and wf.get("pattern") in patterns.PATTERNS:
        wp = patterns.get(wf["pattern"])
        pid = wp.id if wp.runnable else wp.fallback
        solo_vs_many = pid == "solo" and (req.many or (req.agents or 1) > 1)
        if not solo_vs_many and pid != "dream_loop":
            return pid, (f"'{wf['hit']}' is the {wf['name']} workflow (owner {wf.get('owner')}) -> "
                         f"{patterns.get(pid).name}")
    if req.agents is None and req.many:
        return "fanout", (f"you said '{next((s for s in req.said if s), 'agents')}' (agents, no number) -> swarm of "
                          f"{default_agents(req, 'fanout')}, never one agent")
    n = req.agents or 1
    if n == 1:
        return "solo", "no pattern named, one agent -> solo + check"
    return "fanout", f"no pattern named, {n} agents -> split into independent parts + merge"


LIVE = Path(os.environ.get("AODL_ROUTING_LIVE", str(Path.home() / ".local/state/routing/live.json")))
FANOUT_DEFAULT = 3


def _live_cap() -> int:
    """Largest positive max_workflow_agents across routing lanes (live.json), 0 when unknown/none."""
    try:
        d = json.loads(Path(os.environ.get("AODL_ROUTING_LIVE", str(LIVE))).read_text())
    except (OSError, ValueError):
        return 0
    vals = []

    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k == "max_workflow_agents" and isinstance(v, (int, float)) and not isinstance(v, bool):
                    vals.append(int(v))
                else:
                    walk(v)
    walk(d)
    return max([v for v in vals if v > 0], default=0)


def default_agents(req: Request, pid: str) -> int:
    """The user's number wins. A swarm with no number = min(3, live cap if > 0 else 3). Else the pattern default."""
    if req.agents:
        return req.agents
    if pid == "fanout":
        cap = _live_cap()
        return min(FANOUT_DEFAULT, cap) if cap > 0 else FANOUT_DEFAULT
    return patterns.get(pid).default_n


# --- build ----------------------------------------------------------------------------------------------------

def _gate_tail(g: Graph, decision: dict) -> None:
    """Always-ask actions get one humanGate after the last checker (review is a verifier; the gate is the user)."""
    if not decision["gates"] or any(n["kind"] == "humanGate" for n in g.nodes):
        return
    last = next((n["id"] for n in reversed(g.nodes) if n["kind"] == "verifier"), g.nodes[-1]["id"])
    g.node("operator", "humanGate", "you: one yes/no for " + ", ".join(decision["gates"]))
    g.edge("control", last, "operator")


def build(text: str, agents: int | None = None, pattern: str | None = None, outcome: str | None = None,
          harness: str | None = None, aodl_root: str = "", source: str = "chat",
          workflows_path: str = "", tiers: list[dict] | None = None,
          max_agents: int = patterns.MAX_AGENTS, max_depth: int = patterns.MAX_TREE_DEPTH) -> dict:
    # first, and outside any try: a contract nobody could check must not be saved as a normal draft
    validate, compile_document = _load_spec(aodl_root)
    req = parse(text, agents=agents, pattern=pattern, outcome=outcome, tiers=tiers)
    if harness:
        req.harness = harness
    decision = say.decide(text, req.taste, req.wants_pick, req.hands_off)
    try:
        wf = workflows.match(text, workflows_path)
    except Exception:  # noqa: BLE001 - the dictionary is advice; a broken copy must never stop a contract
        wf = None
    pid, why = choose(req, decision, wf)
    if pid == "dream_loop" and not decision["taste"] and not req.hands_off:
        # saying "dream loop" is itself asking to pick: the loop's humanGate is the point
        decision["taste"] = True
        decision["attention"] += 1
        decision["why"] = [w for w in decision["why"] if not w.startswith("reversible")] + [
            f"dream loop -> you pick among <= {decision['max_variants']} rendered variants on TV/phone, "
            "or annotate by voice"]
    pat = patterns.get(pid)
    if req.tiers:
        tree_info = patterns.normalize_tiers(req.tiers, max_leaves=max_agents, max_depth=max_depth)
        n = tree_info["total_leaves"]
    else:
        if req.agents is not None:
            patterns.check_agent_bounds(req.agents, max_agents=max_agents)
        n = default_agents(req, pid)
        if pid == "dream_loop":
            n = min(req.agents or decision["default_variants"], decision["max_variants"])
        patterns.check_agent_bounds(n, max_agents=max_agents)
    created = time.time()
    cid = safe_id(time.strftime("c%m%d-%H%M%S", time.localtime(created)) + "-" + pid, "c")
    src_hash = sha256({"text": text, "pattern": pid, "n": n, "tiers": req.tiers, "t": int(created)})
    g = Graph(cid, f"aodl-flow:{source}", src_hash)
    built = pat.build(
        g, n, req.harness, decision["taste"],
        tiers=req.tiers or None, model=req.model,
        max_agents=max_agents, max_leaves=max_agents, max_depth=max_depth,
    )
    _gate_tail(g, decision)
    if decision["attention"]:
        built.constraints["budgets"]["attention"] = max(built.constraints["budgets"].get("attention", 0),
                                                        decision["attention"])
    doc = g.doc(built.policies, built.constraints)

    plan, compile_issues = None, []
    issues = [str(i) for i in validate(doc)]
    if not issues:
        plan, ci = compile_document(doc)
        compile_issues = [str(i) for i in ci]

    goal = text  # the user's whole sentence is the job; an "I want ..." clause is an acceptance check, not the goal
    history = ""
    if decision["taste"]:
        from .feedback import taste_context  # noqa: PLC0415 - feedback imports this module
        past = taste_context(req.taste, 5)
        if past:
            history = "\nThe user's recent picks here (newest first): " + " | ".join(
                f"picked {','.join(r['picked']) or '-'}: {r['words'] or 'no notes'}" for r in past)[:600]
    lanes = []
    for ln in built.lanes:
        brief = _brief(goal, ln, pid, n)
        if history and ln["role"] in ("candidate", "critic"):
            brief += history
        lanes.append({**ln, "label": g.labels.get(ln["node"], ln["node"]), "brief": brief})
    contract = {
        "id": cid, "created": created, "source": source, "utterance": text, "goal": text, "request": req.as_dict(),
        "pattern": pid, "pattern_name": pat.name, "pattern_plain": pat.plain, "why": why, "agents": n,
        "model": req.model, "harness": req.harness, "placement": built.placement, "tree": built.tree,
        "outcome": req.outcome,
        "acceptance": _acceptance(req, decision),
        "say": decision, "notes": built.notes,
        "valid": not issues and not compile_issues, "issues": issues + compile_issues,
        "aodl": doc, "plan": plan, "lanes": lanes, "revision": 0, "status": "drafted", "feedback": [],
        "topology": topology.pick(pid, doc, find_aodl_root(aodl_root)),
        "workflow": workflows.brief(wf),
    }
    save(contract)
    return contract


def _brief(goal: str, ln: dict, pid: str, n: int) -> str:
    role = ln["role"]
    if role == "candidate":
        return (f"{goal}\nYou are one of {n} independent variants ({ln['title']}). Make yours distinct; do not "
                "copy the obvious default. End with a rendered artifact path (image/video/URL) and a one-line pitch.")
    if role == "critic":
        return (f"{goal}\nCheck every candidate/output against the acceptance checks and the user's past taste picks. "
                "Reject broken renders. Rank the rest with one line of reason each. Do not pick for the user on taste.")
    if role == "synth":
        return f"{goal}\nMerge the parts into one result; resolve conflicts; list anything left undone."
    if role == "scout":
        return f"{goal}\nResearch one source family ({ln['title']}); return cited findings only."
    if role == "gate":
        return "The user decides here (pick / annotate / yes-no). Not an agent lane."
    return f"{goal}\n{ln['title']}: do this part end to end and prove it with real output."


def _acceptance(req: Request, decision: dict) -> list[str]:
    out = []
    if req.outcome:
        out.append(req.outcome)
    out.append("result shown on the TV and in Dash with proof (screenshot/log/URL), not a claim")
    if decision["taste"]:
        out.append("The user picked a variant or said what to change (their words saved to taste memory)")
    if decision["gates"]:
        out.append("The user answered one batched yes/no before: " + ", ".join(decision["gates"]))
    return out


# --- store ----------------------------------------------------------------------------------------------------

def _path(cid: str) -> Path:
    return STORE / "contracts" / f"{cid}.json"


def save(contract: dict) -> None:
    p = _path(contract["id"])
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(contract, indent=1, ensure_ascii=False))
    tmp.replace(p)
    with open(STORE / "events.jsonl", "a") as f:
        f.write(json.dumps({"t": time.time(), "ev": "contract.saved", "id": contract["id"],
                            "status": contract["status"], "rev": contract["revision"]}) + "\n")


def _log_event(ev: str, **kw) -> None:
    STORE.mkdir(parents=True, exist_ok=True)
    with open(STORE / "events.jsonl", "a") as f:
        f.write(json.dumps({"t": time.time(), "ev": ev, **kw}) + "\n")


def load(cid: str) -> dict:
    return json.loads(_path(cid).read_text())


def latest(n: int = 10) -> list[dict]:
    """Newest contracts this plugin made. Plans from the aodl command and unreadable files are in the shared status."""
    d = STORE / "contracts"
    if not d.exists():
        return []
    out = []
    for f in sorted(d.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        if len(out) == n:
            break
        try:
            c = json.loads(f.read_text())
        except ValueError:
            continue
        if isinstance(c, dict) and "say" in c:
            out.append(c)
    return out


def summary(c: dict) -> str:
    """Plain-language, phone-sized."""
    gates = c["say"]["gates"]
    model_tag = f" ({c['model']})" if c.get("model") else ""
    lines = [f"{c['pattern_name']} x{c['agents']}{model_tag} — {c['why']}",
             f"  what it means: {c['pattern_plain']}",
             f"  your say: " + "; ".join(c["say"]["why"])]
    work = [l for l in c["lanes"] if l["role"] != "gate"]
    if len(work) > 12:
        shown = [l["title"] for l in work[:5]] + [f"... (+{len(work) - 6} more)"] + [work[-1]["title"]]
        lines.append("  lanes: " + ", ".join(shown))
    else:
        lines.append("  lanes: " + ", ".join(l["title"] for l in work))
    tree = c.get("tree")
    if tree:
        t_parts = [f"{t['total_instances']}x {(t.get('model') + ' ') if t.get('model') else ''}{t['role']}"
                   for t in tree.get("tiers") or []]
        lines.append(f"  tree (depth {tree['depth']}, {tree['total_agents']} total / {tree['total_leaves']} leaves): "
                     + " -> ".join(t_parts))
    pl = c.get("placement") or {}
    if pl.get("note"):
        lines.append("  " + pl["note"])
    wf = c.get("workflow")
    if wf and wf.get("match") == "strong":
        lines.append(f"  workflow: {wf['name']} (owner {wf.get('owner')}; skills "
                     + (", ".join(wf.get("skills") or []) or "none listed") + ")")
    if gates:
        lines.append("  waits for your yes/no before: " + ", ".join(gates))
    lines.append("  AODL check: " + ("valid + compiles to Hermes kanban" if c["valid"] else
                                     "FAILED: " + "; ".join(c["issues"][:3])))
    return "\n".join(lines)
