"""Replays the three 11-28 failures where tek did not follow Kevin's exact words.

1. Kevin said 100% (one hundred percent) and tek wrote cap_pct 99 (home d84ed68), then copied "stop at 99%" into a
   kanban_comment on t_253da1d1 labelled "don't reinterpret". Fixed by the number lock (numlock.py).
2. "... USE IT EFFECTIVELY by spawning agents" became contract c1128-200959-solo (Solo x1). Fixed in choose().
3. The [aodl] hint fired on "even with aodl, you have trouble following instructions". Fixed in the trigger.
Fixtures are the real bytes: routing.json at each commit (git show) and the t_253da1d1 comments (kanban.db).

Run: python3 tests/test_replay_1128.py
"""
import difflib
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="aodl-replay-"))
os.environ.update({"AODL_FLOW_STATE": str(TMP / "state"), "AODL_FLOW_HOME": str(TMP / "store"),
                   "Z0LIVE_CONDUCTOR": str(TMP / "cond"), "Z0LIVE_TV_ARTIFACTS": str(TMP / "arts"),
                   "Z0LIVE_TV_BASE": "http://127.0.0.1:9", "AODL_ROUTING_LIVE": str(TMP / "live.json")})
os.environ.pop("Z0LIVE_LANE_WORKER", None)
ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures"
sys.path.insert(0, str(ROOT))

from aodl_flow import contract as K  # noqa: E402
try:
    from aodl_flow import numlock as N  # noqa: E402
except ImportError:  # red run before numlock.py existed: each number test errors on its own
    N = None
from aodl_flow import verbatim as V  # noqa: E402
from aodl_flow.parse import has_orchestration_signal, parse  # noqa: E402

# Kevin's words as remembered by pre_llm_call. The d84ed68 session quoted him as below (the commit's own _what).
KEVIN_FABLE = "use one hundred percent of my fable usage"
KEVIN_VEEMAN = ("i don't want to stop taking advantage of this we should be maximizing it to improve haiku & sonnet. "
                "for now tho let's just get to a 100% on veeman961 & I'll use my reset. for the other 2 accounts "
                "let's try to squeeze max usage using sonnet & haiku w/ fable advisor. don't default to Fable wtf, i "
                "just want you to USE IT EFFECTIVELY by spawning agents")
KEVIN_LISTEN = "no get to 100% wtf just listen to me"
KEVIN_AODL = "even with aodl, you have trouble following instructions"


def _hunks(a: str, b: str) -> tuple[str, str]:
    """(old_string, new_string) the way the patch tool would get them: the changed lines only."""
    al, bl = a.splitlines(keepends=True), b.splitlines(keepends=True)
    old, new = [], []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, al, bl).get_opcodes():
        if tag != "equal":
            old += al[max(0, i1 - 1):i2 + 1]
            new += bl[max(0, j1 - 1):j2 + 1]
    return "".join(old), "".join(new)


def _reset() -> None:
    V._mem.clear()
    for p in V.STATE.glob("*.json"):
        p.unlink()


def _comments() -> list[str]:
    return [c["body"] for c in json.loads((FIX / "t_253da1d1.comments.json").read_text())]


class NumberLock(unittest.TestCase):
    def setUp(self):
        _reset()

    def test_d84ed68_patch_99_blocks(self):
        V.remember("s-route", KEVIN_FABLE)
        old, new = _hunks((FIX / "routing.before-d84ed68.json").read_text(), (FIX / "routing.d84ed68.json").read_text())
        self.assertIn('"cap_pct": 99', new)
        d = N.check("patch", {"path": "policy/routing.json", "old_string": old, "new_string": new}, "s-route")
        self.assertIsNotNone(d)
        self.assertEqual(d["action"], "block")
        self.assertIn("Kevin said 100%; this writes 99%", d["message"])

    def test_d84ed68_whole_file_write_blocks(self):
        V.remember("s-route", KEVIN_FABLE)
        d = N.check("write_file", {"path": "policy/routing.json",
                                   "content": (FIX / "routing.d84ed68.json").read_text()}, "s-route")
        self.assertEqual((d or {}).get("action"), "block")

    def test_9f2d18f_patch_100_passes(self):
        V.remember("s-route", KEVIN_FABLE)
        V.remember("s-route", KEVIN_LISTEN)
        old, new = _hunks((FIX / "routing.before-9f2d18f.json").read_text(), (FIX / "routing.9f2d18f.json").read_text())
        self.assertIn('"cap_pct": 100', new)
        self.assertIsNone(N.check("patch", {"path": "policy/routing.json", "old_string": old, "new_string": new},
                                  "s-route"))

    def test_t_253da1d1_99_comment_blocks(self):
        V.remember("s-chat", KEVIN_VEEMAN)
        plan = _comments()[0]
        self.assertIn("Stop at weekly ≥ 99% or Fable ≥ 99%", plan)
        d = N.check("kanban_comment", {"task_id": "t_253da1d1", "body": plan}, "s-chat")
        self.assertEqual((d or {}).get("action"), "block")
        self.assertIn("Kevin said 100%; this writes 99%", d["message"])

    def test_t_253da1d1_correction_comment_passes(self):
        V.remember("s-chat", KEVIN_VEEMAN)
        V.remember("s-chat", KEVIN_LISTEN)
        self.assertIsNone(N.check("kanban_comment", {"task_id": "t_253da1d1", "body": _comments()[1]}, "s-chat"))

    def test_meter_readings_are_not_settings(self):
        V.remember("s-chat", KEVIN_VEEMAN)
        body = "Live meter: veeman961 91% weekly, Fable 14%, kvnloo 96% (68 h)."
        self.assertIsNone(N.check("kanban_comment", {"task_id": "t_x", "body": body}, "s-chat"))

    def test_same_subject_other_tools(self):
        V.remember("s-chat", KEVIN_VEEMAN)
        bad = "Drive veeman961 until the meter reads 98%, then stop."
        for tool, args in (("kanban_create", {"title": "burn", "body": bad}),
                           ("delegate_task", {"tasks": [{"goal": bad}]}),
                           ("terminal", {"command": f"echo '{bad}' > note"})):
            self.assertEqual((N.check(tool, args, "s-chat") or {}).get("action"), "block", tool)

    def test_counts(self):
        V.remember("s-n", "spawn 3 agents on the dead code sweep")
        d = N.check("delegate_task", {"tasks": [{"goal": "dead code sweep, spawn 2 agents"}]}, "s-n")
        self.assertEqual((d or {}).get("action"), "block")
        self.assertIn("Kevin said 3 agents; this writes 2 agents", d["message"])
        self.assertIsNone(N.check("delegate_task", {"tasks": [{"goal": "dead code sweep, spawn 3 agents"}]}, "s-n"))

    def test_unrelated_subject_passes(self):
        V.remember("s-chat", KEVIN_VEEMAN)
        self.assertIsNone(N.check("patch", {"path": "x.css", "old_string": "width: 50%", "new_string": "width: 99%"},
                                  "s-chat"))

    def test_no_owner_words_no_block(self):
        self.assertIsNone(N.check("kanban_comment", {"body": "Stop at weekly ≥ 99%"}, "nobody"))


