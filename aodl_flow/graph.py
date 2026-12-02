"""The contract's agent graph: who may spawn whom, how many, on which model, and which results may merge.

This is a projection of the AODL intent graph (`contract["aodl"]["intentGraph"]` + `policies`), not a second IR.
The spec keeps vendor/model names out of the core IR (spec/hotl-0.2.md: "Core excludes vendor/model names"), so the
model and per-node counts the user stated live here, next to the IR, keyed by the same node ids:

    nodes: {id, role, model, count, per_parent, spawn}   spawn = "dispatch" (a card the plugin creates) or
                                                          "runtime" (cards a parent agent creates, count-capped)
    edges: {from, to, type}                               type = manages | merges | verifies

IR relation -> edge type: delegation -> manages; dependency -> merges when the target fans in (reducer, or 2+
incoming dependencies), else manages; verification / critique into a verifier -> verifies. Nodes that are never
kanban cards (humanGate, memory, tool) are left out. `enforce.py` checks running cards against this graph.
"""
from __future__ import annotations

from collections import Counter

EDGE_TYPES = ("manages", "merges", "verifies")
NOT_CARDS = {"humanGate", "memory", "tool"}


def project(doc: dict, lanes: list[dict], levels: list[dict] | None = None) -> dict:
    nodes_ir = {n["id"]: n for n in doc["intentGraph"]["nodes"]}
    edges_ir = doc["intentGraph"]["edges"]
    pol = doc.get("policies") or {}
    by_lane = {ln["node"]: ln for ln in lanes}
    incoming_dep = Counter(e["to"] for e in edges_ir if e["relation"] == "dependency")
    reducer = pol.get("reducer")
    level_of = {}
    if levels:
        from .patterns import level_ids  # noqa: PLC0415
        level_of = {nid: (i, lv) for i, (nid, lv) in enumerate(zip(level_ids(len(levels)), levels))}

    nodes = []
    for nid, n in nodes_ir.items():
        if n["kind"] in NOT_CARDS:
            continue
        ln = by_lane.get(nid, {})
        if nid in level_of:
            i, lv = level_of[nid]
            width = 1
            for up in levels[: i + 1]:
                width *= int(up["count"])
            nodes.append({"id": nid, "role": "lead" if i == 0 else ("manager" if i < len(levels) - 1 else "worker"),
                          "model": lv.get("model"), "count": width,
                          "per_parent": int(lv["count"]) if i else None,
                          "spawn": "dispatch" if i == 0 else "runtime"})
        else:
            role = ln.get("role") or ("verifier" if n["kind"] == "verifier" else "work")
            nodes.append({"id": nid, "role": role, "model": ln.get("model"), "count": 1, "per_parent": None,
                          "spawn": "dispatch"})
    keep = {n["id"] for n in nodes}
    edges, seen = [], set()
    for e in edges_ir:
        a, b, rel = e["from"], e["to"], e["relation"]
        if a not in keep or b not in keep:
            continue
        if rel == "delegation":
            t = "manages"
        elif rel == "dependency":
            t = "merges" if (b == reducer or incoming_dep[b] >= 2) else "manages"
        elif rel in ("verification", "critique") and nodes_ir[b]["kind"] == "verifier":
            t = "verifies"
        else:
            continue  # critique ring between members, data, observation, control: no card parent link
        if (a, b) not in seen:
            seen.add((a, b))
            edges.append({"from": a, "to": b, "type": t})
    return {"nodes": nodes, "edges": edges, "agents": sum(n["count"] for n in nodes)}


def check(graph: dict) -> list[str]:
    """Structural issues with a graph ([] = valid). The IR itself is judged by kvnloo/aodl's validator."""
    issues = []
    ids = [n.get("id") for n in graph.get("nodes", [])]
    if not ids:
        issues.append("graph has no nodes")
    if len(ids) != len(set(ids)):
        issues.append("duplicate node ids")
    byid = {n["id"]: n for n in graph.get("nodes", [])}
    for n in graph.get("nodes", []):
        if not isinstance(n.get("count"), int) or n["count"] < 1:
            issues.append(f"{n.get('id')}: count must be an int >= 1")
        if not n.get("role"):
            issues.append(f"{n.get('id')}: role missing")
        if n.get("spawn") not in ("dispatch", "runtime"):
            issues.append(f"{n.get('id')}: spawn must be dispatch|runtime")
    parents: dict[str, list[str]] = {}
    for e in graph.get("edges", []):
        if e.get("type") not in EDGE_TYPES:
            issues.append(f"edge {e.get('from')}->{e.get('to')}: type must be one of {EDGE_TYPES}")
        if e.get("from") not in byid or e.get("to") not in byid:
            issues.append(f"edge {e.get('from')}->{e.get('to')}: unknown node")
            continue
        if e["type"] == "manages":
            parents.setdefault(e["to"], []).append(e["from"])
    for n in graph.get("nodes", []):
        if n.get("spawn") != "runtime":
            continue
        ps = parents.get(n["id"], [])
        if len(ps) != 1:
            issues.append(f"{n['id']}: a runtime node needs exactly one managing node, has {len(ps)}")
            continue
        per, up = n.get("per_parent"), byid[ps[0]]
        if not isinstance(per, int) or per < 1:
            issues.append(f"{n['id']}: runtime node needs per_parent >= 1")
        elif isinstance(up.get("count"), int) and n.get("count") != up["count"] * per:
            issues.append(f"{n['id']}: count {n.get('count')} != {up['id']} count {up['count']} x {per} per parent")
    # manages must be acyclic
    state: dict[str, int] = {}

    def visit(x: str) -> bool:
        if state.get(x) == 1:
            return False
        if state.get(x) == 2:
            return True
        state[x] = 1
        ok = all(visit(c) for c in [e["to"] for e in graph.get("edges", [])
                                    if e.get("from") == x and e.get("type") == "manages" and e.get("to") in byid])
        state[x] = 2
        return ok
    if not all(visit(i) for i in byid):
        issues.append("manages edges form a cycle")
    if graph.get("agents") is not None and graph["agents"] != sum(n.get("count", 0) for n in graph.get("nodes", [])):
        issues.append("agents total does not match node counts")
    return issues


def describe(graph: dict) -> str:
    parts = [f"{n['id']}={n['count']}{' ' + n['model'] if n.get('model') else ''}" for n in graph["nodes"]]
    return f"{graph['agents']} agents: " + ", ".join(parts)
