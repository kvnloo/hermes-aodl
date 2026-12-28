"""Where the user wants a say.

AODL's intent-contract profile: "Automate unwanted friction. Preserve chosen challenge." A humanGate is merge /
deploy / approve; review is a verifier; the user's attention is a declared budget (constraints.budgets.attention).

Policy: data/say-policy.json (bundled default), merged with $AODL_FLOW_HOME/say-policy.json (per-user override).
Three answers per contract:
  gate   - irreversible/always-ask actions (delete, >5 GB copy, public post as the user, money, restarting other
           bots' work, unrequested config). One prepared yes/no, batched, never mid-stream.
  taste  - matters of taste: the user picks among 2-3 rendered variants on TV/phone, or annotates by voice.
  none   - everything reversible and technical: agents decide, the user sees the result.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

POLICY_FILE = Path(__file__).resolve().parent.parent / "data" / "say-policy.json"   # bundled default
# per-user override (merged over the default), kept outside the repo: $AODL_FLOW_HOME/say-policy.json
OVERRIDE_FILE = Path(os.environ.get("AODL_FLOW_HOME", str(Path.home() / ".local/state/aodl-flow"))) / "say-policy.json"

_DEFAULT = {
    "always_ask": [
        {"id": "delete", "rx": r"\b(delete|remove|wipe|drop|purge|rm -rf|force[- ]push|overwrite)\b"},
        {"id": "big_copy", "rx": r"\b(backup|mirror|copy|download|export)\b.{0,40}\b(\d{2,}|[5-9])\s*gb\b"},
        {"id": "public", "rx": r"\b(post|publish|tweet|comment|open (?:a )?pr|file (?:an )?issue|email|message)\b"
                               r".{0,40}\b(public|upstream|as me|on (?:x|twitter|github|reddit|discord))\b"},
        {"id": "money", "rx": r"\b(buy|pay|purchase|subscribe|upgrade (?:the )?plan|spend)\b"},
        {"id": "restart_shared", "rx": r"\b(restart|kill|stop)\b.{0,30}\b(gateway|server|other (?:bots?|agents?)|service)\b"},
        {"id": "deploy", "rx": r"\b(deploy|ship to prod|merge to main|release|go live)\b"},
    ],
    "taste_domains": ["ui", "video", "audio", "words", "3d"],
    "max_variants": 4,
    "attention_per_round": 1,
}


def load() -> dict:
    merged = dict(_DEFAULT)
    for f in (POLICY_FILE, OVERRIDE_FILE):
        try:
            merged.update({k: v for k, v in json.loads(f.read_text()).items() if v is not None})
        except (OSError, ValueError):
            pass
    return merged


def decide(text: str, taste: str | None, wants_pick: bool, hands_off: bool, policy: dict | None = None) -> dict:
    p = load() if policy is None else policy
    gates = []
    for g in p.get("always_ask", []):
        rx = g.get("rx")
        if rx and re.search(rx, text, re.I):
            gates.append(g["id"])
    taste_on = (wants_pick or (taste in p.get("taste_domains", []))) and not hands_off
    why = []
    if gates:
        why.append("irreversible/always-ask: " + ", ".join(gates) + " -> one batched yes/no before that step")
    if taste_on:
        why.append(f"taste ({taste or 'you asked to pick'}) -> you pick among <= {p.get('max_variants', 3)} "
                   "rendered variants on TV/phone, or annotate by voice")
    if hands_off and taste:
        why.append("you said you'd leave it to me -> I pick, you see the result")
    if not why:
        why.append("reversible technical work -> I decide; you see results, not questions")
    return {"gates": gates, "taste": taste_on, "attention": (1 if taste_on else 0) + (1 if gates else 0),
            "max_variants": p.get("max_variants", 3), "default_variants": p.get("default_variants", 2), "why": why}
