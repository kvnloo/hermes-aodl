"""Which AODL silhouette a contract is drawn as, checked with AODL's own join table.

encodings/README.md: "A silhouette compiles iff topologies[id].status is expressible and the listed policies.kinds
plus typical edges are declared." So each pattern names its silhouette, and we verify that rule against the
contract's own policies (retry is a modifier, never a drawing). Nothing is drawn here; the TV draws
topology-graphs.json with the aodl-views TopologyGlyph semantics.
"""
from __future__ import annotations

import json
from pathlib import Path

SILHOUETTE = {"solo": "paired", "critic_loop": "paired", "cross_review": "paired", "pipeline": "pipeline",
              "fanout": "cluster", "hill_climb": "cluster", "council": "council",
              "best_of_n": "parallel", "supervisor": "hierarchy", "tier_tree": "hierarchy",
              "dream_loop": "supervisor", "craid": "supervisor", "mesh": "cluster", "auction": "parallel"}
# silhouette node 0 = the hub: which lane role sits there (None = the first lane)
HUB_ROLE = {"supervisor": "gate", "hierarchy": "synth", "cluster": "synth", "council": "synth"}


def ir_map(aodl_root: str) -> dict:
    return json.loads((Path(aodl_root).expanduser() / "encodings" / "ir-map.json").read_text())


def check(sil: str, doc: dict, aodl_root: str) -> tuple[bool, str]:
    t = ir_map(aodl_root)["topologies"].get(sil)
    if not t:
        return False, f"{sil}: no ir-map row"
    if t.get("status") != "expressible":
        return False, f"{sil}: {t.get('status')}"
    need = set((t.get("policies") or {}).get("kinds") or []) - {"retry"}
    have = set(doc["policies"].get("kinds") or [])
    if not need <= have:
        return False, f"{sil}: needs kinds {sorted(need - have)}"
    fan = (t.get("policies") or {}).get("fanIn")
    if fan in ("quorum", "reducer") and doc["policies"].get("fanIn") != fan:
        return False, f"{sil}: needs fanIn {fan}"
    typical = set(t.get("typicalEdges") or [])
    rels = {e["relation"] for e in doc["intentGraph"]["edges"]}
    if typical and not typical & rels:
        return False, f"{sil}: none of its typical edges {sorted(typical)} declared"
    return True, "tau ok"


def pick(pattern: str, doc: dict, aodl_root: str) -> dict:
    sil = SILHOUETTE.get(pattern, "unknown")
    try:
        ok, why = check(sil, doc, aodl_root)
    except (OSError, ValueError, KeyError) as e:
        ok, why = False, f"ir-map unavailable: {e}"
    return {"id": sil if ok else "unknown", "wanted": sil, "tau": why, "hub": HUB_ROLE.get(sil)}
