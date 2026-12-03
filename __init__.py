"""hermes-aodl: say what you want and how many agents / which pattern; get an AODL contract, running lanes, the
result on the TV and phone, and a pick/annotate loop that remembers your taste.

Tools
  aodl_run       phrase (+ optional agents / pattern / outcome) -> validated contract -> conductor lanes or kanban
                 cards -> TV view. One call from the user's words to running work.
  aodl_plan      same, but stops at the contract (preview, no dispatch)
  aodl_status    newest contracts with live lane state (syncs with the conductor)
  aodl_feedback  the user's pick / annotation ("B but warmer", "ship it") -> next round, taste memory
  aodl_candidates  attach rendered variants (images) to a round -> TV grid + phone review payloads
  aodl_patterns  the pattern catalog in plain words
Hooks
  pre_tool_call  number lock: a patch/write_file/terminal/kanban_create/kanban_comment/delegate_task that sets a
                 different number than the owner said for the same thing is blocked ("Kevin said 100%; this writes
                 99%"); hand-offs carry his exact words
  pre_llm_call   when the user's message talks about agents/patterns, or answers an open pick, add a 3-line hint so
                 the agent reaches for aodl_run / aodl_feedback instead of improvising (user-message context only;
                 never the system prompt, so prompt caching holds)
Command
  /aodl <phrase>   run it;  /aodl  (bare) = status
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from aodl_flow import contract as K  # noqa: E402
from aodl_flow import dispatch, feedback, numlock, patterns, surfaces, verbatim, workflows  # noqa: E402
from aodl_flow.parse import has_orchestration_signal  # noqa: E402

log = logging.getLogger(__name__)
TOOLSET = "aodl"
DEFAULTS = {"aodl_root": "", "assignee": "", "tv_base": surfaces.TV_BASE, "auto_show": True,
            "numlock_mode": numlock.DEFAULT_MODE, "workflows_path": ""}


def _this_profile() -> str:
    """The Hermes profile running this plugin ($HERMES_HOME=.../profiles/<name>), else 'default'."""
    home = Path(os.environ.get("HERMES_HOME", "")).expanduser()
    return home.name if home.parent.name == "profiles" else "default"
PATTERN_IDS = sorted(patterns.PATTERNS)

_PHRASE = {"type": "string", "description": "The user's words, verbatim (voice transcript or chat). Do not rewrite."}
_AGENTS = {"type": "integer", "minimum": 1, "maximum": patterns.MAX_AGENTS,
           "description": "Agent count only if the user said one; otherwise omit and the pattern default applies."}
_PATTERN = {"type": "string", "enum": PATTERN_IDS,
            "description": "Only if the user named one or the phrase clearly implies it; otherwise omit."}
_OUTCOME = {"type": "string", "description": "The outcome the user expects, in their words, if they stated one."}

RUN_SCHEMA = {"name": "aodl_run", "description": (
    "Turn the user's request into an AODL contract and start it. Use whenever they ask for several agents, name a "
    "pattern (swarm, best of N, dream loop, pipeline, supervisor, craid, mesh, auction) or asks to iterate on "
    "something visual. Validates with the AODL spec, dispatches to TV conductor lanes (short/visible work) or "
    "kanban (durable builds, anything needing the user's yes/no), and puts the contract on the TV. Returns a "
    "phone-sized summary: read it to him as-is."),
    "parameters": {"type": "object", "additionalProperties": False, "required": ["text"], "properties": {
        "text": _PHRASE, "agents": _AGENTS, "pattern": _PATTERN, "outcome": _OUTCOME,
        "harness": {"type": "string", "enum": ["hermes", "codex", "claude", "grok"],
                    "description": "Only if the user named a model family."},
        "target": {"type": "string", "enum": ["auto", "conductor", "kanban", "none"], "default": "auto"},
    }}}
PLAN_SCHEMA = {"name": "aodl_plan", "description": "Preview the AODL contract for a request without starting "
               "anything (use when the user says 'what would you do' / 'plan it').",
               "parameters": {"type": "object", "additionalProperties": False, "required": ["text"],
                              "properties": {"text": _PHRASE, "agents": _AGENTS, "pattern": _PATTERN,
                                             "outcome": _OUTCOME}}}
STATUS_SCHEMA = {"name": "aodl_status", "description": "Newest AODL contracts with live lane state and what each "
                 "is waiting on (often the user's pick). Read only.",
                 "parameters": {"type": "object", "additionalProperties": False, "properties": {
                     "id": {"type": "string", "description": "one contract id; omit for the newest few"},
                     "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 5}}}}
FEEDBACK_SCHEMA = {"name": "aodl_feedback", "description": (
    "Record the user's pick or annotation on a contract round: a letter ('B'), an ordinal ('the second one'), "
    "changes ('A but warmer, less text'), 'none of these', 'combine A and C', 'ship it', 'park it'. Starts the "
    "next round automatically for taste loops unless they accepted or parked it. Saves their words as taste memory."),
    "parameters": {"type": "object", "additionalProperties": False, "required": ["text"], "properties": {
        "text": {"type": "string", "description": "The user's words verbatim"},
        "id": {"type": "string", "description": "contract id; omit = the newest contract waiting on the user"},
        "rev": {"type": "integer", "description": "the revision they were looking at, when known (stale picks are refused)"},
        "surface": {"type": "string", "enum": ["voice", "chat", "phone", "tv"], "default": "voice"},
        "continue": {"type": "boolean", "default": True, "description": "start the next round now"}}}}
CANDS_SCHEMA = {"name": "aodl_candidates", "description": "Attach a round's rendered variants (image files) to a "
                "contract: copies them where the TV can draw them, lettered A/B/C, writes the phone review "
                "payloads, and shows the pick grid on the TV.",
                "parameters": {"type": "object", "additionalProperties": False, "required": ["id", "files"],
                               "properties": {"id": {"type": "string"},
                                              "files": {"type": "array", "items": {"type": "string"}, "maxItems": 8},
                                              "labels": {"type": "array", "items": {"type": "string"}}}}}
WORKFLOWS_SCHEMA = {"name": "aodl_workflows", "description": (
    "The workflow dictionary: every recurring job type across the fleet with its owner bot, the AODL pattern it runs "
    "as, its skills and repos. Pass the user's words as query to find the matching workflow (which bot owns it, "
    "which pattern); omit query for the full list."),
    "parameters": {"type": "object", "additionalProperties": False, "properties": {
        "query": {"type": "string", "description": "the user's words or a job type; omit for all"},
        "limit": {"type": "integer", "minimum": 1, "maximum": 60, "default": 10}}}}
PATTERNS_SCHEMA = {"name": "aodl_patterns", "description": "The orchestration patterns, in plain words, with when "
                   "each helps and when it wastes effort.", "parameters": {"type": "object", "properties": {}}}


def _j(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def _brief(c: dict) -> dict:
    return {"id": c["id"], "revision": c.get("revision", 0), "status": c.get("status"), "pattern": c["pattern"],
            "agents": c["agents"], "valid": c["valid"], "issues": c.get("issues", [])[:3],
            "say": K.summary(c), "lanes": [{"title": l["title"], "role": l["role"], "state": l.get("state")}
                                           for l in c["lanes"]],
            "dispatch": {k: v for k, v in (c.get("dispatch") or {}).items() if k != "text"},
            "workflow": c.get("workflow"),
            "next_round": c.get("next_round")}


def _not_worker() -> bool:
    # conductor lanes run `hermes chat` in this profile; a lane must not start more swarms
    return os.environ.get("Z0LIVE_LANE_WORKER") != "1"


def register(ctx) -> None:
    def cfg(key: str):
        return ctx.get_config(key, default=DEFAULTS[key])

    def go(c: dict, target: str) -> dict:
        out = {}
        if not c["valid"]:
            out["dispatched"] = False
            out["why"] = "AODL check failed; nothing started"
            return out
        t = dispatch.auto_target(c) if target == "auto" else target
        if t == "conductor":
            out["dispatch"] = dispatch.to_conductor(c)
        elif t == "kanban":
            out["dispatch"] = dispatch.to_kanban(c, assignee=cfg("assignee") or _this_profile())
        if cfg("auto_show") and t != "none":
            out["tv"] = surfaces.show_tv(c, base=cfg("tv_base"))
        return out

    def run(args: dict, **_kw) -> str:
        try:
            c = K.build(args["text"], agents=args.get("agents"), pattern=args.get("pattern"),
                        outcome=args.get("outcome"), harness=args.get("harness"), aodl_root=cfg("aodl_root"),
                        source="tool", workflows_path=cfg("workflows_path"))
            extra = go(c, args.get("target") or "auto")
            return _j({**_brief(K.load(c["id"])), **extra})
        except Exception as e:  # noqa: BLE001
            log.exception("aodl_run")
            return _j({"error": f"{type(e).__name__}: {e}"})

    def plan(args: dict, **_kw) -> str:
        try:
            c = K.build(args["text"], agents=args.get("agents"), pattern=args.get("pattern"),
                        outcome=args.get("outcome"), aodl_root=cfg("aodl_root"), source="plan",
                        workflows_path=cfg("workflows_path"))
            return _j({**_brief(c), "target_if_run": dispatch.auto_target(c)})
        except Exception as e:  # noqa: BLE001
            return _j({"error": f"{type(e).__name__}: {e}"})

    def status(args: dict, **_kw) -> str:
        try:
            cs = [K.load(args["id"])] if args.get("id") else K.latest(int(args.get("limit") or 5))
            return _j({"contracts": [_brief(dispatch.sync(c)) for c in cs]})
        except Exception as e:  # noqa: BLE001
            return _j({"error": f"{type(e).__name__}: {e}"})

    def _waiting() -> dict | None:
        for c in K.latest(10):
            c = dispatch.sync(c)
            if c.get("status") in ("awaiting-operator", "running", "dispatched") and (c["say"]["taste"] or c["say"]["gates"]):
                return c
        return None

    def fb(args: dict, **_kw) -> str:
        try:
            cid = args.get("id") or (_waiting() or {}).get("id")
            if not cid:
                return _j({"error": "no contract is waiting on a pick; say which one (aodl_status)"})
            r = feedback.apply(cid, args["text"], rev=args.get("rev"), surface=args.get("surface") or "voice")
            out = {k: v for k, v in r.items() if k != "contract"}
            c = r["contract"]
            if r.get("ok") and c["status"] == "iterating" and args.get("continue", True):
                out.update(go(c, "conductor" if c["say"]["taste"] else "auto"))
            out["contract"] = _brief(K.load(cid))
            return _j(out)
        except Exception as e:  # noqa: BLE001
            return _j({"error": f"{type(e).__name__}: {e}"})

    def cands(args: dict, **_kw) -> str:
        try:
            c = K.load(args["id"])
            got = surfaces.publish_candidates(c, args["files"], args.get("labels"))
            c = K.load(args["id"])
            c["status"] = "awaiting-operator"
            K.save(c)
            return _j({"candidates": got, "phone": surfaces.phone_payloads(c),
                       "tv": surfaces.show_tv(c, base=cfg("tv_base")) if cfg("auto_show") else None})
        except Exception as e:  # noqa: BLE001
            return _j({"error": f"{type(e).__name__}: {e}"})

    def pats(args: dict, **_kw) -> str:
        return _j({"patterns": [{"id": p.id, "name": p.name, "say": list(p.aliases[:4]), "what": p.plain,
                                 "helps": p.when, "wastes": p.avoid, "default_agents": p.default_n,
                                 "runs_in_hermes": p.runnable, "runs_as": p.fallback or p.id, "spec": p.source}
                                for p in patterns.PATTERNS.values()]})

    def wfs(args: dict, **_kw) -> str:
        try:
            rows = workflows.search(args.get("query") or "", cfg("workflows_path"), int(args.get("limit") or 10))
            best = workflows.match(args["query"], cfg("workflows_path")) if args.get("query") else None
            return _j({"match": workflows.brief(best), "workflows": rows,
                       "source": "kvnloo/home map/workflows.json (bundled copy when the home checkout is absent)"})
        except Exception as e:  # noqa: BLE001
            return _j({"error": f"{type(e).__name__}: {e}"})

    def hint(session_id: str = "", user_message: Any = None, **_kw):
        """3 lines of user-message context, only when relevant."""
        try:
            verbatim.remember(session_id, user_message)
        except Exception:  # noqa: BLE001 - remembering must never break a turn
            log.debug("aodl verbatim remember failed", exc_info=True)
        try:
            # Kevin's own words only: kanban task prompts, machine notices and other hooks' injected cards quote
            # "3 agents" / "aodl" without asking for agents (11-28: fired on a card body and on "even with aodl").
            text = verbatim.owner_text(user_message) if isinstance(user_message, str) else None
            if not text or not _not_worker():
                return None
            if has_orchestration_signal(text):
                return {"context": "[aodl] the user named agents/a pattern. Call aodl_run with their exact words "
                                   "(add agents/pattern/outcome only if they said them); read back its 'say' text. "
                                   "aodl_patterns lists shapes; aodl_plan previews without starting."}
            short = len(text) < 120
            if short and re.search(r"^\W*(?:[A-Ha-h]\b|(?:the )?(?:first|second|third|last)\b|ship it|none of|"
                                   r"combine|option)", text.strip(), re.I):
                w = _waiting()
                if w:
                    return {"context": f"[aodl] contract {w['id']} rev {w.get('revision', 0)} is waiting on the user's "
                                       f"pick ({w['pattern_name']}). If this message is that pick, call aodl_feedback "
                                       f"with their exact words and id={w['id']}."}
        except Exception:  # noqa: BLE001 - a hint must never break a turn
            log.debug("aodl hint failed", exc_info=True)
        return None

    def command(raw_args: str = "", invocation: Any = None) -> str:
        raw = (raw_args or "").strip()
        if not raw or raw in ("status", "ls"):
            cs = K.latest(5)
            return "\n\n".join(K.summary(dispatch.sync(c)) + f"\n  id {c['id']} · {c.get('status')}" for c in cs) \
                or "No AODL contracts yet. Try: /aodl best of 3 on the TV home view, I wanna pick"
        if raw.startswith("plan "):
            c = K.build(raw[5:], aodl_root=cfg("aodl_root"), source="command", workflows_path=cfg("workflows_path"))
            return K.summary(c) + f"\n  id {c['id']} (not started; /aodl {raw[5:]} to run)"
        c = K.build(raw, aodl_root=cfg("aodl_root"), source="command", workflows_path=cfg("workflows_path"))
        extra = go(c, "auto")
        tv = extra.get("tv") or {}
        return (K.summary(c) + f"\n  id {c['id']} · sent to {(extra.get('dispatch') or {}).get('target', 'nowhere')}"
                + ("" if tv.get("shown") else f"\n  TV: {tv.get('why', 'not shown')}"))

    ctx.register_tool(name="aodl_run", toolset=TOOLSET, schema=RUN_SCHEMA, handler=run, check_fn=_not_worker,
                      description="The user's words -> AODL contract -> running agents -> TV", emoji="🧭")
    ctx.register_tool(name="aodl_plan", toolset=TOOLSET, schema=PLAN_SCHEMA, handler=plan,
                      description="Preview an AODL contract", emoji="🗺️")
    ctx.register_tool(name="aodl_status", toolset=TOOLSET, schema=STATUS_SCHEMA, handler=status,
                      description="AODL contracts and live lanes", emoji="📡")
    ctx.register_tool(name="aodl_feedback", toolset=TOOLSET, schema=FEEDBACK_SCHEMA, handler=fb,
                      check_fn=_not_worker, description="The user's pick/annotation -> next round", emoji="🎯")
    ctx.register_tool(name="aodl_candidates", toolset=TOOLSET, schema=CANDS_SCHEMA, handler=cands,
                      description="Show a round's variants on TV + phone", emoji="🖼️")
    ctx.register_tool(name="aodl_patterns", toolset=TOOLSET, schema=PATTERNS_SCHEMA, handler=pats,
                      description="Orchestration patterns in plain words", emoji="📚")
    ctx.register_tool(name="aodl_workflows", toolset=TOOLSET, schema=WORKFLOWS_SCHEMA, handler=wfs,
                      description="Workflow dictionary: owner bot + pattern per job type", emoji="🗂️")
    def numlock_mode() -> str:
        return numlock.mode_of(cfg("numlock_mode"))

    def carry(tool_name: str = "", args: Any = None, session_id: str = "", **_kw):
        """Number lock first (numlock.py: in block mode, refuses a write that changes the owner's number), then
        verbatim carry (verbatim.py: hand-offs carry the owner's exact words). One hook, one directive: block wins.
        In warn mode the lock acts in numlock_warn (transform_tool_result) instead."""
        a = args if isinstance(args, dict) else {}
        try:
            d = numlock.check(tool_name, a, session_id, mode=numlock_mode())
            if d:
                log.info("aodl number lock blocked %s: %s", tool_name, d["message"][:160])
                return d
        except Exception:  # noqa: BLE001 - a broken check must not break the tool call
            log.warning("aodl number lock failed", exc_info=True)
        try:
            return verbatim.directive(tool_name, a, session_id)
        except Exception:  # noqa: BLE001
            log.debug("aodl verbatim carry failed", exc_info=True)
            return None

    def numlock_warn(tool_name: str = "", args: Any = None, result: Any = None, session_id: str = "", **_kw):
        """warn mode: the write ran; append "Kevin said X; this writes Y" to its result (None = unchanged)."""
        if numlock_mode() != "warn" or not isinstance(result, str):
            return None
        try:
            w = numlock.warning(tool_name, args if isinstance(args, dict) else {}, session_id)
        except Exception:  # noqa: BLE001 - a broken check must not break the tool result
            log.warning("aodl number lock (warn) failed", exc_info=True)
            return None
        if not w:
            return None
        log.info("aodl number lock warned %s: %s", tool_name, w[:160])
        return result + "\n\n" + w

    ctx.register_hook("pre_llm_call", hint)
    ctx.register_hook("pre_tool_call", carry)
    ctx.register_hook("transform_tool_result", numlock_warn)
    ctx.register_command("aodl", handler=command,
                         description="Run a request as an AODL contract ('best of 3 on X', 'swarm of 5 on Y', "
                                     "'dream loop Z'); bare = status; 'plan …' = preview",
                         args_hint="[best of 3 on the home view | plan swarm of 5 on dead code | status]")
