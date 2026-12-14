"""Spoken/typed phrase -> orchestration request.

People talk the way they talk ("throw 5 agents at the landing page, best of, I wanna pick"). This pulls out only
what they said outright: agent count, pattern words, harness, expected outcome, taste domain. Anything they did not
say stays None so the planner (or the say-policy) fills it, never a silent guess dressed as their words.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from .patterns import MAX_AGENTS, MODEL_TO_HARNESS, PATTERNS

NUM = {
    "one": 1, "a": 1, "an": 1, "single": 1, "two": 2, "couple": 2, "pair": 2, "three": 3, "few": 3, "four": 4,
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "dozen": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    "hundred": 100,
}
_NUM_SIMPLE = {k: v for k, v in NUM.items() if k != "hundred"}
_NUMW = "|".join(sorted(_NUM_SIMPLE, key=len, reverse=True))
_NUM_COMPOUND = (
    rf"(?:\d+|(?:(?:one|a|two|three)\s+hundred(?:\s+(?:and\s+)?(?:{_NUMW})(?:[- ](?:{_NUMW}))?)?)|"
    rf"(?:(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)[- ](?:one|two|three|four|five|six|seven|eight|nine))|"
    rf"(?:{_NUMW}))"
)

# Model & tier names (distinct from execution harness: e.g. model="haiku", harness="claude", placement="fx"/"boat").
MODEL_WORDS = (
    "opus", "sonnet", "haiku", "fable", "codex", "gpt", "grok", "gemini", "neon", "carbon",
    "luna", "terra", "sol", "astra", "daybreak", "groq", "sr",
)
TIER_MOD_MODELS = MODEL_WORDS + ("free", "local")
RX_FABLE_ADVISOR = re.compile(
    r"\b(?:fable\s+advisor|--advisor\s+fable|with\s+(?:the\s+)?(?:fable\s+)?advisor|"
    r"use\s+(?:the\s+)?advisor|advisor\s+on\s+(?:opus|sonnet|haiku))\b",
    re.I,
)
RX_BUDGET = re.compile(
    r"\b(?:\d+(?:\.\d+)?%\s+(?:weekly\s+)?(?:usage\s+)?budget|\$\d+(?:\.\d+)?k?\s*(?:overnight|budget|max|cap)?|"
    r"budget\s+of\s+[\$\d%a-z ._-]{2,40})\b",
    re.I,
)
RX_PUBLIC_OSS = re.compile(r"\b(?:sr:?free|vllm[- ]?sr|free[- ]?tier|groq|public\s+oss|zero[- ]?quota)\b", re.I)
RX_PROFILE_BOT = re.compile(
    r"\b(?:@?(director|poteto|matt|evolve|intel)|poteto\s+mode|the\s+director)\b",
    re.I,
)
_TIER_MODEL_RX = "|".join(sorted(TIER_MOD_MODELS + ("claude", "hermes"), key=len, reverse=True))
_AGENT_NOUN = r"(?:agents?|subagents?|sub-agents?|lanes?|workers?|bots?|codex(?:es)?|scouts?|supervisors?|managers?|leads?)"
_VARIANT_NOUN = r"(?:variants?|candidates?|options?|versions?)"
_MOD_TOKEN = (
    rf"(?:{_TIER_MODEL_RX}|tier|max|mini|pro|flash|warm|fast|cheap|parallel|independent|specialist|"
    r"research|coding|worker|lead|supervisor|sub|deep|audit|v?\d+(?:\.\d+)?|[&+/])"
)

# Explicit agent counts take priority over variant/version nouns ("show me a version ... using 50 haiku agents"
# must parse to 50 haiku agents, NEVER best_of_n x1 from "a version").
RX_AGENT_COUNT = re.compile(
    rf"\b({_NUM_COMPOUND})\s+(?:((?:{_MOD_TOKEN}\s+){{1,5}}|(?:\w+\s+))?)({_AGENT_NOUN})\b",
    re.I,
)
# Kept as an alias for callers importing RX_COUNT directly; uses unconstrained digit width (no \d{1,2} clamp).
RX_COUNT = RX_AGENT_COUNT
RX_VARIANT_COUNT = re.compile(
    rf"\b({_NUM_COMPOUND})\s+(?:((?:{_MOD_TOKEN}\s+){{1,3}}|(?:\w+\s+))?)({_VARIANT_NOUN})\b",
    re.I,
)
RX_BEST = re.compile(rf"\bbest[- ]of[- ]({_NUM_COMPOUND})\b", re.I)
# "swarm of 2", "team of five", "3-way", "x4", "with 6"
_GROUP = sorted({"team", "squad", "group", "pool", "panel", "fleet", "bunch", "army"} |
                {a for p in PATTERNS.values() for a in p.aliases if " " not in a and a.isalpha() and len(a) > 3},
                key=len, reverse=True)
RX_COUNT2 = re.compile(rf"\b(?:{'|'.join(map(re.escape, _GROUP))})\s+(?:of|with)\s+({_NUM_COMPOUND})\b|"
                       rf"\b(\d+)[- ]way\b|\b({_NUMW})-way\b|\bx\s?(\d+)\b", re.I)  # not "a way"/"one way"

# Multi-tier hierarchy expressions:
#   "5 opus agents manage 10 sonnet agents each, and each sonnet agent manages 5 haiku agents"
#   "3 opus -> 5 sonnet -> 4 haiku"
#   "1 haiku managing 2 haiku"
_TIER_VER = r"(?:\s+\d+(?:\.\d+)?)?"
RX_TIER_STEP = re.compile(
    rf"(?<![\w-])(?P<num>{_NUM_COMPOUND})\s*(?:x\s*)?"
    rf"(?:(?P<model>{_TIER_MODEL_RX}){_TIER_VER}(?:\s+(?:max|mini|pro|flash|tier))?(?:\s+(?P<role1>{_AGENT_NOUN}))?"
    rf"|(?P<role2>{_AGENT_NOUN}))(?![\w-])",
    re.I,
)
_MANAGE_VERB = (
    r"(?:manag(?:e|es|ing)|lead(?:s|ing)?|supervis(?:e|es|ing)|oversee(?:s|ing)?|"
    r"orchestrat(?:e|es|ing)|direct(?:s|ing)?|control(?:s|ling)?|over)"
)
_BRIDGE_VERB = rf"(?:{_MANAGE_VERB}|spawns?|runs?|has|have)"
RX_TIER_CONN = re.compile(
    r"(?:"
    r"\s*(?:->|→|=>)\s*"
    rf"|(?:\s+each)?\s*(?:[,;]\s*)?(?:each\s+)?{_MANAGE_VERB}\s+"
    rf"|\s*(?:each\s*)?(?:[,;]|\band\b|\bthen\b|\bwhere\b)+(?:\s*(?:and|then|where))?\s+"
    rf"(?:each|every)\s+(?:(?:{_TIER_MODEL_RX}){_TIER_VER}\s+)?(?:(?:{_AGENT_NOUN}|one)\s+)?{_BRIDGE_VERB}\s+"
    r")",
    re.I,
)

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
HARNESS = {
    "codex": ("codex", "gpt", "sol", "astra", "terra", "luna", "daybreak"),
    "claude": ("claude", "opus", "sonnet", "haiku", "fable"),
    "hermes": ("hermes", "neon", "gemini", "carbon"),
    "grok": ("grok",),
    "fx": ("fx",),
    "boat": ("boat.dev", "boat"),
    "rlm": ("rlm",),
    "pi": ("pi",),
}
RX_EXPLICIT_RUNTIME = re.compile(
    r"\b(?:on|via|with|in|using|through|to)\s+(?:an?\s+)?(boat\.dev|boat|fx|rlm|pi)\b",
    re.I,
)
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
# Split on sentence punctuation without breaking decimal versions ("5.5") or domains ("boat.dev").
RX_SENT_SPLIT = re.compile(r"(?:(?<!\w)\.|(?<=\w)\.(?!\w)|[!?]|\n)+")
RX_SENT = re.compile(r"[^.!?\n]+")  # kept for backwards compatibility with any direct importer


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
    model: str | None = None
    models: list[str] = field(default_factory=list)
    advisor: str | None = None
    profile: str | None = None
    budget: str | None = None
    public_oss: bool = False
    tiers: list[dict] = field(default_factory=list)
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


def _parse_num(s: str) -> int | None:
    raw = (s or "").strip().lower()
    if not raw:
        return None
    if raw.isdigit():
        return int(raw)
    if raw in NUM:
        return NUM[raw]
    parts = [p for p in raw.replace("-", " ").split() if p != "and"]
    if not parts:
        return None
    total, i = 0, 0
    while i < len(parts):
        p = parts[i]
        if i + 1 < len(parts) and parts[i + 1] == "hundred" and p in NUM:
            total += NUM[p] * 100
            i += 2
        elif p in NUM:
            total += NUM[p]
            i += 1
        else:
            return None
    return total if total > 0 else None


def _extract_models(text: str, allow_tier_words: bool = False) -> list[str]:
    """Return distinct model words in mention order."""
    if not text:
        return []
    words = TIER_MOD_MODELS if allow_tier_words else MODEL_WORDS
    hits: list[tuple[int, str]] = []
    for w in words:
        m = re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])", text, re.I)
        if m:
            hits.append((m.start(), w))
    hits.sort(key=lambda x: x[0])
    out: list[str] = []
    for _, w in hits:
        if w not in out:
            out.append(w)
    return out


def _extract_model(text: str, allow_tier_words: bool = False) -> str | None:
    ms = _extract_models(text, allow_tier_words=allow_tier_words)
    return ms[0] if ms else None


def _role_from_noun(noun: str | None) -> str | None:
    if not noun:
        return None
    n = noun.strip().lower()
    if n.startswith(("supervisor", "manager")):
        return "supervisor"
    if n.startswith("lead"):
        return "lead"
    if n.startswith(("worker", "scout")):
        return "worker"
    return None


def _parse_tiers(t: str) -> tuple[list[dict], str | None]:
    """Parse natural-language multi-tier trees like:
      - '5 opus agents manage 10 sonnet agents each, and each sonnet agent manages 5 haiku agents'
      - '3 opus -> 5 sonnet -> 4 haiku'
      - '1 haiku managing 2 haiku'
    Returns (tiers, matched_span). Preserves chains of any depth so over-deep trees fail closed later.
    """
    pos = 0
    best_chain: list[dict] = []
    best_span: str | None = None
    while (first := RX_TIER_STEP.search(t, pos)) is not None:
        steps = [first]
        end = first.end()
        while (conn := RX_TIER_CONN.match(t, end)) is not None:
            nxt = RX_TIER_STEP.match(t, conn.end())
            if nxt is None:
                break
            steps.append(nxt)
            end = nxt.end()
        if len(steps) >= 2:
            raw_tiers: list[dict] = []
            valid = True
            for i, sm in enumerate(steps):
                cnt = _parse_num(sm.group("num"))
                if cnt is None or cnt < 1:
                    valid = False
                    break
                # Guard bare "a" unless paired with an unambiguous model or explicit role noun
                if sm.group("num").strip().lower() in ("a", "an"):
                    m_tok = (sm.group("model") or "").lower()
                    if m_tok in ("free", "local") and not sm.group("role1"):
                        valid = False
                        break
                model = sm.group("model").lower() if sm.group("model") else None
                if model in ("claude", "hermes"):
                    # harness name in a tier step: keep as harness unless no model given
                    t_harness, model = model, None
                else:
                    t_harness = MODEL_TO_HARNESS.get(model) if model else None
                explicit_role = _role_from_noun(sm.group("role1") or sm.group("role2"))
                role = explicit_role or ("supervisor" if i == 0 else ("worker" if i == len(steps) - 1 else "lead"))
                entry: dict = {"count": cnt, "role": role}
                if model:
                    entry["model"] = model
                if t_harness:
                    entry["harness"] = t_harness
                raw_tiers.append(entry)
            if valid and len(raw_tiers) > len(best_chain):
                best_chain = raw_tiers
                best_span = t[first.start():end].strip()
                pos = end
                continue
        pos = first.start() + 1
    return best_chain, best_span


def _count(t: str) -> re.Match | None:
    """RX_AGENT_COUNT, but a bare 'a'/'an' counts only right next to its noun ('a specialist bot profile' is not 1 agent)."""
    pos = 0
    while (m := RX_AGENT_COUNT.search(t, pos)) is not None:
        num_tok = m.group(1).strip().lower()
        mod_tok = (m.group(2) or "").strip()
        if num_tok not in ("a", "an") or not mod_tok:
            return m
        pos = m.start() + 1
    return None


def _variant_count(t: str) -> tuple[re.Match, int] | None:
    """Variant/option/version counts only trigger best_of_n when count >= 2 ('show me a version' is never best_of_n x1)."""
    pos = 0
    while (m := RX_VARIANT_COUNT.search(t, pos)) is not None:
        cnt = _parse_num(m.group(1))
        if cnt is not None and cnt >= 2:
            return m, cnt
        pos = m.start() + 1
    return None


def _cue(s: str) -> bool:
    return bool(_parse_tiers(s)[0] or _count(s) or _variant_count(s) or RX_BEST.search(s) or RX_COUNT2.search(s)
                or RX_MANY.search(s))


@dataclass
class _Scope:
    directive: str   # sentences that are not hypothetical: where counts and pattern names count
    generic: str     # where generic pattern words count: all of it if short, else only sentences with a count cue
    sentences: list[str]
    short: bool


def _scope(t: str) -> _Scope:
    sents = [s.strip() for s in RX_SENT_SPLIT.split(t) if s.strip()]
    directive = [u for s in sents if not RX_HYPOTHETICAL.search(s) and (u := _unmused(s))]
    short = len(t.split()) <= SHORT_WORDS
    generic = directive if short else [s for s in directive if _cue(s)]
    return _Scope(" . ".join(directive), " . ".join(generic), directive, short)


def _generic(alias: str, pid: str) -> bool:
    return (pid == "dream_loop" and "dream" not in alias) or alias in GENERIC


def parse(text: str, agents: int | None = None, pattern: str | None = None, outcome: str | None = None,
          tiers: list[dict] | None = None) -> Request:
    r = Request(text=text.strip())
    t_all = RX_NAMED_SURFACE.sub(_neutral, r.text)
    sc = _scope(t_all)
    t = sc.directive

    # 1. Multi-tier hierarchy ("5 opus agents manage 10 sonnet agents each, and each sonnet agent manages 5 haiku agents")
    if tiers is not None:
        r.tiers = [dict(x) for x in tiers]
        if len(r.tiers) >= 2:
            r.pattern = "tier_tree"
            r.pattern_said = "explicit tiers"
    else:
        parsed_tiers, tier_span = _parse_tiers(t)
        if parsed_tiers:
            r.tiers = parsed_tiers
            leaves = 1
            for tier in parsed_tiers:
                leaves *= int(tier["count"])
            r.agents = leaves
            r.pattern, r.pattern_said = "tier_tree", tier_span
            if tier_span:
                r.said.append(tier_span)

    # 2. Explicit "best of N"
    m = RX_BEST.search(t)
    if m and not r.tiers:
        cnt = _parse_num(m.group(1))
        if cnt is not None:
            r.agents = cnt
            r.pattern, r.pattern_said = "best_of_n", m.group(0)
            r.said.append(m.group(0))

    # 3. Explicit agent counts ("50 haiku agents", "100 free agents", "250 agents") win over incidental variant nouns
    count_mod = ""
    m = _count(t)
    if m and r.agents is None:
        cnt = _parse_num(m.group(1))
        if cnt is not None:
            r.agents = cnt
            count_mod = (m.group(2) or "").strip()
            r.said.append(m.group(0))
            if count_mod:
                r.model = _extract_model(count_mod, allow_tier_words=True)

    # 4. Group counts ("swarm of 5", "team of five", "3-way", "x4")
    m = RX_COUNT2.search(t)
    if m and r.agents is None:
        k = next(g for g in m.groups() if g)
        cnt = _parse_num(k)
        if cnt is not None:
            r.agents = cnt
            r.said.append(m.group(0))

    # 5. Variant/option/version counts ONLY when >= 2 and no explicit agent count already matched
    vc = _variant_count(t)
    if vc and r.agents is None:
        vm, cnt = vc
        r.agents = cnt
        r.said.append(vm.group(0))
        if not r.pattern:
            r.pattern, r.pattern_said = "best_of_n", vm.group(3)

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

    # Advisor, multi-model, budget, public OSS & profile extraction
    # Parse advisor FIRST and strip "fable advisor" before model extraction so "opus with fable advisor"
    # NEVER mistakes "fable" as a Fable-main request.
    if RX_FABLE_ADVISOR.search(t):
        r.advisor = "fable"
        r.said.append("fable advisor")
    t_no_advisor = RX_FABLE_ADVISOR.sub(" ", t)

    bm = RX_BUDGET.search(t)
    if bm:
        r.budget = bm.group(0).strip()
        r.said.append(r.budget)
    r.public_oss = bool(RX_PUBLIC_OSS.search(t))
    pm = RX_PROFILE_BOT.search(t)
    if pm:
        raw_p = pm.group(0).lower()
        r.profile = "director" if "director" in raw_p else ("poteto" if "poteto" in raw_p else (pm.group(1) or "").lower() or None)

    # Model extraction (if not already pulled from the count phrase or multi-tier tree)
    found_models = _extract_models(t_no_advisor, allow_tier_words=r.public_oss)
    if r.model and r.model not in found_models:
        found_models.insert(0, r.model)
    r.models = found_models
    if r.tiers:
        tier_models = {tier["model"] for tier in r.tiers if tier.get("model")}
        if len(tier_models) == 1:
            r.model = next(iter(tier_models))
    elif r.model is None and found_models:
        r.model = found_models[0]

    # Harness extraction: explicit scale runtime ("on boat.dev", "using fx") > count-phrase model family > general scan
    rm = RX_EXPLICIT_RUNTIME.search(t)
    if rm:
        rt = rm.group(1).lower()
        r.harness = "boat" if rt.startswith("boat") else rt
    elif r.model and r.model in MODEL_TO_HARNESS:
        r.harness = MODEL_TO_HARNESS[r.model]
    elif r.tiers:
        tier_harnesses = {tier["harness"] for tier in r.tiers if tier.get("harness")}
        if len(tier_harnesses) == 1:
            r.harness = next(iter(tier_harnesses))
    if r.harness is None:
        for h, words in HARNESS.items():
            if any(_word_hit(t_no_advisor, w) for w in words):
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
    if agents is not None:
        r.agents = int(agents)
    if pattern:
        r.pattern = _resolve(pattern) or r.pattern
    if outcome:
        r.outcome = outcome
    # Never silently clamp r.agents to 12 or MAX_AGENTS here: preserve exact requested count so contract/builders
    # can recommend placement (>12) or fail closed (>256) honestly.
    if r.agents is not None:
        r.agents = int(r.agents)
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
           "orchestrator", "panel", "debate"}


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
    if n in ("hierarchical_supervisor", "tier_tree", "multi_tier", "multitier"):
        return "tier_tree"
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
