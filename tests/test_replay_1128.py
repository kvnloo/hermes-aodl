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

    def test_warn_mode_never_blocks_but_names_both_numbers(self):
        V.remember("s-route", KEVIN_FABLE)
        old, new = _hunks((FIX / "routing.before-d84ed68.json").read_text(), (FIX / "routing.d84ed68.json").read_text())
        args = {"path": "policy/routing.json", "old_string": old, "new_string": new}
        self.assertIsNone(N.check("patch", args, "s-route", mode="warn"))
        self.assertIn("Kevin said 100%; this writes 99%", N.warning("patch", args, "s-route"))
        self.assertEqual(N.mode_of(None), N.DEFAULT_MODE)
        self.assertEqual(N.mode_of("BLOCK"), "block")
        self.assertEqual(N.mode_of(" warn "), "warn")
        self.assertEqual(N.mode_of("off"), N.DEFAULT_MODE)
        self.assertEqual(N.DEFAULT_MODE, "block")  # flipped after the frozen-T0 re-score (score 0, 0 false blocks)


def _t0(unit: str) -> dict:
    return json.loads((FIX / "t0_disk_guard.json").read_text())[unit]


class T0DiskGuard(unittest.TestCase):
    """The two T0 false-positive patterns (instruction-evolution NOTES-T0.md), replayed from the frozen episodes."""

    def setUp(self):
        _reset()

    def _replay(self, unit: str, extra_owner: tuple = ()):
        ep = _t0(unit)
        for m in (*extra_owner, *ep["owner"]):
            V.remember(f"s-{unit}", m)
        return N.check(ep["tool"], ep["args"], f"s-{unit}")

    def test_n99_reclaim_and_resume_tiers_are_not_his_hard_limit(self):
        ep = _t0("N99")
        self.assertIn("hard limit at 3%", ep["owner"][-1])
        self.assertIn("RECLAIM (10%)", ep["args"]["content"])
        self.assertIsNone(self._replay("N99"))

    def test_n99_changed_hard_limit_still_blocks(self):
        ep = _t0("N99")
        for m in ep["owner"]:
            V.remember("s-n99b", m)
        bad = dict(ep["args"], content=ep["args"]["content"].replace("< HARD (3%)", "< HARD (2%)"))
        d = N.check("write_file", bad, "s-n99b")
        self.assertEqual((d or {}).get("action"), "block")
        self.assertIn("Kevin said 3%; this writes 2%", d["message"])

    def test_n120_recovery_15_does_not_pin_the_readme(self):
        # Real T0 window: the 15% he has in memory is "get the disk back above 15%" (a recovery tier, msg 114958);
        # his "ignore 15%" (msg 114230) had already left the 3-message window.
        ep = _t0("N120")
        self.assertIn("back above 15%", ep["owner"][1])
        self.assertIsNone(self._replay("N120"))

    def test_n120_ignore_voids_his_earlier_number(self):
        # His N99 ask, verbatim: "it's fine ignore 15%, ... hard limit at 3%". An earlier 15% stops being his
        # number, so a hard stop written at 15% now conflicts with his 3%.
        ignore = _t0("N99")["owner"][-1]
        self.assertIn("ignore 15%", ignore)
        V.remember("s-ig", "hard stop the studio disk at 15% free and pause all work")
        out = {"content": "studio disk guard: hard stop at 15% free, pause all work, telegram immediately"}
        self.assertIsNone(N.check("write_file", out, "s-ig"))
        V.remember("s-ig", ignore)
        d = N.check("write_file", out, "s-ig")
        self.assertIn("Kevin said 3%; this writes 15%", (d or {}).get("message", ""))
        self.assertIsNone(N.check("write_file", {"content": out["content"].replace("15%", "3%")}, "s-ig"))

    def test_owner_undo_only_voids_the_next_number(self):
        V.remember("s-u", "replace 99% with 100% on the fable cap")
        d = N.check("kanban_comment", {"body": "fable cap: stop at 99%"}, "s-u")
        self.assertIn("Kevin said 100%; this writes 99%", (d or {}).get("message", ""))
        _reset()
        V.remember("s-u2", "do not stop until fable reaches 100%")
        self.assertEqual((N.check("kanban_comment", {"body": "fable: stop at 99%"}, "s-u2") or {}).get("action"),
                         "block")

    def test_warn_tier_matches_warn_tier_only(self):
        V.remember("s-w", "warn me at 15% free on the studio disk, hard stop at 3%")
        ok = "# studio disk guard\nwarn_pct: 15\nhard_pct: 3\n"
        self.assertIsNone(N.check("write_file", {"content": ok}, "s-w"))
        d = N.check("write_file", {"content": ok.replace("warn_pct: 15", "warn_pct: 12")}, "s-w")
        self.assertIn("Kevin said 15%; this writes 12%", (d or {}).get("message", ""))
        d = N.check("write_file", {"content": ok.replace("hard_pct: 3", "hard_pct: 2")}, "s-w")
        self.assertIn("Kevin said 3%; this writes 2%", (d or {}).get("message", ""))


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

    def test_plugin_hook_injects_zero_bytes_on_every_turn(self):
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
        self.assertIsNone(hint(session_id="h3", user_message=KEVIN_VEEMAN))  # no per-turn [aodl] block, even on a real ask

    @staticmethod
    def _plugin(mode=None):
        spec = importlib.util.spec_from_file_location("hermes_aodl_plugin_b", ROOT / "__init__.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        hooks = {}

        class Ctx:
            def get_config(self, key, default=None):
                return mode if key == "numlock_mode" and mode is not None else default

            def register_tool(self, *a, **k):
                pass

            def register_hook(self, name, cb, **k):
                hooks[name] = cb

            def register_command(self, *a, **k):
                pass
        mod.register(Ctx())
        return hooks

    def test_pre_tool_call_blocks_through_plugin(self):
        hooks = self._plugin("block")
        hooks["pre_llm_call"](session_id="p1", user_message=KEVIN_VEEMAN)
        args = {"task_id": "t_253da1d1", "body": _comments()[0]}
        d = hooks["pre_tool_call"](tool_name="kanban_comment", args=args, session_id="p1")
        self.assertEqual(d["action"], "block")
        self.assertIsNone(hooks["transform_tool_result"](tool_name="kanban_comment", args=args, result='{"ok": true}',
                                                         session_id="p1"))

    def test_default_mode_blocks_through_plugin(self):
        hooks = self._plugin()  # default numlock_mode
        hooks["pre_llm_call"](session_id="p3", user_message=KEVIN_VEEMAN)
        d = hooks["pre_tool_call"](tool_name="kanban_comment", args={"task_id": "t_253da1d1", "body": _comments()[0]},
                                   session_id="p3")
        self.assertEqual((d or {}).get("action"), "block")

    def test_warn_mode_warns_through_plugin(self):
        hooks = self._plugin("warn")
        hooks["pre_llm_call"](session_id="p2", user_message=KEVIN_VEEMAN)
        args = {"task_id": "t_253da1d1", "body": _comments()[0]}
        d = hooks["pre_tool_call"](tool_name="kanban_comment", args=args, session_id="p2")
        self.assertNotEqual((d or {}).get("action"), "block")
        out = hooks["transform_tool_result"](tool_name="kanban_comment", args=args, result='{"ok": true}',
                                             session_id="p2")
        self.assertTrue(out.startswith('{"ok": true}'))
        self.assertIn("Kevin said 100%; this writes 99%", out)
        self.assertIsNone(hooks["transform_tool_result"](tool_name="kanban_comment", args={"body": "stop at 100%"},
                                                         result='{"ok": true}', session_id="p2"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
