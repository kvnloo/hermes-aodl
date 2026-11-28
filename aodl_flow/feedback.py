"""The user's pick / annotation -> next revision, and taste memory that outlives the round.

Accepts what people actually say: "B", "the second one", "A but warmer and less text", "none of these, go darker",
"ship it", "combine A and C". Bound to the contract id + revision shown (a stale pick is refused rather than
guessed). Each round's words go to taste.jsonl so the next contract in the same domain starts
from their past picks instead of asking again ("based on historical context").
"""
from __future__ import annotations

import json
import re
import time

from . import contract as K

ORD = {"first": "A", "1st": "A", "one": "A", "second": "B", "2nd": "B", "two": "B", "third": "C", "3rd": "C",
       "three": "C", "fourth": "D", "last": None}
RX_LETTER = re.compile(r"\b(?:option |variant |candidate |number )?([A-Ha-h])\b(?!['\w])")
RX_ORD = re.compile(r"\b(first|1st|second|2nd|third|3rd|fourth|last)(?: one)?\b", re.I)
RX_ACCEPT = re.compile(r"\b(ship it|perfect|that'?s it|love it|approved?|good to go|lgtm|yes do it|done)\b", re.I)
RX_REJECT = re.compile(r"\b(none of (?:these|them)|all bad|start over|redo all|scrap)\b", re.I)
RX_COMBINE = re.compile(r"\b(combine|mix|merge|blend)\b", re.I)
RX_STOP = re.compile(r"\b(stop|pause|park it|later)\b", re.I)


def interpret(text: str, n_cands: int) -> dict:
    t = text.strip()
    picks = []
    for m in RX_LETTER.finditer(t):
        k = m.group(1).upper()
        if ord(k) - 65 < max(n_cands, 1) and k not in picks:
            # "a" as an article is common: only count lowercase a when it stands alone or with "option"
            if m.group(1) == "a" and not re.search(r"(option|variant|candidate|^)\s*a\b", t[:m.end()], re.I):
                continue
            picks.append(k)
    for m in RX_ORD.finditer(t):
        k = ORD[m.group(1).lower()]
        k = k or (chr(64 + n_cands) if n_cands else None)
        if k and k not in picks:
            picks.append(k)
    notes = RX_LETTER.sub("", t) if picks else t
    notes = re.sub(r"^\W*(?:but|and|,)\s*", "", RX_ORD.sub("", notes)).strip(" ,.")
    return {"picks": picks, "combine": bool(RX_COMBINE.search(t)) and len(picks) > 1,
            "accept": bool(RX_ACCEPT.search(t)), "reject_all": bool(RX_REJECT.search(t)),
            "stop": bool(RX_STOP.search(t)) and not picks, "notes": notes}


def apply(cid: str, text: str, rev: int | None = None, surface: str = "voice") -> dict:
    c = K.load(cid)
    if rev is not None and rev != c.get("revision", 0):
        return {"ok": False, "why": f"you were looking at rev {rev}; the contract is at rev {c['revision']}. "
                                    "Say it again on the current one?", "contract": c}
    cands = c.get("candidates") or []
    i = interpret(text, len(cands))
    entry = {"t": time.time(), "rev": c.get("revision", 0), "surface": surface, "text": text, **i}
    c.setdefault("feedback", []).append(entry)
    K.STORE.mkdir(parents=True, exist_ok=True)
    with open(K.STORE / "taste.jsonl", "a") as f:
        f.write(json.dumps({"t": entry["t"], "contract": cid, "domain": c["request"].get("taste"),
                            "pattern": c["pattern"], "picked": i["picks"],
                            "rejected": [x["key"] for x in cands if x["key"] not in i["picks"]] if i["picks"] else [],
                            "words": i["notes"], "utterance": c["utterance"],
                            "goal": c.get("goal"), "constraints": c.get("constraints", [])}) + "\n")
    if i["accept"] and (i["picks"] or not cands):
        c["status"] = "accepted"
        nxt = None
    elif i["stop"]:
        c["status"] = "parked"
        nxt = None
    else:
        c["revision"] = c.get("revision", 0) + 1
        c["status"] = "iterating"
        keep = ("combine " + " + ".join(i["picks"]) if i["combine"] else
                f"keep {i['picks'][0]}" if i["picks"] else "start fresh (none kept)" if i["reject_all"] else "")
        nxt = "; ".join(x for x in (keep, i["notes"] and f"change: {i['notes']}") if x)
        c["next_round"] = nxt
        for ln in c["lanes"]:
            if ln["role"] != "gate":
                ln.pop("state", None)
        c.pop("dispatch", None)
        c["candidates_prev"] = cands
        c["candidates"] = []
        # goal stays the goal; the raw words + this round's change travel via K.execution_text (no overwrite)
    K.save(c)
    return {"ok": True, "interpreted": i, "status": c["status"], "revision": c["revision"],
            "next_round": nxt, "contract": c}


def taste_context(domain: str | None, n: int = 6) -> list[dict]:
    """The user's most recent picks in this domain, newest first (for the next contract's briefs)."""
    p = K.STORE / "taste.jsonl"
    if not p.exists():
        return []
    rows = []
    for raw in p.read_text().splitlines()[-400:]:
        try:
            r = json.loads(raw)
        except ValueError:
            continue
        if domain is None or r.get("domain") == domain:
            rows.append(r)
    return rows[::-1][:n]
