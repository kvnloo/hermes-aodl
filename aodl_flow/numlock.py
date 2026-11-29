"""Number lock: when Kevin gives a number, outgoing work uses that number.

Why: on 11-28 Kevin said "use one hundred percent of my fable usage" and "get to a 100% on veeman961". tek wrote
`"cap_pct": 99` into routing.json (home d84ed68) with his quote on the same line, then wrote "Stop at weekly >= 99%"
into a kanban comment headed "don't reinterpret". Carrying his words along did not help; his words were already
there. The fix is a check at the moment a different number is written.

How: pre_llm_call already remembers the owner's latest messages (verbatim.recall). Here we pull every quantity he
stated (value + unit: percent, agents, accounts, ...) with the words around it. On a writing tool (patch,
write_file, terminal, kanban_create, kanban_comment, delegate_task) we pull the quantities the outgoing text *sets*
(a limit word before it, "stop at", ">=", "until", "cap", or a `*_pct: N` key). A set value with the same unit,
near the same subject as one of his numbers, that matches none of his numbers for that subject, is blocked:
"Kevin said 100%; this writes 99%. Use his number or ask him."

Readings ("veeman961 91% weekly") are not settings, so meter reports pass. For patch only the values that are new
in new_string count. Owner rule (11-28): never cap below his number "for safety"; the margin is his call.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from . import verbatim

TOOLS = ("patch", "write_file", "terminal", "kanban_create", "kanban_comment", "delegate_task")

_ONES = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
         "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
         "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
         "ninety": 90}
_W = "|".join(sorted([*_ONES, *_TENS], key=len, reverse=True))
# "one hundred", "a hundred", "ninety-nine", "ninety nine", "fifty", "3", "99.5"
_NUM = (rf"(?:\d{{1,4}}(?:\.\d+)?|(?:(?:one|a)\s+hundred(?:\s+(?:and\s+)?(?:{_W})(?:[- ](?:{_W}))?)?)|"
        rf"(?:(?:{_W})(?:[- ](?:{_W}))?))")
_COUNT_UNITS = {"agent": "agents", "subagent": "agents", "lane": "lanes", "worker": "workers", "account": "accounts",
                "seat": "accounts", "variant": "variants", "round": "rounds", "card": "cards", "hour": "hours",
                "minute": "minutes", "day": "days", "run": "runs", "retry": "retries", "retries": "retries"}
_CU = "|".join(sorted(_COUNT_UNITS, key=len, reverse=True))
RX_PCT = re.compile(rf"(?<![\w.])({_NUM})\s*(?:%|\s+percent\b|\s+pct\b)", re.I)
RX_COUNT = re.compile(rf"(?<![\w.])({_NUM})\s+(?:\w+\s+)?({_CU})s?\b", re.I)
# code/json keys: "cap_pct": 99, weekly_guard_pct=98, max_workflow_agents: 2
RX_KEY = re.compile(r"[\"']?([A-Za-z_]*?(pct|percent|agents|accounts|lanes|workers|seats))[\"']?\s*[:=]\s*(\d{1,4}"
                    r"(?:\.\d+)?)\b", re.I)
# a limit word right before the number makes it a setting, not a reading
RX_SET = re.compile(r"(?:\bstop(?:s|ping)?\b|\bcap(?:ped|s)?\b|\blimit\b|\buntil\b|\bup to\b|\bmax(?:imum)?\b|"
                    r"\bthreshold\b|\btarget\b|\bguard\b|\bceiling\b|\bat most\b|\bno more than\b|\bget to\b|"
                    r"\breach(?:es)?\b|\bhit(?:s)?\b|\bburn to\b|\bfill to\b|\bdrive\b.{0,40}\bto\b|\breads?\b|"
                    r"\bspawn(?:ing)?\b|\blaunch(?:ing)?\b|\bstart(?:ing)?\b|\bfan out\b|\bonly\b|\buse\b|"
                    r"≥|≤|>=|<=|(?<![-=])>|<(?![-=]))[^.\n]{0,24}$", re.I)
# "replace every 99% with 100%", "not 99%", "instead of 99%": naming the wrong number to undo it is fine
RX_UNDO = re.compile(r"(?:\breplace\b|\binstead of\b|\bnot\b|\bnever\b|\bno longer\b|\bwas\b|\bwrong\b|\bfrom\b|"
                     r"\bremove\b|\bdrop\b)[^.\n]{0,24}$", re.I)
_STOP = {"the", "a", "an", "and", "or", "to", "of", "on", "in", "at", "for", "with", "by", "is", "it", "this", "that",
         "i", "i'll", "you", "we", "let's", "lets", "just", "now", "tho", "for", "my", "your", "be", "get", "use",
         "stop", "then", "until", "up", "so", "do", "don't", "not", "no", "wtf", "me", "all", "every", "each", "once",
         "his", "her", "its", "are", "was", "will", "can", "should", "would", "one", "two", "three", "max", "kevin",
         "said", "says", "want", "make", "run", "from", "into", "when", "what", "there", "here", "out", "only",
         "other", "more", "less", "than", "per", "via", "line", "post", "see", "pct", "percent", "cap", "true",
         "false", "null", "lane", "card", "weekly", "meter", "reads", "reset", "resets", "usage", "used", "using",
         "don", "improve", "hundred", "total", "left", "have", "has", "had", "data", "min", "free", "available",
         "about", "phase", "target", "routing", "gate", "hold", "cards", "cst", "json", "old", "new", "below",
         "before", "after", "read", "must", "any", "already", "full", "owner", "exact", "live", "never", "instead",
         "apply", "approved", "fix", "code", "rest", "also", "both", "which", "while", "where", "work", "task",
         "tasks", "done", "keep", "still", "way", "time", "today", "tonight", "first", "last", "next", "same"}
# names that make two mentions the same subject on their own: models, seats/accounts, hosts. Plus any token with a
# digit (veeman961, t_253da1d1). Ordinary words need two in common.
ENTITIES = {"fable", "opus", "sonnet", "haiku", "codex", "claude", "sol", "grok", "gemini", "kimi", "veeman961",
            "proton", "kvnloo", "rajan", "groot", "studio", "mbp", "disk", "storage", "advisor"}
WINDOW = 140
OWNER_WINDOW = 80


@dataclass
class Q:
    value: float
    unit: str
    said: str
    subject: frozenset
    setting: bool = True


def _words_to_num(s: str) -> float | None:
    s = s.strip().lower().replace("-", " ")
    try:
        return float(s)
    except ValueError:
        pass
    total, parts = 0, [p for p in s.split() if p != "and"]
    if not parts:
        return None
    if parts[0] in ("one", "a") and len(parts) > 1 and parts[1] == "hundred":
        total, parts = 100, parts[2:]
    for p in parts:
        if p in _ONES:
            total += _ONES[p]
        elif p in _TENS:
            total += _TENS[p]
        else:
            return None
    return float(total)


def _subject(text: str, a: int, b: int, window: int = WINDOW, sentence: bool = False) -> frozenset:
    lo, hi = max(0, a - window), b + window
    if sentence:  # the owner's number belongs to his sentence, not his whole message
        cut = [m.end() for m in re.finditer(r"[.!?\n]\s", text[lo:a])]
        lo = lo + cut[-1] if cut else lo
        m = re.search(r"[.!?\n](?:\s|$)", text[b:hi])
        hi = b + m.start() if m else hi
    win = text[lo:hi].lower()
    toks = re.findall(r"[a-z][a-z0-9_]{2,}", re.sub(r"'s\b", "", win))
    out = set()
    for t in toks:
        for part in t.split("_"):
            if len(part) >= 3 and part not in _STOP and not part.isdigit():
                out.add(part)
    return frozenset(out)


def _quoted(text: str, start: int) -> bool:
    """Inside a quote on its own line: quoting someone ("you only used twelve percent") is not setting a value."""
    line = text[text.rfind("\n", 0, start) + 1:start]
    return line.count('"') % 2 == 1 or line.count("“") > line.count("”")


def quantities(text: str, settings_only: bool, owner: bool = False) -> list[Q]:
    out: list[Q] = []
    if not text:
        return out
    seen: set[tuple[int, int]] = set()

    def add(m, val_s: str, unit: str, start: int, end: int, key: bool = False):
        if any(s <= start < e for s, e in seen):
            return
        v = _words_to_num(val_s)
        if v is None:
            return
        before = text[max(0, start - 60):start]
        setting = key or bool(RX_SET.search(before))
        if RX_UNDO.search(before) or (not key and _quoted(text, start)):
            setting = False
        if settings_only and not setting:
            return
        seen.add((start, end))
        subj = _subject(text, start, end, OWNER_WINDOW, sentence=True) if owner else _subject(text, start, end)
        out.append(Q(v, unit, m.group(0).strip(), subj, setting))

    for m in RX_KEY.finditer(text):
        k = m.group(2).lower()
        unit = "%" if k in ("pct", "percent") else _COUNT_UNITS.get(k.rstrip("s"), k)
        add(m, m.group(3), unit, m.start(), m.end(), key=True)
    for m in RX_PCT.finditer(text):
        add(m, m.group(1), "%", m.start(), m.end())
    for m in RX_COUNT.finditer(text):
        add(m, m.group(1), _COUNT_UNITS[m.group(2).lower().rstrip("s") if m.group(2).lower() != "retries"
                                         else "retries"], m.start(), m.end())
    return out


def _fmt(q: Q) -> str:
    v = int(q.value) if q.value == int(q.value) else q.value
    return f"{v}%" if q.unit == "%" else f"{v} {q.unit}"


def _outgoing(tool: str, args: dict) -> tuple[str, str]:
    """(text to check, prior text whose values are not new). Only new values in a patch count."""
    if tool == "patch":
        return str(args.get("new_string") or ""), str(args.get("old_string") or "")
    if tool == "write_file":
        return str(args.get("content") or ""), ""
    if tool == "terminal":
        return str(args.get("command") or ""), ""
    if tool == "kanban_create":
        return f"{args.get('title', '')}\n{args.get('body', '')}", ""
    if tool == "kanban_comment":
        return str(args.get("body") or ""), ""
    if tool == "delegate_task":
        parts = [str(args.get("goal") or ""), str(args.get("context") or "")]
        for t in args.get("tasks") or []:
            if isinstance(t, dict):
                parts += [str(t.get("goal") or ""), str(t.get("context") or "")]
        return "\n".join(parts), ""
    return "", ""


def _strip_carried(text: str) -> str:
    """The verbatim block appended by verbatim.directive is his words, not ours."""
    i = text.find(verbatim.MARK)
    return text[:i] if i >= 0 else text


def _same_subject(common: frozenset) -> bool:
    return len(common) >= 2 or any(t in ENTITIES or any(c.isdigit() for c in t) for t in common)


def conflicts(owner_msgs: list[str], outgoing: str, prior: str = "") -> list[tuple[Q, Q]]:
    owner = [q for m in owner_msgs for q in quantities(m, settings_only=False, owner=True)]
    if not owner:
        return []
    old = {(q.unit, q.value) for q in quantities(prior, settings_only=False)}
    bad = []
    for q in quantities(_strip_carried(outgoing), settings_only=True):
        if (q.unit, q.value) in old:
            continue
        near = [o for o in owner if o.unit == q.unit and _same_subject(o.subject & q.subject)]
        if near and all(o.value != q.value for o in near):
            bad.append((max(near, key=lambda o: len(o.subject & q.subject)), q))
    return bad


def check(tool_name: str, args: Any, session_id: str) -> dict | None:
    """pre_tool_call: a block directive when outgoing text changes one of the owner's numbers, else None."""
    if tool_name not in TOOLS or not isinstance(args, dict) or not session_id:
        return None
    msgs = [m["text"] for m in verbatim.recall(session_id)]
    if not msgs:
        return None
    text, prior = _outgoing(tool_name, args)
    bad = conflicts(msgs, text, prior)
    if not bad:
        return None
    o, q = bad[0]
    more = f" (+{len(bad) - 1} more)" if len(bad) > 1 else ""
    return {"action": "block", "message": (
        f"Kevin said {_fmt(o)}; this writes {_fmt(q)}{more}. Use his number or ask him. "
        f"His words: \"{o.said}\" (...{' '.join(sorted(o.subject & q.subject)[:4])}...); yours: \"{q.said}\". "
        "Do not cap below his number for safety: the margin is his call. "
        "If this is a reading, not a limit, say it without a limit word (stop/cap/until/>=).")}
