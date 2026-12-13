"""AODL <-> Hermes advanced-delegation / ledger-router bridge.

Projects an AODL contract's nodes and lanes onto:
  1. `policies.delegation` in the HOTL 0.2 IR (validated fail-closed by kvnloo/aodl).
  2. Wave-ordered `delegate_task` calls carrying BOTH `route` (ledger-router) and `option` / `profile`
     (upstream advanced-delegation `model_map` / `profile_routes`).
  3. TTL-bounded session route grants (`~/.local/state/aodl-flow/route-grants.jsonl`) so ledger-router's
     mechanical `ask-*` hard lock authorizes ONLY routes Kevin explicitly requested in this contract.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any, Mapping

NON_RUNNABLE_KINDS = frozenset({"humanGate", "memory", "artifact", "stateStore"})
DEFAULT_GRANT_TTL_S = 3600

# Model word -> (route_name, ask_locked, tier, is_public_only)
MODEL_TO_ROUTE: dict[str, tuple[str, bool, str, bool]] = {
    "fable": ("ask-fable", True, "deep", False),
    "astra": ("ask-astra", True, "deep", False),
    "neon": ("ask-neon", True, "deep", False),
    "gemini": ("ask-neon", True, "deep", False),
    "carbon": ("ask-neon", True, "standard", False),
    "opus": ("ask-opus", True, "deep", False),
    "daybreak": ("ask-daybreak", True, "deep", False),
    "grok": ("ask-grok", True, "standard", False),
    "free": ("ask-free", False, "light", True),
    "groq": ("ask-free", False, "light", True),
    "sr": ("ask-free", False, "light", True),
    "local": ("ask-local", False, "light", False),
    "sol": ("build", False, "standard", False),
    "codex": ("build", False, "standard", False),
    "terra": ("build", False, "standard", False),
    "luna": ("fast", False, "light", False),
    "sonnet": ("auto", False, "standard", False),
    "haiku": ("fast", False, "light", False),
}

# Lane role -> default quota-aware route + tier when no explicit model is bound
ROLE_DEFAULT_ROUTE: dict[str, tuple[str, str]] = {
    "critic": ("review", "standard"),
    "reviewer": ("review", "standard"),
    "scout": ("research", "standard"),
    "synth": ("deep", "deep"),
    "chair": ("deep", "deep"),
    "candidate": ("build", "standard"),
    "work": ("build", "standard"),
}

PATTERN_PRESET: dict[str, str] = {
    "council": "council",
    "cross_review": "default-quota",
    "hill_climb": "hillclimb",
    "fanout": "default-quota",
    "best_of_n": "default-quota",
    "dream_loop": "default-quota",
}

PATTERN_PROFILE_DEFAULT: dict[str, str] = {
    "dream_loop": "director",
    "hill_climb": "poteto",
}


def _state_dir() -> Path:
    return Path(os.environ.get("AODL_FLOW_STATE") or os.environ.get("AODL_FLOW_HOME") or "~/.local/state/aodl-flow").expanduser()


def grants_path() -> Path:
    return _state_dir() / "route-grants.jsonl"


def routing_policy_path() -> Path | None:
    for cand in (
        os.environ.get("HOME_REPO", ""),
        "~/workspace/repos/home",
        "/workspace/repos/home",
    ):
        if not cand:
            continue
        p = Path(cand).expanduser() / "policy" / "routing.json"
        if p.is_file():
            return p
    return None


def load_route_catalog() -> dict[str, Any]:
    """Read live delegation_routes + delegation_presets from kvnloo/home/policy/routing.json if present."""
    p = routing_policy_path()
    if p is not None:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("delegation_routes"), dict):
                return {
                    "source": str(p),
                    "default": data["delegation_routes"].get("default", "auto"),
                    "routes": data["delegation_routes"].get("options", []),
                    "presets": data.get("delegation_presets", {}),
                }
        except (OSError, ValueError):
            pass
    return {
        "source": "builtin-defaults",
        "default": "auto",
        "routes": [
            {"name": "auto", "ask_locked": False, "description": "Default quota-aware route."},
            {"name": "fast", "ask_locked": False, "description": "Cheap mechanical tasks / triage."},
            {"name": "build", "ask_locked": False, "description": "Bounded implementation / fixes."},
            {"name": "review", "ask_locked": False, "description": "Cross-model review and second opinions."},
            {"name": "research", "ask_locked": False, "description": "Parallel research and scouting."},
            {"name": "deep", "ask_locked": False, "description": "Cross-system design / root cause."},
            {"name": "ask-fable", "ask_locked": True, "description": "ONLY when user asks for Fable main."},
            {"name": "ask-fable-advisor", "ask_locked": True, "description": "ONLY when user asks for Fable advisor."},
            {"name": "ask-astra", "ask_locked": True, "description": "ONLY when user asks for Astra / GPT."},
            {"name": "ask-neon", "ask_locked": True, "description": "ONLY when user asks for Neon / Gemini."},
            {"name": "ask-opus", "ask_locked": True, "description": "ONLY when user asks for Opus."},
            {"name": "ask-free", "ask_locked": False, "privacy": "public_only", "description": "Public OSS free tier."},
            {"name": "ask-local", "ask_locked": False, "description": "Local private-safe SLM."},
        ],
        "presets": {},
    }


def route_for_model(
    model: str | None,
    *,
    role: str = "work",
    advisor: str | None = None,
    public_oss: bool = False,
) -> tuple[str, bool, str, bool]:
    """Return (route_name, ask_locked, tier, public_only) for a lane."""
    m = (model or "").strip().lower()
    if m and m in MODEL_TO_ROUTE:
        route, locked, tier, pub_only = MODEL_TO_ROUTE[m]
        # Never combine advisor="fable" with ask-fable main!
        if advisor == "fable" and route == "ask-fable":
            return "ask-fable-advisor", True, "standard", False
        return route, locked, tier, pub_only
    if advisor == "fable" and role not in ("critic", "reviewer"):
        return "ask-fable-advisor", True, "standard", False
    if public_oss and role in ("work", "scout", "candidate"):
        return "ask-free", False, "light", True
    route, tier = ROLE_DEFAULT_ROUTE.get(role, ("auto", "standard"))
    return route, False, tier, False


def build_delegation_policy(
    doc: Mapping[str, Any],
    lanes: list[dict[str, Any]],
    req: Any,
    pid: str,
) -> dict[str, Any]:
    """Construct a fail-closed HOTL 0.2 `policies.delegation` object from the contract's lanes & request."""
    nodes = {n["id"]: n for n in (doc.get("intentGraph") or {}).get("nodes") or []}
    routes: dict[str, dict[str, Any]] = {}
    utterance = str(getattr(req, "text", "") or "").strip()
    req_advisor = getattr(req, "advisor", None)
    req_profile = getattr(req, "profile", None) or PATTERN_PROFILE_DEFAULT.get(pid)
    req_public = bool(getattr(req, "public_oss", False))
    explicit_models = {m.lower() for m in (getattr(req, "models", None) or []) if isinstance(m, str)}
    if getattr(req, "model", None):
        explicit_models.add(str(req.model).lower())

    for ln in lanes:
        nid = ln.get("node")
        if not nid or nid not in nodes:
            continue
        if nodes[nid].get("kind") in NON_RUNNABLE_KINDS:
            continue
        role = str(ln.get("role") or "work")
        ln_model = ln.get("model") or (getattr(req, "model", None) if role not in ("critic", "synth", "gate") else None)
        ln_advisor = ln.get("advisor") if "advisor" in ln else (
            req_advisor if role in ("work", "candidate", "scout") else None
        )
        # Explicit route on the lane (e.g. from council or cross_review builder) takes precedence
        if ln.get("route"):
            rname = str(ln["route"])
            locked = rname.startswith("ask-") and rname not in {"ask-free", "ask-local"}
            tier = str(ln.get("tier") or ("deep" if locked else "standard"))
            pub_only = rname == "ask-free"
        else:
            rname, locked, tier, pub_only = route_for_model(
                ln_model, role=role, advisor=ln_advisor, public_oss=req_public
            )

        # Fail-closed safety: only emit ask-* routes if the user explicitly requested that model/advisor or pattern
        explicit_ok = bool(ln.get("explicit_ask"))
        if not explicit_ok and rname.startswith("ask-"):
            if rname == "ask-fable-advisor" and req_advisor == "fable":
                explicit_ok = True
            elif rname == "ask-fable" and "fable" in explicit_models and req_advisor != "fable":
                explicit_ok = True
            elif rname == "ask-astra" and ("astra" in explicit_models or pid == "council"):
                explicit_ok = True
            elif rname == "ask-neon" and ({"neon", "gemini", "carbon"} & explicit_models or pid == "council"):
                explicit_ok = True
            elif rname == "ask-opus" and ("opus" in explicit_models or pid == "council"):
                explicit_ok = True
            elif rname == "ask-daybreak" and "daybreak" in explicit_models:
                explicit_ok = True
            elif rname == "ask-grok" and "grok" in explicit_models:
                explicit_ok = True
            elif rname in {"ask-free", "ask-local"}:
                explicit_ok = True

        if rname.startswith("ask-") and not explicit_ok:
            # Downgrade safely to a quota-managed route instead of emitting an unauthorized ask-* route
            rname, tier = ROLE_DEFAULT_ROUTE.get(role, ("auto", "standard"))
            locked = False
            pub_only = False

        binding: dict[str, Any] = {"route": rname, "tier": tier}
        if rname.startswith("ask-"):
            binding["explicitAsk"] = True
            binding["askReason"] = str(ln.get("ask_reason") or f"owner request: {utterance[:120]}")
        if ln_advisor and rname != "ask-fable":
            binding["advisor"] = str(ln_advisor)
        ln_profile = ln.get("profile") or (req_profile if role in ("work", "candidate") else None)
        if ln_profile:
            binding["profile"] = str(ln_profile)
        if pub_only or (req_public and rname in {"ask-free", "research", "fast"}):
            binding["public"] = True
        routes[nid] = binding

    # Ensure verifier nodes in intentGraph (like "check") that weren't listed in `lanes` also get `review`
    for nid, node in nodes.items():
        if nid not in routes and node.get("kind") == "verifier":
            routes[nid] = {"route": "review", "tier": "standard"}

    preset = "swarm-free" if req_public else PATTERN_PRESET.get(pid, "default-quota")
    return {
        "backend": "ledger-router",
        "preset": preset,
        "defaultRoute": "auto",
        "routes": routes,
    }


