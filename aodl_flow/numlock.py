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

import logging
import re
from dataclasses import dataclass
from typing import Any

from . import envlocal, verbatim

log = logging.getLogger(__name__)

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
# An estimate, not a setting: a percent that is the share of a dollar figure ("$410-690 (26-43%)", "saves $150 = 9%"),
# "Target cut: $410-690 (26-43%)" in a plan file hit the number lock on 12-02 (Kevin's 99% was a usage level; the
# plan's 43% is a saving estimate). Only the dollar-figure shape: "~", "about" or a bare range can still be a limit.
RX_ESTIMATE = re.compile(r"\$\s?[\d,.]+[kKmM]?(?:\s*[-–]\s*\$?[\d,.]+[kKmM]?)?\s*[(=,:]?\s*(?:~\s*)?"
                         r"(?:\d+(?:\.\d+)?\s*[-–]\s*)?$", re.I)
# "replace every 99% with 100%", "not 99%", "instead of 99%": naming the wrong number to undo it is fine
RX_UNDO = re.compile(r"(?:\breplac(?:e|es|ed|ing)\b|\binstead of\b|\bnot\b|\bnever\b|\bno longer\b|\bwas\b|\bwrong\b|"
                     r"\bfrom\b|\bremove\b|\bdrop(?:s|ped)?\b|\bignor(?:e|es|ed|ing)\b)[^.\n]{0,24}$", re.I)
# Kevin negating his own earlier number ("ignore 15%", "drop the 15%", "instead of 99%") (T0 N120). Narrower than
# RX_UNDO: "not"/"from"/"was" are too common in his asks ("do not stop until 100%"). It only voids the first number
# after the word: in "replace 99% with 100%" the 100% stays his.
RX_OWNER_UNDO = re.compile(r"(?:\bignor(?:e|ing)\b|\bdrop(?:ped)?\b|\breplac(?:e|ing)\b|\binstead of\b|\bforget\b|"
                           r"\bscrap\b|\bno longer\b)[^.\n\d%]{0,24}$", re.I)
# Limit role of a number (T0 N99): Kevin's "hard limit at 3%" is not changed by a separate "RECLAIM (10%)" or
# "RESUME (6%)" tier. The nearest role word before the number on its line decides; a key name counts too.
_ROLES = (("warn", r"warn(?:ing|s)?|soft|alert(?:s|ing)?|notify|nudge|early|reclaim(?:s|ing)?|clean ?up"),
          ("resume", r"resum(?:e|es|ed|ing)|recover(?:s|y|ed)?|unpause|lift(?:s|ed)?|clear(?:s|ed)?|back (?:to|above)"),
          ("hard", r"hard|stop(?:s|ped|ping)?|estop|halt(?:s|ed)?|pause(?:s|d)?|kill(?:s|ed)?|floor|ceiling|caps?|"
                   r"capped|abort(?:s|ed)?|freeze"))
RX_ROLE = re.compile("|".join(rf"(?P<{n}>\b(?:{rx})\b)" for n, rx in _ROLES), re.I)
ROLE_WINDOW = 48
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
            "proton", "kvnloo", "rajan", "disk", "storage", "advisor"}
ENTITIES |= envlocal.get_list("AODL_HOST_NAMES")  # machine names, kept in .env.local
WINDOW = 140
OWNER_WINDOW = 80


@dataclass
class Q:
    value: float
    unit: str
    said: str
    subject: frozenset
    setting: bool = True
    role: str | None = None  # hard / warn / resume, or None (no role word before it)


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


def _role(text: str, start: int, key_name: str = "") -> str | None:
    """Limit role of the number at start: the last role word before it on its line (or in its key name)."""
    lo = max(text.rfind("\n", 0, start) + 1, start - ROLE_WINDOW)
    hits = list(RX_ROLE.finditer(text[lo:start].replace("_", " ")))
    hits += list(RX_ROLE.finditer(key_name.replace("_", " ")))
    return hits[-1].lastgroup if hits else None


def _same_role(o: Q, q: Q) -> bool:
    """A number with no role word is a limit (hard), his and ours. A warn or resume tier is only compared to the
    same tier: his "back above 15%" (resume) does not pin an unlabelled "<10%", and our RECLAIM (10%) does not
    change his "hard limit at 3%"."""
    return (q.role or "hard") == (o.role or "hard")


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
        if owner and RX_OWNER_UNDO.search(before):
            return  # he voided this number himself ("ignore 15%"): it is not his number any more
        setting = key or bool(RX_SET.search(before))
        if not key and unit == "%" and RX_ESTIMATE.search(before):
            setting = False
        if RX_UNDO.search(before) or (not key and _quoted(text, start)):
            setting = False
        if settings_only and not setting:
            return
        seen.add((start, end))
        subj = _subject(text, start, end, OWNER_WINDOW, sentence=True) if owner else _subject(text, start, end)
        out.append(Q(v, unit, m.group(0).strip(), subj, setting, _role(text, start, m.group(1) if key else "")))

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


