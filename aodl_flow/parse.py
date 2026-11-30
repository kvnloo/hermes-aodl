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
# Plural agents with no number: "by spawning agents", "fan out", "use several agents". Not one agent (11-28:
# "USE IT EFFECTIVELY by spawning agents" became Solo x1).
RX_MANY = re.compile(r"\b(?:spawn(?:s|ing)?|launch(?:es|ing)?|start(?:s|ing)?|use|using|run(?:s|ning)?|throw(?:ing)?|"
                     r"fire up|kick off|deploy(?:ing)?|send(?:ing)?|dispatch(?:ing)?)\s+(?:\w+\s+){0,2}?"
                     r"(?:agents|subagents|sub-agents|lanes|workers|bots|codexes)\b|"
                     r"\b(?:multiple|several|many|some|more|parallel|a bunch of|lots of)\s+(?:\w+\s+)?"
                     r"(?:agents|subagents|sub-agents|lanes|workers)\b|\bfan(?:ning)?[- ]?out\b", re.I)
# "aodl" alone is a word Kevin uses about the plugin ("even with aodl, you have trouble ..."), not a request.
RX_AODL_ASK = re.compile(r"\b(?:run|put|send|do|push|route|use|start|kick off)\s+(?:it|this|that|these|them|the \w+)?"
                         r"\s*(?:through|via|with|as|in|into|on)?\s*(?:an?\s+)?aodl\b|\baodl[_ ](?:run|plan)\b|"
                         r"^\s*/aodl\b", re.I)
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
                          r"(?:less|more) (?!\w+ly\b)\w+)\b", re.I)  # "more thoroughly" is not a style cue
RX_PICK = re.compile(r"\b(i(?:'ll| will| wanna| want to)? (?:pick|choose|decide)|let me (?:pick|choose|see)|"
                     r"show me (?:options|variants|a few)|my call|i want a say)\b", re.I)
# "the taste canvas/board/atlas" names an app, not a taste call (11-29: a 5-lane build was misread as a 3-variant dream loop)
# "tighten the feedback loop" / "north star goals" are goals, not pattern names (loop -> critic, star -> supervisor)
RX_NAMED_SURFACE = re.compile(r"\btaste[- ](?:canvas|board|atlas|app|surface|view|skill)s?\b|"
                              r"\bfeedback[- ]loops?\b|\bnorth[- ]stars?\b", re.I)


def _neutral(m: re.Match) -> str:
    s = m.group(0).lower()
    return "app" if s.startswith("taste") else s.replace(" ", "").replace("-", "")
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
    wants_pick: bool = False
    hands_off: bool = False
    many: bool = False          # said agents (plural) with no number
    said: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


def _word_hit(text: str, word: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", text, re.I) is not None


def parse(text: str, agents: int | None = None, pattern: str | None = None, outcome: str | None = None) -> Request:
    r = Request(text=text.strip())
    t = RX_NAMED_SURFACE.sub(_neutral, r.text)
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
    m = RX_MANY.search(t)
    if m:
        r.many = True
        if m.group(0) not in r.said:
            r.said.append(m.group(0))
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
    if RX_COUNT.search(text) or RX_BEST.search(text) or RX_COUNT2.search(text) or RX_MANY.search(text):
        return True
    structural = [a for pid, p in PATTERNS.items() for a in p.aliases if pid != "dream_loop" and len(a) > 3]
    if any(_word_hit(text, a) for a in structural if a not in {"then", "split", "until", "lead", "options"}):
        return True
    return bool(RX_AODL_ASK.search(text)) or any(_word_hit(text, a) for a in ("dream loop", "dreamloop"))
