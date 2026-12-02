"""Spoken/typed phrase -> orchestration request.

People talk the way they talk ("throw 5 agents at the landing page, best of, I wanna pick"). This pulls out only
what they said outright: agent count, pattern words, harness, expected outcome, taste domain. Anything they did not
say stays None so the planner (or the say-policy) fills it, never a silent guess dressed as their words.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from .patterns import MAX_AGENTS, PATTERNS

NUM = {"one": 1, "a": 1, "an": 1, "single": 1, "two": 2, "couple": 2, "pair": 2, "three": 3, "few": 3, "four": 4,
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
                       rf"\b(\d{{1,2}})[- ]way\b|\b({_NUMW})-way\b|\bx\s?(\d{{1,2}})\b", re.I)  # not "a way"/"one way"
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
# Topology trees: "1 Opus managing 5 Sonnet managing 5 Haiku each", "one opus agent over three haiku agents".
# Each step is <count> <model or role> [agent(s)|manager(s)|...]; steps join with managing/over/leading/->.
# Counts after the first are per parent ("each" is optional: a tree's lower counts are always per manager).
MODELS = ("opus", "sonnet", "haiku", "fable", "codex", "grok", "free", "hermes", "claude", "gpt")
MAX_TREE = 64  # largest tree we build; above it the contract is refused with the reason, never clamped
_ROLE_NOUN = r"(?:agents?|managers?|workers?|leads?|subagents?|bots?|lanes?)"
_STEP = (rf"(\d{{1,2}}|{_NUMW})\s+(?:x\s*)?(?:({'|'.join(MODELS)})(?:[-\w.]*)\s*(?:{_ROLE_NOUN})?|({_ROLE_NOUN}))")
_JOIN = r"\s*(?:,\s*)?(?:each\s+)?(?:managing|manages|manage|over(?:seeing)?|leading|leads|supervising|running|->|→|=>|with)\s+"
RX_TREE = re.compile(rf"\b{_STEP}(?:{_JOIN}{_STEP}){{1,4}}(?:\s+each)?\b", re.I)
RX_STEP = re.compile(_STEP, re.I)


def parse_tree(text: str) -> tuple[list[dict], str] | None:
    """([{"model", "count"}, ...], matched text) for a stated tree; None when the text states no tree."""
    m = RX_TREE.search(text)
    if not m:
        return None
    levels = []
    for st in RX_STEP.finditer(m.group(0)):
        k = st.group(1).lower()
        levels.append({"model": (st.group(2) or "").lower() or None, "count": int(k) if k.isdigit() else NUM[k]})
    return (levels, m.group(0)) if len(levels) >= 2 else None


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
_AESTHETIC_CORE = (r"look(?:s|ing)?|feel(?:s)?(?! like)|pretty|ugly|clean(?:er)?|clutter(?:ed)?|vibe|style|"
                   r"beautiful|gorgeous|polish(?:ed)?|sleek|minimal|bold|warm|taste|aesthetic|redo the")
RX_AESTHETIC = re.compile(rf"\b({_AESTHETIC_CORE}|"
                          r"(?:less|more) (?!\w+ly\b)\w+)\b", re.I)  # "more thoroughly" is not a style cue
# Long messages: "this matters less now", "more robust tests" are not style cues; only the core words count there.
RX_AESTHETIC_CORE = re.compile(rf"\b({_AESTHETIC_CORE})\b", re.I)
# 11-29: a 4k-char reflective research ask became a UI critic loop: "iterate" from "I might have continued to iterate
# on it", ui taste from "i also previously really liked omp's ux", the hook from "it might be better suited for running
# a hundred agents". So: counts and pattern words in hypothetical sentences are not asks, weak prose words (then, lead,
# options, ux ...: GENERIC) pick a pattern only in a short message or next to a count/agents cue, and a long message
# needs a taste word and a core style cue in the same sentence.
SHORT_WORDS = 30
# Explicit framing makes the whole sentence hypothetical. A modal makes only its own clause hypothetical, and only in
# its musing form: "might <verb>" (not "might want to"), or "may/could/would (not) be/have/seem ...". Request forms
# keep their counts: "I would like 3 agents", "could we run 5", "you may use 4", "spawn 5 agents, it would be faster".
RX_HYPOTHETICAL = re.compile(r"\b(?:suppose|imagine|hypothetical(?:ly)?|in theory|let'?s say|what if)\b", re.I)
# Review round 2: also requests, not musing: "might as well / might need", evaluative "would be great/nice to ...",
# and "could have 3 agents look" ("have" + object). "have" is musing only as a perfect: "could have been/done/tried".
_ADV = r"(?:not|never|also|even|just|really|probably|actually|so|very|super|pretty|honestly)\s+"
_EVAL = (r"(?:great|nice|awesome|cool|good|helpful|ideal|dope|sick|amazing|perfect|lovely|fantastic|useful|best|"
         r"smart|wise|sensible|reasonable|worth(?:while|\s+it)?|better\s+(?:if|to)|"
         r"an?\s+(?:good|great|nice|smart|better|safe|solid|decent|reasonable|sensible|wise)\s+"
         r"(?:idea|move|call|plan|option|bet|start))\b")
# Review round 4: "might be worth running 3 agents" / "may be a good idea to run 3" are soft proposals, not musing.
_NOT_PARTICIPLE = r"(?!(?:\w*teen|ten|seven|eleven|dozen|even|often|open|token|screen|kitchen|garden|children)\b)"
# Review round 3: "might" has the same musing shape as may/could/would ("we might run 5 agents" is a proposal).
RX_MUSING = re.compile(rf"\b(?:might|may|could|would)(?:n'?t)?\s+(?:{_ADV})*"
                       rf"(?:be\b(?!\s+(?:{_ADV})*{_EVAL})|"
                       rf"have\s+(?:{_ADV})*{_NOT_PARTICIPLE}(?:been|done|gone|had|run|made|got|come|put|set|kept|left|found|"
                       r"thought|said|built|sent|spent|went|\w+ed|\w+en)\b|"
                       r"seem\b|become\b|end up\b)", re.I)
RX_CLAUSE_SPLIT = re.compile(r"[,;:]|\s+(?=(?:but|because|since|so|though|although|whereas)\b)", re.I)
RX_SENT = re.compile(r"[^.!?\n]+")


def _unmused(s: str) -> str:
    """The sentence minus its musing clauses ("it might be better suited for N agents", "I might have iterated")."""
    return ", ".join(c.strip() for c in RX_CLAUSE_SPLIT.split(s) if c.strip() and not RX_MUSING.search(c))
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
    levels: list[dict] | None = None  # a stated tree, top first: [{"model": "opus", "count": 1}, ...]

    def as_dict(self) -> dict:
        return asdict(self)


def _word_hit(text: str, word: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", text, re.I) is not None


def _count(t: str) -> re.Match | None:
    """RX_COUNT, but a bare "a" counts only right next to its noun: "a specialist bot profile" is not 1 agent."""
    pos = 0
    while (m := RX_COUNT.search(t, pos)) is not None:
        if m.group(1).lower() != "a" or re.fullmatch(r"a\s+\S+", m.group(0), re.I):
            return m
        pos = m.start() + 1
    return None


def _cue(s: str) -> bool:
    return bool(_count(s) or RX_BEST.search(s) or RX_COUNT2.search(s) or RX_MANY.search(s))


@dataclass
class _Scope:
    directive: str   # sentences that are not hypothetical: where counts and pattern names count
    generic: str     # where generic pattern words count: all of it if short, else only sentences with a count cue
    sentences: list[str]
    short: bool


def _scope(t: str) -> _Scope:
    sents = [s.strip() for s in RX_SENT.findall(t) if s.strip()]
    directive = [u for s in sents if not RX_HYPOTHETICAL.search(s) and (u := _unmused(s))]
    short = len(t.split()) <= SHORT_WORDS
    generic = directive if short else [s for s in directive if _cue(s)]
    return _Scope(" . ".join(directive), " . ".join(generic), directive, short)


def _generic(alias: str, pid: str) -> bool:
    return (pid == "dream_loop" and "dream" not in alias) or alias in GENERIC


def parse(text: str, agents: int | None = None, pattern: str | None = None, outcome: str | None = None) -> Request:
    r = Request(text=text.strip())
    t_all = RX_NAMED_SURFACE.sub(_neutral, r.text)
    sc = _scope(t_all)
    t = sc.directive
    tree = parse_tree(t)
    if tree:
        from .patterns import tree_total  # noqa: PLC0415
        r.levels, said = tree
        r.agents = tree_total(r.levels)
        r.pattern, r.pattern_said = "supervisor", said
        r.said.append(said)
    m = RX_BEST.search(t)
    if m:
        k = m.group(1).lower()
        r.agents = int(k) if k.isdigit() else NUM[k]
        r.pattern, r.pattern_said = "best_of_n", m.group(0)
        r.said.append(m.group(0))
    m = _count(t)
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
        hits = sorted(((a, pid) for pid, p in PATTERNS.items() for a in p.aliases
                       if _word_hit(sc.generic if _generic(a, pid) else t, a)),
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
    r.wants_pick = bool(RX_PICK.search(t))
    r.taste = _taste(sc, r.wants_pick)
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
    if r.agents is not None and not r.levels:
        r.agents = max(1, min(int(r.agents), MAX_AGENTS))
    return r


TASTE_WEAK = {"ui", "ux", "design", "style", "visual", "render", "video", "film"}
# Pattern words that are ordinary prose ("Then, we should", "it lead to rot", "a north star", "omp's ux"). They name
# a pattern only in a short message or in a sentence that also asks for agents. Every dream_loop word except "dream
# loop" itself is one too. Other aliases ("iterate", "loop", "in parallel", "manager", "swarm", "best of") count in
# any sentence that is not hypothetical: "you can ... continuously iterate on the issue" is an ask, "I might have
# continued to iterate on it" is not.
GENERIC = {"then", "until", "lead", "split", "options", "star", "chain", "stages", "race", "market", "bid", "bidding",
           "peers", "sections", "each one", "divide", "recursive", "hierarchy", "just do it", "paired", "raid",
           "full cycle", "compete", "voting", "candidates", "variants", "critic", "evaluator", "keep going",
           "orchestrator"}


def _taste(sc: _Scope, wants_pick: bool) -> str | None:
    """Short message: a strong word, or a weak word plus any style cue. Long message: per sentence, a taste word
    plus a core style cue (or the user asked to pick), so a passing "i liked omp's ux" is not a taste call."""
    def hit(s: str, words) -> bool:
        return any(_word_hit(s, w) for w in words)
    for dom, words in TASTE.items():
        if sc.short:
            t = " . ".join(sc.sentences)
            if hit(t, words["strong"]) or (RX_AESTHETIC.search(t) and hit(t, words["weak"])):
                return dom
            continue
        for s in sc.sentences:
            if (hit(s, words["strong"]) and (wants_pick or RX_AESTHETIC_CORE.search(s))) or \
                    (RX_AESTHETIC_CORE.search(s) and hit(s, words["weak"])):
                return dom
    return None


def _resolve(name: str) -> str | None:
    n = name.strip().lower().replace("-", "_").replace(" ", "_")
    if n in PATTERNS:
        return n
    for pid, p in PATTERNS.items():
        if name.strip().lower() in p.aliases or n == p.name.lower().replace(" ", "_"):
            return pid
    return None


def has_orchestration_signal(text: str) -> bool:
    """Cheap check for the pre_llm_call hook: did the user ask for agents/a pattern (not muse about them)?"""
    sc = _scope(RX_NAMED_SURFACE.sub(_neutral, text))   # "tighten the feedback loop" is a goal, not a loop ask
    if _cue(sc.directive):
        return True
    structural = [(a, pid) for pid, p in PATTERNS.items() for a in p.aliases if pid != "dream_loop" and len(a) > 3]
    if any(_word_hit(sc.generic if _generic(a, pid) else sc.directive, a)
           for a, pid in structural if a not in {"then", "split", "until", "lead", "options"}):
        return True
    return bool(RX_AODL_ASK.search(text)) or any(_word_hit(sc.directive, a) for a in ("dream loop", "dreamloop"))
