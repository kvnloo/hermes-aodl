"""The workflow dictionary: every recurring job type, its owner bot and the pattern it runs as.

Source of truth is kvnloo/home map/workflows.json (built by tools/workflow_dictionary.py). The plugin ships a slim
copy in data/workflows.json so it works without the home checkout; a newer home copy wins when present.

A match is "strong" when one of the workflow's trigger phrases appears in the user's words; only a strong match
may supply the pattern, and only when the user named none (the user's words always win, contract.choose).
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

BUNDLED = Path(__file__).resolve().parent.parent / "data" / "workflows.json"
HOME_MAP = Path.home() / "workspace" / "repos" / "home" / "map" / "workflows.json"
KEEP = ("id", "name", "plain", "owner", "pattern", "silhouette", "runs_in_hermes", "fallback", "triggers", "skills",
        "repos", "rules", "status")
STOP = {"the", "and", "for", "with", "this", "that", "from", "into", "your", "you", "our", "can", "all", "its", "own",
        "run", "make", "work", "one", "out", "get", "then", "them", "what", "when", "how", "use", "just", "pls",
        "please", "agents", "agent", "lanes", "lane", "kevin", "his", "him", "bot", "bots", "each", "every", "before"}
WEAK_MIN = 2

_cache: dict[str, tuple[float, list[dict]]] = {}


def _paths(configured: str = "") -> list[Path]:
    out = [Path(p).expanduser() for p in (configured, os.environ.get("AODL_WORKFLOWS", "")) if p]
    return out + [HOME_MAP, BUNDLED]


def slim(doc: dict) -> dict:
    """The bundled copy: drop quotes, steps, card history and evidence (they live in the home map)."""
    wfs = []
    for w in doc.get("workflows", []):
        s = {k: w.get(k) for k in KEEP}
        s["skills"] = (s.get("skills") or [])[:8]
        s["repos"] = (s.get("repos") or [])[:6]
        s["rules"] = (s.get("rules") or [])[:3]
        c = w.get("cards")
        s["cards"] = c.get("count") if isinstance(c, dict) else c
        wfs.append(s)
    return {"schema": doc.get("schema"), "built": doc.get("built"), "rule": doc.get("rule"), "workflows": wfs}


def load(configured: str = "") -> list[dict]:
    for p in _paths(configured):
        try:
            mt = p.stat().st_mtime
        except OSError:
            continue
        hit = _cache.get(str(p))
        if hit and hit[0] == mt:
            return hit[1]
        try:
            wfs = slim(json.loads(p.read_text()))["workflows"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        _cache[str(p)] = (mt, wfs)
        return wfs
    return []


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z0-9-]{2,}", (s or "").lower()) if w not in STOP}


def _phrase_hit(text: str, phrase: str) -> bool:
    p = (phrase or "").strip().lower()
    return len(p) >= 4 and re.search(r"(?<![a-z0-9])" + re.escape(p) + r"(?![a-z0-9])", text) is not None


def match(text: str, configured: str = "") -> dict | None:
    """Best workflow for the user's words, or None. {"id", ..., "match": "strong"|"weak", "hit": what matched}."""
    low = (text or "").lower()
    words = _words(low)
    best, best_score = None, 0.0
    for w in load(configured):
        trig = next((t for t in (w.get("triggers") or []) if _phrase_hit(low, t)), None)
        if trig:
            score, hit, kind = 100 + len(trig), trig, "strong"
        else:
            name_words = _words(w.get("name", "")) | _words(w.get("id", "").replace("-", " "))
            overlap = words & name_words
            if len(overlap) < WEAK_MIN:
                continue
            score, hit, kind = len(overlap) + 0.1 * len(words & _words(w.get("plain", ""))), " ".join(sorted(overlap)), "weak"
        if score > best_score:
            best, best_score = {**w, "match": kind, "hit": hit}, score
    return best


def brief(w: dict | None) -> dict | None:
    if not w:
        return None
    return {"id": w["id"], "name": w.get("name"), "owner": w.get("owner"), "pattern": w.get("pattern"),
            "match": w.get("match"), "hit": w.get("hit"), "skills": (w.get("skills") or [])[:6]}


def search(query: str = "", configured: str = "", limit: int = 10) -> list[dict]:
    """Dictionary rows for aodl_workflows: all of them (no query), or the ones whose words overlap the query."""
    wfs = load(configured)
    if not query.strip():
        return wfs[:limit]
    q, low = _words(query), query.lower()
    scored = []
    for w in wfs:
        hay = _words(" ".join([w.get("id", ""), w.get("name", ""), w.get("plain", ""), w.get("owner") or "",
                               w.get("pattern") or "", " ".join(w.get("triggers") or []),
                               " ".join(w.get("skills") or [])]))
        s = len(q & hay) + (5 if any(_phrase_hit(low, t) for t in w.get("triggers") or []) else 0)
        if s:
            scored.append((s, w))
    return [w for _, w in sorted(scored, key=lambda x: -x[0])[:limit]]