def voided(text: str) -> set[tuple[str, float]]:
    """(unit, value) pairs the owner voids in this message ("ignore 15%", "drop the 15% floor")."""
    text, out = text or "", set()
    hits = [(m, "%") for m in RX_PCT.finditer(text)]
    hits += [(m, _COUNT_UNITS[m.group(2).lower().rstrip("s") if m.group(2).lower() != "retries" else "retries"])
             for m in RX_COUNT.finditer(text)]
    for m, unit in hits:
        v = _words_to_num(m.group(1))
        if v is not None and RX_OWNER_UNDO.search(text[max(0, m.start() - 60):m.start()]):
            out.add((unit, v))
    return out


def owner_quantities(owner_msgs: list[str]) -> list[Q]:
    """His numbers, oldest message first. A number he voids later ("ignore 15%") drops his earlier mentions of it;
    saying it again after that pins it again."""
    owner: list[Q] = []
    for m in owner_msgs:
        gone = voided(m)
        owner = [o for o in owner if (o.unit, o.value) not in gone]
        owner += quantities(m, settings_only=False, owner=True)
    return owner


def conflicts(owner_msgs: list[str], outgoing: str, prior: str = "") -> list[tuple[Q, Q]]:
    owner = owner_quantities(owner_msgs)
    if not owner:
        return []
    old = {(q.unit, q.value) for q in quantities(prior, settings_only=False)}
    bad = []
    for q in quantities(_strip_carried(outgoing), settings_only=True):
        if (q.unit, q.value) in old:
            continue
        near = [o for o in owner if o.unit == q.unit and _same_role(o, q) and _same_subject(o.subject & q.subject)]
        if near and all(o.value != q.value for o in near):
            bad.append((max(near, key=lambda o: len(o.subject & q.subject)), q))
    return bad


MODES = ("off", "warn", "block")
# off: replayed over a larger history than the set the rules were tuned on, most of what it flagged was not a changed
# number. A check that is usually wrong must not stop unrelated work unless the owner asks for it.
DEFAULT_MODE = "off"


def mode_of(value: Any) -> str:
    """numlock_mode from config: off | warn | block. Anything else is the default, and is logged."""
    v = str(value or "").strip().lower()
    if v in MODES:
        return v
    if v:
        log.warning("aodl: numlock_mode %r is not one of %s; using %s", value, ", ".join(MODES), DEFAULT_MODE)
    return DEFAULT_MODE


def _find(tool_name: str, args: Any, session_id: str) -> list[tuple[Q, Q]]:
    if tool_name not in TOOLS or not isinstance(args, dict) or not session_id:
        return []
    msgs = [m["text"] for m in verbatim.recall(session_id)]
    if not msgs:
        return []
    text, prior = _outgoing(tool_name, args)
    return conflicts(msgs, text, prior)


def warning(tool_name: str, args: Any, session_id: str) -> str | None:
    """warn mode (transform_tool_result): one line appended to the tool's result, or None."""
    bad = _find(tool_name, args, session_id)
    if not bad:
        return None
    o, q = bad[0]
    more = f" (+{len(bad) - 1} more)" if len(bad) > 1 else ""
    return (f"[aodl number lock, warn] Kevin said {_fmt(o)}; this writes {_fmt(q)}{more}. His words: \"{o.said}\"; "
            f"yours: \"{q.said}\". If you changed his number, put his number back or ask him.")


def check(tool_name: str, args: Any, session_id: str, mode: str = "block") -> dict | None:
    """pre_tool_call: in block mode, a block directive when outgoing text changes one of the owner's numbers.
    In warn mode nothing happens before the call (warning() decorates the result instead). None = let it through."""
    if mode_of(mode) != "block":
        return None
    bad = _find(tool_name, args, session_id)
    if not bad:
        return None
    o, q = bad[0]
    more = f" (+{len(bad) - 1} more)" if len(bad) > 1 else ""
    return {"action": "block", "message": (
        f"Kevin said {_fmt(o)}; this writes {_fmt(q)}{more}. Use his number or ask him. "
        f"His words: \"{o.said}\" (...{' '.join(sorted(o.subject & q.subject)[:4])}...); yours: \"{q.said}\". "
        "Do not cap below his number for safety: the margin is his call. "
        "If this is a reading, not a limit, say it without a limit word (stop/cap/until/>=).")}
