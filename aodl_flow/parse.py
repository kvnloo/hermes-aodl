"""Spoken/typed phrase -> orchestration request.

People talk the way they talk ("throw 5 agents at the landing page, best of, I wanna pick"). This pulls out only
what they said outright: agent count, pattern words, harness, expected outcome, taste domain. Anything they did not
say stays None so the planner (or the say-policy) fills it, never a silent guess dressed as their words.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from .patterns import MAX_AGENTS, PATTERNS

NUM = {"one": 1, "a": 1, "single": 1, "two": 2, "couple": 2, "pair": 2, "three": 3, "few": 3, "four": 4,
       "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "dozen": 12}
_NUMW = "|".join(sorted(NUM, key=len, reverse=True))
RX_COUNT = re.compile(rf"\b(\d{{1,2}}|{_NUMW})\s+(?:\w+\s+)?(agents?|lanes?|workers?|bots?|codex(?:es)?|"
                      rf"variants?|candidates?|options?|versions?|scouts?)\b", re.I)
RX_BEST = re.compile(rf"\bbest[- ]of[- ](\d{{1,2}}|{_NUMW})\b", re.I)
# "swarm of 2", "team of five", "3-way", "x4", "with 6"
_GROUP = sorted({"team", "squad", "group", "pool", "panel", "fleet", "bunch", "army"} |
                {a for p in PATTERNS.values() for a in p.aliases if " " not in a and a.isalpha() and len(a) > 3},
                key=len, reverse=True)
RX_COUNT2 = re.compile(rf"\b(?:{'|'.join(map(re.escape, _GROUP))})\s+(?:of|with)\s+(\d{{1,2}}|{_NUMW})\b|"
                       rf"\b(\d{{1,2}}|{_NUMW})[- ]way\b|\bx\s?(\d{{1,2}})\b", re.I)
RX_OUTCOME = re.compile(r"\b(?:i (?:want|expect|need)|so that|the outcome (?:is|should be)|done when|"
                        r"until|end result|goal is)\b[:,]?\s*(.+)", re.I)
HARNESS = {"codex": ("codex", "gpt", "sol"), "claude": ("claude", "opus", "sonnet"),
           "hermes": ("hermes",), "grok": ("grok",)}
# strong: the word alone makes it a taste call. weak: only with an aesthetic cue (RX_AESTHETIC), since "page",
# "screen", "edit", "name", "voice" are just as often plain technical work.
TASTE = {
    "ui": {"strong": ("ui", "ux", "design", "look and feel", "theme", "colors", "colours", "font", "typography",
                      "animation", "motion", "hero", "landing page"),
           "weak": ("layout", "screen", "page", "view", "dashboard", "widget", "home view", "app", "icon")},
    "video": {"strong": ("video", "film", "fframes", "trailer", "montage", "cinematic"),
              "weak": ("clip", "edit", "cut", "scene", "shot")},
    "audio": {"strong": ("music", "score", "soundtrack", "sfx", "jingle"),
              "weak": ("sound", "voice", "tts")},
    "words": {"strong": ("naming", "tagline", "headline", "slogan", "copywriting"),
              "weak": ("name", "copy", "tone", "writeup", "post", "readme")},
    "3d": {"strong": ("blender", "glb", "3d render", "3d model"),
           "weak": ("render", "model", "scene")},
}
RX_AESTHETIC = re.compile(r"\b(look(?:s|ing)?|feel(?:s)?|pretty|ugly|clean(?:er)?|clutter(?:ed)?|vibe|style|"
                          r"beautiful|gorgeous|polish(?:ed)?|sleek|minimal|bold|warm|taste|aesthetic|redo the|"
                          r"less \w+|more \w+)\b", re.I)
RX_PICK = re.compile(r"\b(i(?:'ll| will| wanna| want to)? (?:pick|choose|decide)|let me (?:pick|choose|see)|"
                     r"show me (?:options|variants|a few)|my call|i want a say)\b", re.I)
RX_HANDSOFF = re.compile(r"\b(you (?:decide|pick|choose)|don'?t ask|no questions|just do it|your call)\b", re.I)


@dataclass
class Request:
    text: str
    agents: int | None = None
    pattern: str | None = None
    pattern_said: str | None = None
    harness: str | None = None
    outcome: str | None = None
    taste: str | None = None
    goal: str | None = None          # the job, parsed from the words (None = could not parse; never invented)
    guards: list[str] = field(default_factory=list)  # "don't deploy" / "without asking" clauses, verbatim
    wants_pick: bool = False
    hands_off: bool = False
    said: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


def _word_hit(text: str, word: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", text, re.I) is not None


RX_GUARD = re.compile(r"(?:^|(?<=[.;,!?])\s+|\s+(?:and|but|then)\s+)((?:do not|don'?t|never|without|no)\b[^.;!?]*)", re.I)
_LEAD = re.compile(r"^\W*(?:(?:hey|please|ok(?:ay)?|so|and|then|can you|could you|i (?:want|need|wanna) you to|"
                   r"let'?s|throw|put|spin up|set up|give me|get me|use|run|do|have|with|using|on|at|to|for|of|in|"
                   r"about|across)\b\W*)+", re.I)


def extract_goal(text: str, drop: list[str], guards: list[str], outcome_clause: str | None) -> str | None:
    """The job itself: the user's sentence minus orchestration scaffolding (counts, pattern words, harness,
    'I wanna pick'), the expected-outcome clause and the guard clauses. Only ever a cut-down copy of what was
    said; None when nothing meaningful is left."""
    t = text
    for piece in [outcome_clause, *guards, *drop]:
        if piece:
            t = re.sub(re.escape(piece), " ", t, count=1, flags=re.I)
    for rx in (RX_PICK, RX_HANDSOFF):
        t = rx.sub(" ", t)
    t = re.sub(r"\s+([,.;:])", r"\1", re.sub(r"\s+", " ", t))
    t = _LEAD.sub("", t.strip())
    t = re.sub(r"(?:\s*[,;]|\s+(?:and|but|then|so|with|using))*\W*$", "", t).strip(" ,;:-")
    return t if len(t) >= 3 and re.search(r"[A-Za-z0-9]{2,}", t) else None


def parse(text: str, agents: int | None = None, pattern: str | None = None, outcome: str | None = None) -> Request:
    r = Request(text=text.strip())
    t = r.text
    m = RX_BEST.search(t)
    if m:
        k = m.group(1).lower()
        r.agents = int(k) if k.isdigit() else NUM[k]
        r.pattern, r.pattern_said = "best_of_n", m.group(0)
        r.said.append(m.group(0))
    m = RX_COUNT.search(t)
    if m and r.agents is None:
        k = m.group(1).lower()
        r.agents = int(k) if k.isdigit() else NUM[k]
        r.said.append(m.group(0))
        if re.match(r"(variants?|candidates?|options?|versions?)", m.group(2), re.I) and not r.pattern:
            r.pattern, r.pattern_said = "best_of_n", m.group(2)
    m = RX_COUNT2.search(t)
    if m and r.agents is None:
        k = next(g for g in m.groups() if g).lower()
        r.agents = int(k) if k.isdigit() else NUM[k]
        r.said.append(m.group(0))
    if not r.pattern:
        # longest alias first so "dream loop" beats "loop" and "best of" beats nothing
        hits = sorted(((a, pid) for pid, p in PATTERNS.items() for a in p.aliases if _word_hit(t, a)),
                      key=lambda x: -len(x[0]))
        # taste words alone ("ui") are weak: only pick dream_loop from them when no structural word was said
        strong = [h for h in hits if not (h[1] == "dream_loop" and h[0] in TASTE_WEAK)]
        pick = strong[0] if strong else (hits[0] if hits else None)
        if pick:
            r.pattern_said, r.pattern = pick
            r.said.append(pick[0])
    for h, words in HARNESS.items():
        if any(_word_hit(t, w) for w in words):
            r.harness = h
            break
    m = RX_OUTCOME.search(t)
    oc_clause = m.group(0) if m else None
    if m:
        o = m.group(1).strip().rstrip(".")
        # "I want it calmer" -> "calmer"; "I want to see two cards" -> "see two cards"
        o = re.sub(r"^(?:it|this|that|them|to be|to)\s+(?:to be\s+|be\s+)?", "", o, flags=re.I)
        r.outcome = o[:300] or None
    aesthetic = bool(RX_AESTHETIC.search(t))
    for dom, words in TASTE.items():
        if any(_word_hit(t, w) for w in words["strong"]) or (aesthetic and any(_word_hit(t, w)
                                                                             for w in words["weak"])):
            r.taste = dom
            break
    r.wants_pick = bool(RX_PICK.search(t))
    r.hands_off = bool(RX_HANDSOFF.search(t))
    r.guards = [g.strip(" ,") for g in RX_GUARD.findall(t.replace(oc_clause, " ") if oc_clause else t)]
    drop = list(r.said)
    for w in HARNESS.get(r.harness or "", ()):
        m2 = re.search(rf"[,;]?\s*(?:with |using |on )?\b{re.escape(w)}\b", t, re.I)
        if m2:
            drop.append(m2.group(0))
    r.goal = extract_goal(t, drop, r.guards, oc_clause)
    # explicit args from the caller (a tool call, the voice planner) win over the text
    if agents:
        r.agents = agents
    if pattern:
        r.pattern = _resolve(pattern) or r.pattern
    if outcome:
        r.outcome = outcome
    if r.agents is not None:
        r.agents = max(1, min(int(r.agents), MAX_AGENTS))
    return r


TASTE_WEAK = {"ui", "ux", "design", "style", "visual", "render", "video", "film"}


def _resolve(name: str) -> str | None:
    n = name.strip().lower().replace("-", "_").replace(" ", "_")
    if n in PATTERNS:
        return n
    for pid, p in PATTERNS.items():
        if name.strip().lower() in p.aliases or n == p.name.lower().replace(" ", "_"):
            return pid
    return None


def has_orchestration_signal(text: str) -> bool:
    """Cheap check for the pre_llm_call hook: did the user talk about agents/patterns at all?"""
    if RX_COUNT.search(text) or RX_BEST.search(text) or RX_COUNT2.search(text):
        return True
    structural = [a for pid, p in PATTERNS.items() for a in p.aliases if pid != "dream_loop" and len(a) > 3]
    if any(_word_hit(text, a) for a in structural if a not in {"then", "split", "until", "lead", "options"}):
        return True
    return any(_word_hit(text, a) for a in ("dream loop", "dreamloop", "aodl", "contract"))
