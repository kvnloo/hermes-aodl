"""Tiny builder for AODL (wire id hotl-0.2) intent documents.

Emits only fields the fail-closed validator in kvnloo/aodl accepts (aodl_contract/validator.py validate_02):
closed top-level keys, node kinds from NODE_KINDS_02, edge relations from EDGE_REL_02, in/out "Task" ports,
per-edge delivery/authority/provenance. Stdlib only.
"""
from __future__ import annotations

import hashlib
import json
import re

PORTS = ({"id": "in", "direction": "in", "schema": "Task"}, {"id": "out", "direction": "out", "schema": "Task"})
# Executor harness ids accepted by kvnloo/aodl's fail-closed harnesses/catalog.json (excludes control-rooms like o8
# and non-catalog placement targets like boat/rlm, which live in placement/budget metadata instead of node.harness).
VALID_AODL_HARNESSES = frozenset({"hermes", "omp", "grok", "codex", "claude", "pi", "fx"})
_ID_BAD = re.compile(r"[^A-Za-z0-9_.:-]+")


def safe_id(text: str, prefix: str = "g") -> str:
    s = _ID_BAD.sub("-", text.strip()).strip("-")[:100] or "x"
    return s if s[0].isalpha() else f"{prefix}-{s}"


def sha256(obj: object) -> str:
    blob = obj if isinstance(obj, str) else json.dumps(obj, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()


class Graph:
    """Collects nodes/edges, then renders a hotl-0.2 document."""

    def __init__(self, graph_id: str, source: str, source_hash: str):
        self.graph_id = safe_id(graph_id)
        self.source = source
        self.hash = source_hash
        self.nodes: list[dict] = []
        self.edges: list[dict] = []
        self.labels: dict[str, str] = {}  # node id -> human label (kept outside the IR; IR is closed)

    def node(self, ident: str, kind: str, label: str = "", harness: str | None = None,
             caps: tuple[str, ...] = ("execute",), tags: dict | None = None) -> str:
        n: dict = {"id": ident, "kind": kind, "ports": [dict(p) for p in PORTS], "capabilities": list(caps),
                   "authorityCeiling": list(caps), "lifecycle": "declared"}
        if harness and kind == "executor" and harness in VALID_AODL_HARNESSES:
            n["harness"] = harness
        if tags:
            n["tags"] = dict(tags)
        self.nodes.append(n)
        self.labels[ident] = label or ident
        return ident

    def edge(self, relation: str, frm: str, to: str, retries: int = 0, delegation_depth: int = 0,
             cardinality: dict | None = None) -> None:
        e: dict = {
            "id": f"e-{frm}-{to}-{relation}", "relation": relation, "from": frm, "to": to,
            "fromPort": "out", "toPort": "in",
            "delivery": {"order": "ordered", "idempotent": True, "timeoutMs": 60000, "maxRetries": retries},
            "authority": {"grant": ["execute"], "delegationDepth": int(delegation_depth)},
            "provenance": {"sourceHash": self.hash},
        }
        if cardinality:
            e["cardinality"] = dict(cardinality)
        self.edges.append(e)

    def doc(self, policies: dict, constraints: dict, revision: int = 0) -> dict:
        return {
            "specVersion": "0.2", "graphId": self.graph_id, "revision": revision,
            "intentGraph": {"nodes": self.nodes, "edges": self.edges},
            "policies": policies, "constraints": constraints,
            "provenance": {"source": self.source, "sourceHash": self.hash},
        }


def static(kinds: list[str], fan_in: str = "all", **extra) -> dict:
    p = {"kinds": kinds, "fanIn": fan_in, "dynamic": {"allowed": False, "maxChildren": 0, "maxDepth": 0}}
    p.update(extra)
    return p
