"""Orchestration patterns -> AODL hotl-0.2 graphs.

Each pattern is a named program over AODL primitives (kvnloo/aodl: README "Mesh is declared peer edges, not a
kind", profiles/intent-contract.md "named program (not a kind)"). A pattern only builds the intent graph; the
Hermes dry-run compiler (compiler/hermes.py) still decides what Kanban can run, and fails closed on mesh /
message / auction (examples/compile-stop, examples/valid/market.json). Those are mapped to runnable stand-ins
with the reason recorded, never silently.

Roles in the returned lanes: work | candidate | critic | synth | scout | gate. `gate` is the user (humanGate);
it is never dispatched as an agent lane.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from .ir import Graph, VALID_AODL_HARNESSES, safe_id, static

DEFAULT_LOCAL_MAX_AGENTS = 12  # Local Hermes/Codex concurrency cap (was conflated with language ceiling)
HARNESS_MAX_AGENTS: dict[str, int] = {
    "hermes": 12,
    "codex": 12,
    "pi": 32,
    "rlm": 64,
    "fx": 256,
    "boat": 256,
}
MAX_AGENTS = 256       # Language/schema ceiling; fail closed above this (never silently clamp to 12)
MAX_TREE_DEPTH = 4     # Fail-closed maximum delegation hierarchy depth (zero unbounded recursion)

MODEL_TO_HARNESS: dict[str, str] = {
    "opus": "claude",
    "sonnet": "claude",
    "haiku": "claude",
    "fable": "claude",
    "codex": "codex",
    "gpt": "codex",
    "sol": "codex",
    "astra": "codex",
    "terra": "codex",
    "luna": "codex",
    "daybreak": "codex",
    "neon": "hermes",
    "gemini": "hermes",
    "carbon": "hermes",
    "grok": "grok",
    "groq": "fx",
    "sr": "fx",
}


class BoundsError(ValueError):
    """Fail-closed safety refusal when agent count or hierarchy depth exceeds configured limits."""


def harness_cap(harness: str | None) -> int:
    """Concurrency ceiling for a runtime/harness; defaults to DEFAULT_LOCAL_MAX_AGENTS (12)."""
    if not harness:
        return DEFAULT_LOCAL_MAX_AGENTS
    return HARNESS_MAX_AGENTS.get(harness.strip().lower(), DEFAULT_LOCAL_MAX_AGENTS)


def check_agent_bounds(n: int, max_agents: int = MAX_AGENTS) -> int:
    """Validate requested agent count fail-closed (never silently clamp past MAX_AGENTS)."""
    val = int(n)
    if val < 1:
        raise BoundsError(f"agent count must be >= 1, got {val}")
    if val > max_agents:
        raise BoundsError(
            f"requested {val} agents exceeds MAX_AGENTS ({max_agents}); fail-closed "
            f"(split into waves <= {max_agents} or explicitly override max_agents)"
        )
    return val


def placement_for(n: int, harness: str | None = None, model: str | None = None) -> dict:
    """Harness-aware placement metadata + recommendation when n exceeds the local concurrency cap (12)."""
    local_cap = DEFAULT_LOCAL_MAX_AGENTS
    cap = harness_cap(harness)
    exceeds_local = n > local_cap
    exceeds_harness = n > cap
    waves_local = (n + local_cap - 1) // local_cap
    waves_harness = (n + cap - 1) // cap
    h_norm = harness.strip().lower() if harness else None
    if exceeds_local:
        if h_norm and not exceeds_harness:
            recommended = [h_norm] + [h for h in ("fx", "boat") if h != h_norm]
            note = (f"placement: {n} agents on {h_norm} (harness cap {cap}; "
                    f"local cap {local_cap})")
        else:
            recommended = ["fx", "boat"]
            src = f"{h_norm} (cap {cap})" if h_norm else f"local default (cap {local_cap})"
            note = (f"placement: {n} agents exceeds {src}; recommend fx or boat "
                    f"(cap {HARNESS_MAX_AGENTS['fx']}) instead of clamping "
                    f"(or {waves_harness} waves of <= {cap})")
    else:
        recommended = [h_norm] if h_norm else ["hermes"]
        note = None
    out: dict = {
        "requestedAgents": n,
        "harness": h_norm,
        "harnessCap": cap,
        "localMaxAgents": local_cap,
        "exceedsLocalCap": exceeds_local,
        "exceedsHarnessCap": exceeds_harness,
        "recommended": recommended,
        "primary": recommended[0],
        "offload": "boat" if exceeds_local else None,
        "wavesIfLocal": waves_local,
    }
    if model:
        out["model"] = model
    if note:
        out["note"] = note
    return out


def normalize_tiers(tiers: list[dict], max_leaves: int = MAX_AGENTS, max_depth: int = MAX_TREE_DEPTH) -> dict:
    """Validate and expand counts for a multi-tier hierarchy specification (fail-closed on depth/leaf bounds)."""
    if not isinstance(tiers, (list, tuple)) or not tiers:
        raise BoundsError("tiers must be a non-empty list of tier specs")
    depth = len(tiers)
    if depth > max_depth:
        raise BoundsError(
            f"tier tree depth {depth} exceeds max_depth ({max_depth}); fail-closed (zero unbounded recursion)"
        )
    norm: list[dict] = []
    running_instances = 1
    for i, raw in enumerate(tiers):
        if not isinstance(raw, dict) or "count" not in raw:
            raise BoundsError(f"tier {i + 1} must be a dict with 'count'")
        try:
            cnt = int(raw["count"])
        except (TypeError, ValueError) as exc:
            raise BoundsError(f"tier {i + 1} count must be an integer, got {raw.get('count')!r}") from exc
        if cnt < 1:
            raise BoundsError(f"tier {i + 1} count must be >= 1, got {cnt}")
        next_instances = running_instances * cnt
        if next_instances > max_leaves:
            raise BoundsError(
                f"tier tree total leaves ({next_instances} at depth {i + 1}) exceeds max_leaves ({max_leaves}); "
                f"fail-closed"
            )
        running_instances = next_instances
        model = str(raw["model"]).strip().lower() if raw.get("model") else None
        role = str(raw["role"]).strip().lower() if raw.get("role") else (
            "supervisor" if i == 0 else ("worker" if i == depth - 1 else "lead")
        )
        t_harness = str(raw["harness"]).strip().lower() if raw.get("harness") else (
            MODEL_TO_HARNESS.get(model) if model else None
        )
        norm.append({
            "depth": i + 1,
            "role": role,
            "model": model,
            "harness": t_harness,
            "count": cnt,
            "per_parent": cnt,
            "total_instances": running_instances,
            "fan_out": 0,
        })
    for i in range(depth - 1):
        norm[i]["fan_out"] = norm[i + 1]["count"]
    return {
        "depth": depth,
        "tiers": norm,
        "total_leaves": running_instances,
        "total_agents": sum(t["total_instances"] for t in norm),
        "max_children": max(t["count"] for t in norm),
    }


@dataclass
class Built:
    policies: dict
    constraints: dict
    lanes: list[dict]  # {"node", "role", "title"}
    notes: list[str] = field(default_factory=list)
    tree: dict | None = None
    placement: dict | None = None


@dataclass
class Pattern:
    id: str
    name: str
    aliases: tuple[str, ...]
    plain: str              # one sentence, no jargon
    when: str               # when it improves outcomes
    avoid: str              # when it wastes effort
    default_n: int
    build: Callable[..., Built]
    source: str             # where AODL defines it
    runnable: bool = True   # False = compile-stop in the Hermes profile; plugin maps it to `fallback`
    fallback: str = ""


def _budget(n: int, rounds: int = 1, attention: int = 0, **kw) -> dict:
    b = {"tokens": 0, "agents": n, "rounds": rounds, "attention": attention}
    b.update(kw)
    return b


def _effective_harness(harness: str | None, n: int) -> str | None:
    if harness:
        return harness if harness in VALID_AODL_HARNESSES else None
    if n > DEFAULT_LOCAL_MAX_AGENTS:
        return "fx"
    return None


def _node_tags(model: str | None = None, harness: str | None = None, n: int = 1,
               extra: dict | None = None) -> dict | None:
    tags: dict = {}
    if model:
        tags["model"] = model
    if harness and harness not in VALID_AODL_HARNESSES:
        tags["requestedHarness"] = harness
    if n > DEFAULT_LOCAL_MAX_AGENTS:
        tags["recommendedPlacement"] = ["fx", "boat"]
    if extra:
        tags.update(extra)
    return tags or None


def _work(g: Graph, i: int, harness: str | None, label: str, tags: dict | None = None) -> str:
    return g.node(f"w{i}", "executor", label, harness, tags=tags)


def _with_placement(built: Built, n: int, harness: str | None, model: str | None) -> Built:
    pl = placement_for(n, harness=harness, model=model)
    built.placement = pl
    built.constraints["budgets"]["placement"] = {k: v for k, v in pl.items() if k != "note"}
    if model:
        built.constraints["budgets"]["model"] = model
    if pl.get("note") and pl["note"] not in built.notes:
        built.notes.append(pl["note"])
    return built


# --- builders -------------------------------------------------------------------------------------------------

def b_solo(g: Graph, n: int, harness: str | None, taste: bool, model: str | None = None, **_kw) -> Built:
    g.node("intent", "task", "the outcome")
    tags = _node_tags(model=model, harness=harness, n=1)
    w = _work(g, 1, _effective_harness(harness, 1), "do it", tags=tags)
    g.node("check", "verifier", "check the result")
    g.edge("dependency", "intent", w)
    g.edge("verification", w, "check", retries=1)
    lanes = [{"node": w, "role": "work", "title": "do it"}]
    built = Built(static(["sequence", "retry"]), {"budgets": _budget(1), "termination": {"on": "verifier.succeeded"}},
                  lanes)
    return _with_placement(built, 1, harness, model)


def b_pipeline(g: Graph, n: int, harness: str | None, taste: bool, model: str | None = None,
               max_agents: int = MAX_AGENTS, **_kw) -> Built:
    check_agent_bounds(n, max_agents=max_agents)
    n = max(2, n)
    eff_h = _effective_harness(harness, n)
    tags = _node_tags(model=model, harness=harness, n=n)
    g.node("intent", "task", "the outcome")
    prev = "intent"
    lanes = []
    for i in range(1, n + 1):
        w = _work(g, i, eff_h, f"stage {i}", tags=tags)
        g.edge("dependency", prev, w)
        lanes.append({"node": w, "role": "work", "title": f"stage {i} of {n}"})
        prev = w
    g.node("check", "verifier", "check the final stage")
    g.edge("verification", prev, "check", retries=1)
    built = Built(static(["sequence", "retry"]), {"budgets": _budget(n), "termination": {"on": "verifier.succeeded"}},
                  lanes)
    return _with_placement(built, n, harness, model)


def b_fanout(g: Graph, n: int, harness: str | None, taste: bool, model: str | None = None,
             max_agents: int = MAX_AGENTS, **_kw) -> Built:
    check_agent_bounds(n, max_agents=max_agents)
    n = max(2, n)
    eff_h = _effective_harness(harness, n)
    tags = _node_tags(model=model, harness=harness, n=n)
    g.node("intent", "task", "split the outcome into independent parts")
    g.node("synth", "task", "merge the parts")
    lanes = []
    for i in range(1, n + 1):
        w = _work(g, i, eff_h, f"part {i}", tags=tags)
        g.edge("dependency", "intent", w)
        g.edge("dependency", w, "synth")
        lanes.append({"node": w, "role": "work", "title": f"part {i} of {n}"})
    g.node("check", "verifier", "check the merged result")
    g.edge("verification", "synth", "check", retries=1)
    lanes.append({"node": "synth", "role": "synth", "title": "merge parts"})
    built = Built(static(["fanout", "reducer"], "reducer", reducer="synth"),
                  {"budgets": _budget(n + 1), "termination": {"on": "verifier.succeeded"}}, lanes)
    return _with_placement(built, n, harness, model)


def b_best_of_n(g: Graph, n: int, harness: str | None, taste: bool, model: str | None = None,
                max_agents: int = MAX_AGENTS, **_kw) -> Built:
    check_agent_bounds(n, max_agents=max_agents)
    n = max(2, n)
    eff_h = _effective_harness(harness, n)
    tags = _node_tags(model=model, harness=harness, n=n)
    g.node("intent", "task", "the same brief for every candidate")
    g.node("judge", "verifier", "score candidates against the acceptance checks")
    lanes = []
    for i in range(1, n + 1):
        w = g.node(f"c{i}", "executor", f"candidate {i}", eff_h, tags=tags)
        g.edge("dependency", "intent", w)
        g.edge("verification", w, "judge")
        lanes.append({"node": w, "role": "candidate", "title": f"candidate {i} of {n}"})
    lanes.append({"node": "judge", "role": "critic", "title": "judge candidates"})
    kinds = ["fanout", "retry"]
    term = {"on": "verifier.succeeded"}
    attention = 0
    if taste:
        g.node("operator", "humanGate", "you pick")
        g.edge("control", "judge", "operator")
        g.edge("observation", "operator", "intent")
        kinds.append("human_gate")
        term = {"on": "humanGate.approved"}
        attention = 1
        lanes.append({"node": "operator", "role": "gate", "title": "you pick one"})
    built = Built(static(kinds, "any"), {"budgets": _budget(n + 1, attention=attention), "termination": term}, lanes)
    return _with_placement(built, n, harness, model)


def b_critic_loop(g: Graph, n: int, harness: str | None, taste: bool, model: str | None = None, **_kw) -> Built:
    rounds = max(2, min(n, 6))
    tags = _node_tags(model=model, harness=harness, n=1)
    g.node("intent", "task", "the outcome")
    w = _work(g, 1, _effective_harness(harness, 1), "maker", tags=tags)
    g.node("critic", "verifier", "critic: what is still wrong")
    g.edge("dependency", "intent", w)
    g.edge("verification", w, "critic", retries=rounds)
    g.edge("observation", "critic", w)
    lanes = [{"node": w, "role": "work", "title": "make and revise"},
             {"node": "critic", "role": "critic", "title": "critique each round"}]
    built = Built(static(["sequence", "retry"]),
                  {"budgets": _budget(2, rounds=rounds), "termination": {"on": "verifier.succeeded"}}, lanes,
                  [f"bounded at {rounds} rounds"])
    return _with_placement(built, 2, harness, model)


def b_tier_tree(g: Graph, n: int, harness: str | None, taste: bool, tiers: list[dict] | None = None,
                model: str | None = None, max_leaves: int = MAX_AGENTS, max_depth: int = MAX_TREE_DEPTH,
                **_kw) -> Built:
    """Compact bounded multi-tier hierarchical delegation tree (depth 2..max_depth, leaves <= max_leaves).

    Emits one bounded tier node per level (with per-tier model/harness/fan-out tags and explicit delegationDepth)
    plus a bottom-up fan-in reducer and verifier, avoiding JSON explosion even at 250+ leaves while passing
    kvnloo/aodl's fail-closed hotl-0.2 validator and Hermes dry-run compiler.
    """
    if tiers is None:
        check_agent_bounds(n, max_agents=max_leaves)
        leaves = max(2, n)
        tiers = [
            {"count": 1, "model": model, "role": "supervisor"},
            {"count": leaves, "model": model, "role": "worker"},
        ]
    tree = normalize_tiers(tiers, max_leaves=max_leaves, max_depth=max_depth)
    if tree["depth"] < 2:
        raise BoundsError(f"tier_tree requires depth >= 2, got {tree['depth']}")

    g.node("root", "task", "root objective: dispatch bounded multi-tier delegation tree")
    g.node("reduce", "task", "hierarchical fan-in reducer: merge tier outputs bottom-up")
    g.node("check", "verifier", "verify final reduced tree output")

    prev = "root"
    lanes: list[dict] = []
    tier_desc: list[str] = []
    tier_budgets: list[dict] = []
    for t in tree["tiers"]:
        d = t["depth"]
        t_model = t["model"]
        t_role = t["role"]
        t_harness = t["harness"] or harness
        t_total = t["total_instances"]
        t_per = t["count"]
        eff_h = _effective_harness(t_harness, t_total)
        raw_id = f"t{d}-{t_model}-{t_role}" if t_model else f"t{d}-{t_role}"
        nid = safe_id(raw_id, f"t{d}")
        if any(existing["id"] == nid for existing in g.nodes):
            nid = safe_id(f"{nid}-{d}", f"t{d}")
        tags = _node_tags(
            model=t_model,
            harness=t_harness,
            n=t_total,
            extra={
                "tier": d,
                "role": t_role,
                "countPerParent": t_per,
                "totalInstances": t_total,
                "fanOut": t["fan_out"],
            },
        )
        m_label = f"{t_model} " if t_model else ""
        label = (f"tier {d}: {t_total}x {m_label}{t_role}"
                 + (f" ({t_per} per parent)" if d > 1 else ""))
        g.node(nid, "executor", label, harness=eff_h, tags=tags)
        g.edge(
            "delegation",
            prev,
            nid,
            delegation_depth=d,
            cardinality={"fanOut": t_per, "totalInstances": t_total},
        )
        g.edge("dependency", nid, "reduce", delegation_depth=0)
        lanes.append({
            "node": nid,
            "role": "synth" if d == 1 else "work",
            "title": label,
            "tier": d,
            "tier_role": t_role,
            "model": t_model,
            "harness": t_harness,
            "count": t_total,
            "per_parent": t_per,
            "fan_out": t["fan_out"],
        })
        tier_desc.append(f"{t_total}x {m_label}{t_role}")
        tier_budgets.append({
            "depth": d,
            "node": nid,
            "role": t_role,
            "model": t_model,
            "harness": t_harness,
            "perParent": t_per,
            "total": t_total,
            "fanOut": t["fan_out"],
        })
        prev = nid

    g.edge("verification", "reduce", "check", retries=1)
    lanes.append({
        "node": "reduce",
        "role": "synth",
        "title": f"reduce {tree['depth']} tiers ({tree['total_leaves']} leaves)",
    })

    pol = static(["recursion", "fanout", "reducer"], "reducer", reducer="reduce")
    pol["dynamic"] = {
        "allowed": True,
        "maxChildren": tree["max_children"],
        "maxDepth": tree["depth"],
    }
    budgets = _budget(
        tree["total_leaves"],
        leaves=tree["total_leaves"],
        totalAgents=tree["total_agents"],
        depth=tree["depth"],
        maxDepth=tree["depth"],
        maxChildren=tree["max_children"],
        children=tree["max_children"],
        tiers=tier_budgets,
    )
    notes = [
        f"multi-tier tree: depth={tree['depth']}, tiers={' -> '.join(tier_desc)}, "
        f"leaves={tree['total_leaves']}, total_agents={tree['total_agents']}, "
        f"maxChildren={tree['max_children']}, maxDepth={tree['depth']}"
    ]
    built = Built(pol, {"budgets": budgets, "termination": {"on": "verifier.succeeded"}}, lanes, notes, tree=tree)
    return _with_placement(built, tree["total_leaves"], harness, model)


def b_supervisor(g: Graph, n: int, harness: str | None, taste: bool, tiers: list[dict] | None = None,
                 model: str | None = None, max_agents: int = MAX_AGENTS, max_leaves: int | None = None,
                 max_depth: int = MAX_TREE_DEPTH, **_kw) -> Built:
    if tiers and len(tiers) >= 2:
        return b_tier_tree(
            g, n, harness, taste, tiers=tiers, model=model,
            max_leaves=max_leaves if max_leaves is not None else max_agents, max_depth=max_depth,
        )
    check_agent_bounds(n, max_agents=max_agents)
    n = max(2, n)
    tags = _node_tags(model=model, harness=harness, n=n)
    g.node("lead", "task", "lead: plans, hands out, merges")
    g.node("check", "verifier", "check the merged result")
    lanes = [{"node": "lead", "role": "synth", "title": "lead and merge"}]
    for i in range(1, n + 1):
        w = g.node(f"w{i}", "task", f"worker {i}", tags=tags)
        g.edge("delegation", "lead", w, delegation_depth=1)
        g.edge("verification", w, "check")
        lanes.append({"node": w, "role": "work", "title": f"worker {i} of {n}"})
    pol = static(["recursion", "fanout"], "all")
    pol["dynamic"] = {"allowed": True, "maxChildren": n, "maxDepth": 1}
    built = Built(pol, {"budgets": _budget(n + 1, children=n), "termination": {"on": "verifier.succeeded"}}, lanes,
                  ["delegation is bounded: maxChildren=%d, maxDepth=1" % n])
    return _with_placement(built, n, harness, model)


def b_craid(g: Graph, n: int, harness: str | None, taste: bool, model: str | None = None, **_kw) -> Built:
    scouts = max(2, min(n - 3, 6)) if n > 4 else 2
    eff_h = _effective_harness(harness, scouts)
    tags = _node_tags(model=model, harness=harness, n=scouts)
    g.node("product", "task", "what we want (product)")
    g.node("research", "task", "research question")
    g.node("analysis", "task", "analysis (reducer)")
    g.node("critic", "verifier", "critic")
    g.node("integrate", "task", "integrate")
    g.node("memory", "memory", "lessons", caps=("store", "execute"))
    g.node("deploy", "task", "ship")
    g.node("operator", "humanGate", "you approve ship")
    g.edge("dependency", "product", "research")
    lanes = []
    for i in range(1, scouts + 1):
        s = g.node(f"scout{i}", "executor", f"scout {i}", eff_h, tags=tags)
        g.edge("dependency", "research", s)
        g.edge("dependency", s, "analysis")
        lanes.append({"node": s, "role": "scout", "title": f"scout {i} of {scouts}"})
    g.edge("verification", "analysis", "critic")
    g.edge("dependency", "analysis", "integrate")
    g.edge("data", "integrate", "memory")
    g.edge("dependency", "integrate", "deploy")
    g.edge("control", "deploy", "operator")
    g.edge("observation", "deploy", "research")  # D->R learning edge (spec/craid.md); observation, not a cycle
    lanes += [{"node": "analysis", "role": "synth", "title": "analyse findings"},
              {"node": "critic", "role": "critic", "title": "critique analysis"},
              {"node": "integrate", "role": "work", "title": "integrate"},
              {"node": "operator", "role": "gate", "title": "you approve ship"}]
    built = Built(static(["sequence", "retry", "fanout", "reducer", "human_gate"], "reducer", reducer="analysis",
                         protocol="craid"),
                  {"budgets": _budget(scouts + 3, attention=1), "termination": {"on": "humanGate.approved"}}, lanes)
    return _with_placement(built, scouts + 3, harness, model)


def b_dream_loop(g: Graph, n: int, harness: str | None, taste: bool, model: str | None = None, **_kw) -> Built:
    """Taste loop: N rendered candidates -> automated critic vs references -> the user picks/annotates by voice ->
    their words go back into the intent and the taste memory. intent-contract profile: automate unwanted friction,
    preserve chosen challenge; the user's attention is a declared budget (one pick per round)."""
    n = max(2, min(n, 4))  # never more than 4 at once; the say-policy caps rounds at 3 (small-set picks beat describing)
    eff_h = _effective_harness(harness, n)
    tags = _node_tags(model=model, harness=harness, n=n)
    g.node("intent", "task", "the look/feel we are after")
    g.node("taste", "memory", "The user's past picks + references", caps=("store", "execute"))
    g.node("critic", "verifier", "render check + critic vs references")
    g.node("operator", "humanGate", "you pick or annotate")
    lanes = []
    for i in range(1, n + 1):
        c = g.node(f"c{i}", "executor", f"variant {i}", eff_h, tags=tags)
        g.edge("dependency", "intent", c)
        g.edge("data", "taste", c)
        g.edge("verification", c, "critic")
        lanes.append({"node": c, "role": "candidate", "title": f"variant {i} of {n}"})
    g.edge("control", "critic", "operator")
    g.edge("observation", "operator", "intent")
    g.edge("observation", "operator", "taste")
    lanes += [{"node": "critic", "role": "critic", "title": "render + critique"},
              {"node": "operator", "role": "gate", "title": "you pick"}]
    built = Built(static(["fanout", "retry", "human_gate"], "any", protocol="intent-contract"),
                  {"budgets": _budget(n + 1, rounds=3, attention=1), "termination": {"on": "humanGate.approved"}},
                  lanes, ["The user sees at most 3 variants per round, rendered, on TV + phone"])
    return _with_placement(built, n, harness, model)