def _waves_from_graph(doc: Mapping[str, Any]) -> list[list[str]]:
    """Fallback topological waves over runnable node ids when compiler plan lacks delegation.waves."""
    graph = doc.get("intentGraph") or {}
    nodes = {n["id"]: n for n in graph.get("nodes") or [] if isinstance(n, dict) and n.get("id")}
    edges = [e for e in graph.get("edges") or [] if isinstance(e, dict)]
    runnable = {nid for nid, n in nodes.items() if n.get("kind") not in NON_RUNNABLE_KINDS}
    deps: dict[str, set[str]] = {nid: set() for nid in runnable}
    for e in edges:
        if e.get("relation") in {"dependency", "delegation", "verification", "critique"}:
            frm, to = e.get("from"), e.get("to")
            if frm in runnable and to in runnable and frm != to:
                deps[to].add(frm)
    waves: list[list[str]] = []
    done: set[str] = set()
    rem = set(runnable)
    while rem:
        ready = sorted(n for n in rem if deps[n] <= done) or sorted(rem)
        waves.append(ready)
        done.update(ready)
        rem.difference_update(ready)
    return waves


def compile_delegation_plan(contract: Mapping[str, Any]) -> dict[str, Any]:
    """Compile an AODL contract into wave-ordered `delegate_task` payloads for ledger-router & model_map."""
    doc = contract.get("aodl") or {}
    plan = contract.get("plan") or {}
    del_pol = (doc.get("policies") or {}).get("delegation") or {}
    route_bindings = del_pol.get("routes") or {}
    lanes_by_node = {ln["node"]: ln for ln in contract.get("lanes") or [] if ln.get("node")}
    nodes_by_id = {n["id"]: n for n in (doc.get("intentGraph") or {}).get("nodes") or [] if n.get("id")}

    # Map compiler task id -> node id if compiler emitted delegation.waves
    plan_waves = ((plan.get("delegation") or {}).get("waves")) if isinstance(plan, Mapping) else None
    if isinstance(plan_waves, list) and plan_waves:
        tid_to_node = {t["id"]: t["node"] for t in plan.get("tasks") or [] if t.get("id") and t.get("node")}
        node_waves = [[tid_to_node[tid] for tid in w.get("tasks") or [] if tid in tid_to_node] for w in plan_waves]
    else:
        node_waves = _waves_from_graph(doc)

    cid = str(contract.get("id") or "")
    goal_root = str(contract.get("goal") or contract.get("utterance") or "")
    ask_routes: list[str] = []
    waves_out: list[dict[str, Any]] = []
    wave_idx = 0

    for nids in node_waves:
        tasks_in_wave: list[dict[str, Any]] = []
        for nid in nids:
            # Skip pure intent/anchor root tasks that have no lane and no route binding
            if nid not in lanes_by_node and nid not in route_bindings:
                continue
            node = nodes_by_id.get(nid) or {}
            if node.get("kind") in NON_RUNNABLE_KINDS:
                continue
            ln = lanes_by_node.get(nid) or {"node": nid, "role": "critic" if node.get("kind") == "verifier" else "work",
                                            "title": nid, "brief": f"{goal_root}\nVerify outputs against acceptance checks."}
            binding = route_bindings.get(nid) or {}
            route = str(binding.get("route") or "auto")
            if route.startswith("ask-") and route not in ask_routes:
                ask_routes.append(route)
            brief = str(ln.get("brief") or goal_root)
            if binding.get("advisor") == "fable":
                brief += (
                    "\nProcess: read the code/evidence; before forming a verdict, consult the advisor; "
                    "after drafting/editing, consult the advisor again to review; do not finish without both consultations."
                )
            task_item: dict[str, Any] = {
                "node": nid,
                "title": str(ln.get("title") or nid),
                "role": str(ln.get("role") or "work"),
                "goal": f"[aodl:{cid}] {ln.get('title') or nid}: {goal_root[:240]}",
                "context": brief,
                "route": route,
                "option": route,
                "tier": str(binding.get("tier") or "standard"),
                "aodl_contract": cid,
                "ask_locked": route.startswith("ask-") and route not in {"ask-free", "ask-local"},
            }
            if binding.get("advisor"):
                task_item["advisor"] = binding["advisor"]
            if binding.get("profile"):
                task_item["profile"] = binding["profile"]
            if binding.get("public") is True:
                task_item["public"] = True
            if binding.get("private") is True:
                task_item["private"] = True
            tasks_in_wave.append(task_item)
        if tasks_in_wave:
            wave_idx += 1
            waves_out.append({
                "wave": wave_idx,
                "parallel": len(tasks_in_wave) > 1,
                "tasks": tasks_in_wave,
            })

    return {
        "backend": del_pol.get("backend") or "ledger-router",
        "preset": del_pol.get("preset") or "default-quota",
        "default_route": del_pol.get("defaultRoute") or "auto",
        "explicit_ask_routes": ask_routes,
        "waves": waves_out,
    }


def write_route_grants(
    contract: Mapping[str, Any],
    *,
    session_id: str = "",
    ttl_s: int = DEFAULT_GRANT_TTL_S,
) -> dict[str, Any] | None:
    """Persist a scoped TTL grant for explicit ask-* routes approved by this AODL contract."""
    del_pol = ((contract.get("aodl") or {}).get("policies") or {}).get("delegation") or {}
    route_bindings = del_pol.get("routes") or {}
    approved = sorted({
        str(b["route"])
        for b in route_bindings.values()
        if isinstance(b, Mapping)
        and isinstance(b.get("route"), str)
        and b["route"].startswith("ask-")
        and b.get("explicitAsk") is True
    })
    if not approved:
        return None
    now = time.time()
    utterance = str(contract.get("utterance") or "")
    row = {
        "contract_id": str(contract.get("id") or ""),
        "session_id": str(session_id or ""),
        "routes": approved,
        "explicit_ask": True,
        "utterance_sha256": hashlib.sha256(utterance.encode("utf-8")).hexdigest()[:16],
        "issued_at": now,
        "expires_at": now + max(60, int(ttl_s)),
    }
    p = grants_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return row