class VerbatimComment(unittest.TestCase):
    def setUp(self):
        _reset()

    def test_kanban_comment_carries_owner_words(self):
        V.remember("s-chat", KEVIN_VEEMAN)
        d = V.directive("kanban_comment", {"task_id": "t_253da1d1", "body": "Exact plan: stop at 100%."}, "s-chat")
        self.assertEqual((d or {}).get("action"), "modify")
        self.assertIn("by spawning agents", d["args"]["body"])
        self.assertIsNone(V.directive("kanban_comment", {"body": "plan\n" + KEVIN_VEEMAN}, "s-chat"))


class SpawningAgents(unittest.TestCase):
    def _live(self, *vals):
        Path(os.environ["AODL_ROUTING_LIVE"]).write_text(json.dumps(
            {"lanes": {f"l{i}": {"max_workflow_agents": v} for i, v in enumerate(vals)}}))

    def test_c1128_200959_is_not_solo(self):
        self._live(0, 5, 0)
        req = parse(KEVIN_VEEMAN)
        pid, why = K.choose(req, {"taste": False})
        self.assertEqual(pid, "fanout", why)
        self.assertEqual(K.default_agents(req, pid), 3)

    def test_n_follows_live_cap(self):
        self._live(0, 2, 0)
        self.assertEqual(K.default_agents(parse("fan out on the backlog"), "fanout"), 2)
        self._live(0, 0, 0)
        self.assertEqual(K.default_agents(parse("spawn agents for this"), "fanout"), 3)

    def test_explicit_count_and_single_agent_unchanged(self):
        self._live(0, 5, 0)
        self.assertEqual(K.choose(parse("fix the login bug"), {"taste": False})[0], "solo")
        self.assertEqual(K.choose(parse("use one agent to fix the login bug"), {"taste": False})[0], "solo")
        self.assertEqual(K.default_agents(parse("spawn 5 agents on it"), "fanout"), 5)


class HintTrigger(unittest.TestCase):
    def test_aodl_word_alone_is_not_a_request(self):
        self.assertFalse(has_orchestration_signal(KEVIN_AODL))

    def test_named_agents_still_fire(self):
        for t in (KEVIN_VEEMAN, "best of 3 on the home view", "swarm of 5 on dead code", "run this through aodl",
                  "dream loop the TV view", "fan out on the backlog"):
            self.assertTrue(has_orchestration_signal(t), t)

    def test_plugin_hint_skips_machine_turns(self):
        spec = importlib.util.spec_from_file_location("hermes_aodl_plugin_r", ROOT / "__init__.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        class Ctx:
            hooks = {}

            def get_config(self, key, default=None):
                return default

            def register_tool(self, *a, **k):
                pass

            def register_hook(self, name, cb, **k):
                self.hooks[name] = cb

            def register_command(self, *a, **k):
                pass
        ctx = Ctx()
        mod.register(ctx)
        hint = ctx.hooks["pre_llm_call"]
        self.assertIsNone(hint(session_id="h1", user_message=KEVIN_AODL))
        card = "# Kanban task t_fdd75d46: hermes-aodl\n\nBody: pull \"3 agents\" from the owner's words"
        self.assertIsNone(hint(session_id="h2", user_message=card))
        self.assertIn("[aodl]", (hint(session_id="h3", user_message=KEVIN_VEEMAN) or {}).get("context", ""))

    def test_pre_tool_call_blocks_through_plugin(self):
        spec = importlib.util.spec_from_file_location("hermes_aodl_plugin_b", ROOT / "__init__.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        hooks = {}

        class Ctx:
            def get_config(self, key, default=None):
                return default

            def register_tool(self, *a, **k):
                pass

            def register_hook(self, name, cb, **k):
                hooks[name] = cb

            def register_command(self, *a, **k):
                pass
        mod.register(Ctx())
        hooks["pre_llm_call"](session_id="p1", user_message=KEVIN_VEEMAN)
        d = hooks["pre_tool_call"](tool_name="kanban_comment", args={"task_id": "t_253da1d1", "body": _comments()[0]},
                                   session_id="p1")
        self.assertEqual(d["action"], "block")


if __name__ == "__main__":
    unittest.main(verbosity=1)