def b_council(g: Graph, n: int, harness: str | None, taste: bool, model: str | None = None,
              models: list[str] | None = None, advisor: str | None = None,
              explicit_count: bool = False, max_agents: int = MAX_AGENTS, **_kw) -> Built:
    """Heterogeneous cross-model council: distinct model seats analyze independently, cross-critique, and a chair
    synthesizes quorum consensus + dissents before a verifier checks claims.

    Never invents unasked `ask-*` seats: if the owner named 2+ models without a larger explicit count, uses
    exactly those seats; any padded seats use quota-managed routes (`review`/`deep`/`research`).
    """
    check_agent_bounds(n, max_agents=max_agents)
    named_models: list[str] = [m.lower() for m in (models or []) if isinstance(m, str) and m.strip()]
    if not named_models and model:
        named_models = [model.lower()]

    if len(named_models) >= 2 and not explicit_count:
        target_n = len(named_models)
    else:
        target_n = max(len(named_models), min(max(n, 2), max_agents))

    # Build (model_or_none, fallback_route_or_none, explicit_ask) per seat
    seat_specs: list[tuple[str | None, str | None, bool]] = [(m, None, True) for m in named_models[:target_n]]
    pad_routes = ("review", "deep", "research", "build")
    pad_idx = 0
    while len(seat_specs) < target_n:
        seat_specs.append((None, pad_routes[pad_idx % len(pad_routes)], False))
        pad_idx += 1

    g.node("intent", "task", "council question and shared context")
    g.node("chair", "task", "chair: synthesize quorum verdict, disagreements, and action plan")
    g.node("check", "verifier", "verify council citations and invariants")
    lanes: list[dict] = []
    seat_labels: list[str] = []
    for i, (sm, fallback_route, is_explicit) in enumerate(seat_specs, 1):
        seat_h = _effective_harness((MODEL_TO_HARNESS.get(sm) if sm else None) or harness, target_n)
        seat_adv = advisor if (advisor and (sm in ("opus", "sonnet", "haiku") or sm is None)) else None
        tags = _node_tags(model=sm, harness=seat_h, n=target_n, extra={"advisor": seat_adv} if seat_adv else None)
        who = sm or fallback_route or "auto"
        seat_labels.append(who)
        sid = g.node(f"seat{i}", "executor", f"seat {i}: {who}" + (f" +{seat_adv} advisor" if seat_adv else ""), seat_h, tags=tags)
        g.edge("dependency", "intent", sid)
        g.edge("dependency", sid, "chair")
        g.edge("critique", sid, "chair")
        lane: dict = {
            "node": sid,
            "role": "candidate",
            "title": f"council seat {i} ({who}" + (f" + {seat_adv} advisor" if seat_adv else "") + ")",
            "explicit_ask": is_explicit,
        }
        if sm:
            lane["model"] = sm
        elif fallback_route:
            lane["route"] = fallback_route
        if seat_adv:
            lane["advisor"] = seat_adv
        lanes.append(lane)
    g.edge("verification", "chair", "check", retries=1)
    lanes.append({"node": "chair", "role": "synth", "title": "chair synthesis (quorum)"})
    lanes.append({"node": "check", "role": "critic", "title": "verify council verdict", "route": "review"})
    quorum = max(2, (target_n // 2) + 1) if target_n >= 2 else 1
    built = Built(
        static(["fanout", "reducer"], "quorum", quorum=quorum, reducer="chair"),
        {"budgets": _budget(target_n + 2), "termination": {"on": "verifier.succeeded"}},
        lanes,
        [f"cross-model council ({', '.join(seat_labels)}); quorum={quorum}/{target_n}"],
    )
    return _with_placement(built, target_n, harness, model)


def b_cross_review(g: Graph, n: int, harness: str | None, taste: bool, model: str | None = None,
                   models: list[str] | None = None, advisor: str | None = None,
                   max_agents: int = MAX_AGENTS, **_kw) -> Built:
    """Maker + independent cross-model reviewer / second opinion / red-team audit.

    With 1 reviewer: maker -> single cross-model verifier (`review`).
    With N >= 2 reviewers: maker -> N parallel cross-model critic executors -> single unified verifier (`review`).
    """
    check_agent_bounds(n, max_agents=max_agents)
    reviewers = max(1, min(n, 8))
    rev_model = (models[0] if models else model)
    g.node("intent", "task", "subject under review and invariants")
    maker = g.node("maker", "executor", "prepare context / diff / artifact", _effective_harness(harness, 1))
    g.edge("dependency", "intent", maker)
    lanes: list[dict] = [{"node": maker, "role": "work", "title": "prepare subject", "route": "build"}]
    if reviewers == 1:
        g.node("review", "verifier", "cross-model review")
        g.edge("critique", maker, "review")
        g.edge("verification", maker, "review", retries=1)
        rlane: dict = {"node": "review", "role": "critic", "title": "cross-model review"}
        if rev_model:
            rlane["model"] = rev_model
            rlane["explicit_ask"] = True
        else:
            rlane["route"] = "review"
        if advisor:
            rlane["advisor"] = advisor
        lanes.append(rlane)
        pol = static(["sequence", "retry"], "all")
    else:
        g.node("review", "verifier", "unified cross-model verdict")
        for i in range(1, reviewers + 1):
            cid = f"critic{i}"
            cm = (models[i - 1] if models and i - 1 < len(models) else rev_model)
            ch = _effective_harness(MODEL_TO_HARNESS.get(cm) if cm else harness, reviewers)
            g.node(cid, "executor", f"cross-model critic {i}", ch, tags=_node_tags(model=cm, harness=ch, n=reviewers))
            g.edge("dependency", maker, cid)
            g.edge("critique", cid, "review")
            g.edge("verification", cid, "review", retries=1)
            clane: dict = {"node": cid, "role": "critic", "title": f"cross-model critic {i} of {reviewers}"}
            if cm:
                clane["model"] = cm
                clane["explicit_ask"] = True
            else:
                clane["route"] = "review"
            if advisor:
                clane["advisor"] = advisor
            lanes.append(clane)
        lanes.append({"node": "review", "role": "critic", "title": "unified cross-model verdict", "route": "review"})
        pol = static(["sequence", "fanout", "retry"], "all")
    built = Built(
        pol,
        {"budgets": _budget(reviewers + 1), "termination": {"on": "verifier.succeeded"}},
        lanes,
        ["independent cross-model reviewer (never rubber-stamps with the maker model)"],
    )
    return _with_placement(built, reviewers + 1, harness, model)


def b_hill_climb(g: Graph, n: int, harness: str | None, taste: bool, model: str | None = None,
                 advisor: str | None = None, profile: str | None = None,
                 max_agents: int = MAX_AGENTS, **_kw) -> Built:
    """Bounded iterative hill-climb / autoresearch / poteto loop: parallel hypothesis workers ->
    objective benchmark reducer + verifier -> observation feedback into next round."""
    check_agent_bounds(n, max_agents=max_agents)
    workers = max(2, n)
    eff_h = _effective_harness(harness, workers)
    tags = _node_tags(model=model, harness=harness, n=workers)
    g.node("intent", "task", "metric, baseline, and bounded hill-climb objective")
    g.node("keep", "task", "keep/revert reducer: retain only measured improvements")
    g.node("bench", "verifier", "objective benchmark & invariant verifier")
    lanes: list[dict] = []
    for i in range(1, workers + 1):
        w = _work(g, i, eff_h, f"experiment {i}", tags=tags)
        g.edge("dependency", "intent", w)
        g.edge("dependency", w, "keep")
        lane: dict = {"node": w, "role": "work", "title": f"experiment lane {i} of {workers}"}
        if model:
            lane["model"] = model
        if advisor:
            lane["advisor"] = advisor
        if profile:
            lane["profile"] = profile
        lanes.append(lane)
    g.edge("verification", "keep", "bench", retries=3)
    g.edge("observation", "bench", "intent")  # feedback edge across rounds (observation, not dependency cycle)
    lanes.append({"node": "keep", "role": "synth", "title": "keep/revert reducer", "route": "deep"})
    lanes.append({"node": "bench", "role": "critic", "title": "benchmark & critique", "route": "review"})
    built = Built(
        static(["fanout", "reducer", "retry"], "reducer", reducer="keep"),
        {"budgets": _budget(workers + 2, rounds=5), "termination": {"on": "verifier.succeeded"}},
        lanes,
        [f"bounded hill-climb ({workers} parallel experiment lanes, max 5 rounds; owner profile={profile or 'poteto'})"],
    )
    return _with_placement(built, workers, harness, model)


PATTERNS: dict[str, Pattern] = {p.id: p for p in [
    Pattern("solo", "Solo + check", ("solo", "one agent", "single agent", "just do it", "1 agent", "paired",
                                     "pair programming", "maker checker"),
            "One agent does it, a checker confirms it.",
            "Small, clear asks where splitting costs more than it saves.",
            "Big asks with independent parts (slow) or taste calls (needs options).",
            1, b_solo, "examples/valid/pipeline.json"),
    Pattern("pipeline", "Pipeline", ("pipeline", "chain", "stages", "step by step", "then"),
            "Stages run in order; each stage hands its output to the next.",
            "Work with real order: research -> design -> build -> test.",
            "Independent parts (they wait on each other for nothing).",
            3, b_pipeline, "examples/valid/pipeline.json; policies.kinds sequence"),
    Pattern("fanout", "Swarm (fan-out / fan-in)", ("swarm", "fan out", "fanout", "parallel", "split", "in parallel",
                                                   "divide", "sections", "each one"),
            "Split the job into independent parts, run them at once, then merge.",
            "Many independent parts: audits across repos, research across sources, multi-file chores.",
            "Parts that share design decisions (agents contradict each other; merge pain).",
            4, b_fanout, "examples/valid/fanout-fanin.json; policies.fanIn reducer"),
    Pattern("best_of_n", "Best of N", ("best of", "candidates", "options", "variants", "race", "voting", "compete",
                                       "bake-off", "bakeoff", "shootout", "jury"),
            "Several agents attempt the same brief; a judge (or the user) keeps the best.",
            "Hard problems with a checkable answer, or when quality varies a lot run to run.",
            "Cheap deterministic tasks (N times the cost for the same answer).",
            3, b_best_of_n, "examples/valid/market.json minus payment; fanIn any + verifier"),
    Pattern("council", "Cross-model council", ("council", "socratic", "seminar", "debate", "roundtable", "panel",
                                               "meta council"),
            "Distinct model seats (e.g. Astra + Opus+Fable-advisor + Neon) deliberate and a chair synthesizes quorum consensus.",
            "Meta-level strategy, architecture decisions, high-stakes tradeoff analysis.",
            "Simple mechanical tasks where one cheap model is already deterministic.",
            3, b_council, "encodings/ir-map.json council; examples/valid/delegation-council.json"),
    Pattern("cross_review", "Cross-model review / red-team", ("second opinion", "code review", "cross-model review",
                                                              "cross review", "red team", "red-team", "adversarial",
                                                              "devil's advocate", "sanity check", "sealed audit"),
            "An independent cross-model reviewer critiques and checks the work instead of self-grading.",
            "Before merging PRs, challenging assumptions, catching blind spots or regressions.",
            "Trivial formatting edits with an automated linter.",
            1, b_cross_review, "profiles/hermes.md cross-model verifier"),
    Pattern("hill_climb", "Hill-climb / autoresearch", ("hill climb", "hillclimb", "hill-climb", "autoresearch",
                                                        "poteto mode", "map-elites", "gepa", "abab"),
            "Bounded parallel experiment lanes feed an objective benchmark verifier; only measured improvements survive.",
            "Performance optimization, eval score climbing, prompt/skill evolution, overnight runs.",
            "Taste-only work (use dream loop) or one-shot bug fixes.",
            3, b_hill_climb, "examples/valid/fanout-fanin.json + observation feedback"),
    Pattern("critic_loop", "Maker-critic loop", ("loop", "iterate", "refine", "polish", "until", "critic",
                                                 "review loop", "evaluator", "keep going"),
            "One agent makes, a critic says what is wrong, repeat a bounded number of rounds.",
            "Quality bar is clear but hard to hit first try (writing, perf, tests).",
            "No objective critic exists (it loops on opinion; use dream loop instead).",
            3, b_critic_loop, "intent-contract: verification -> observation repair"),
    Pattern("supervisor", "Lead + workers", ("supervisor", "lead", "orchestrator", "manager", "delegate",
                                             "coordinator", "hierarchy", "recursive", "star"),
            "A lead agent plans, hands parts to workers, and merges what comes back.",
            "Ask is fuzzy: the split itself needs thinking before work starts.",
            "Ask already splits cleanly (a plain swarm is cheaper).",
            4, b_supervisor, "examples/valid/bounded-recursion.json"),
    Pattern("tier_tree", "Tier tree (hierarchical supervisor)",
            ("tier tree", "tier-tree", "hierarchical supervisor", "multi-tier", "multitier"),
            "Bounded multi-tier supervisors delegate down specialist levels, then reduce bottom-up.",
            "Large heterogeneous hierarchies (e.g. opus supervisors -> sonnet leads -> haiku workers).",
            "Small flat tasks (use solo or a flat swarm).",
            4, b_tier_tree, "examples/valid/bounded-recursion.json; multi-tier bounded delegation"),
    Pattern("craid", "C(RAID) full cycle", ("craid", "c raid", "raid", "full cycle", "research to ship",
                                            "research and integrate"),
            "Research with scouts, analyse, critique, integrate, remember the lesson, ship after the user approves.",
            "New capability end to end, where the lesson should feed the next cycle.",
            "Small fixes (too much ceremony).",
            6, b_craid, "spec/craid.md; examples/valid/craid.json"),
    Pattern("dream_loop", "Dream loop (taste)", ("dream loop", "dreamloop", "dream-loop", "taste", "make it look",
                                                 "look and feel", "vibe", "design", "ui", "ux", "style",
                                                 "fframes", "video", "film", "render", "visual"),
            "Agents render a few variants, a critic filters, the user picks or says what to change, repeat.",
            "Anything that is a matter of taste: UI, UX, visuals, video, music, naming, voice.",
            "Correctness-only work (the user's attention is wasted on it).",
            3, b_dream_loop, "profiles/intent-contract.md; examples/valid/intent-loop.json"),
    Pattern("mesh", "Mesh (peers)", ("mesh", "peer to peer", "peers", "talk to each other"),
            "Agents talk to each other directly with no lead.",
            "Rarely: open-ended exploration between peers.",
            "Almost always for coding: the Hermes compiler stops on mesh.",
            3, b_fanout, "examples/compile-stop/mesh.json", runnable=False, fallback="fanout"),
    Pattern("auction", "Marketplace", ("auction", "marketplace", "market", "bid", "bidding"),
            "Agents bid for the job and the best bid gets it.",
            "Choosing which harness/model should own a task.",
            "In Hermes today: the compiler stops on auction; payment is unsupported.",
            3, b_best_of_n, "examples/valid/market.json", runnable=False, fallback="best_of_n"),
]}


def get(pid: str) -> Pattern:
    return PATTERNS[pid]
