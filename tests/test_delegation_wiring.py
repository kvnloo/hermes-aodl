"""End-to-end tests for AODL <-> Hermes advanced-delegation / ledger-router wiring.

Replays real verbatim orchestration asks mined from Kevin's 12-month history (2025-12..2026-12) and verifies:
  1. Multi-model council, cross-model review, hill-climb, Fable-advisor disambiguation, budget & free-tier cues.
  2. Fail-closed validation against kvnloo/aodl (policies.delegation + compiler/hermes.py wave projection).
  3. Wave-ordered delegate_task compilation + scoped hard-lock grant bridge to kvnloo/home ledger-router.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aodl_flow import contract as K  # noqa: E402
from aodl_flow import delegation, dispatch, parse  # noqa: E402

AODL_ROOT = os.environ.get("AODL_ROOT") or "/Users/kvn/workspace/wt/neon-aodl-delegation"
HOME_ROOT = os.environ.get("HOME_REPO") or "/Users/kvn/workspace/wt/neon-home-delegation-wiring"


class DelegationWiringTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.saved = dict(os.environ)
        os.environ["AODL_FLOW_HOME"] = str(self.tmp / "aodl-flow")
        os.environ["AODL_FLOW_STATE"] = str(self.tmp / "aodl-flow")
        os.environ["AODL_ROOT"] = AODL_ROOT
        K.STORE = self.tmp / "aodl-flow"

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        K.STORE = Path(os.environ.get("AODL_FLOW_HOME", str(Path.home() / ".local/state/aodl-flow")))

    def test_kevin_dec12_council_astra_opus_fable_advisor(self):
        phrase = (
            "can we automatically setup astra & opus + fable advisor to act as a council? "
            "to guide everything from meta level? ask Astra design optimal council aodl graph"
        )
        c = K.build(phrase, aodl_root=AODL_ROOT)
        self.assertTrue(c["valid"], c["issues"])
        self.assertEqual(c["pattern"], "council")
        self.assertEqual(c["advisor"], "fable")
        self.assertIn("astra", c["models"])
        self.assertIn("opus", c["models"])
        self.assertNotIn("fable", c["models"])  # fable advisor != fable main!
        self.assertEqual(c["topology"]["id"], "council")
        self.assertEqual(c["topology"]["tau"], "tau ok")
        routes = c["aodl"]["policies"]["delegation"]["routes"]
        seat_routes = {b["route"] for b in routes.values()}
        self.assertIn("ask-astra", seat_routes)
        self.assertIn("ask-opus", seat_routes)
        self.assertNotIn("ask-fable", seat_routes)
        self.assertNotIn("ask-neon", seat_routes)  # regression: never invent unasked ask-neon seat!
        # Verify opus seat carries advisor="fable"
        opus_bindings = [b for b in routes.values() if b["route"] == "ask-opus"]
        self.assertTrue(any(b.get("advisor") == "fable" for b in opus_bindings))
        # Verify wave compilation
        dplan = c["delegation_plan"]
        self.assertEqual(dplan["preset"], "council")
        self.assertGreaterEqual(len(dplan["waves"]), 3)
        self.assertTrue(dplan["waves"][0]["parallel"])

    def test_kevin_dec10_10_opus_with_fable_advisor_critique(self):
        phrase = "spin up 10 opus agents with Fable advisor to critique every part of our approach"
        c = K.build(phrase, aodl_root=AODL_ROOT)
        self.assertTrue(c["valid"], c["issues"])
        self.assertEqual(c["agents"], 10)
        self.assertEqual(c["model"], "opus")
        self.assertEqual(c["advisor"], "fable")
        routes = c["aodl"]["policies"]["delegation"]["routes"]
        # None of the 10 agents may silently bind ask-fable main!
        self.assertNotIn("ask-fable", {b["route"] for b in routes.values()})
        self.assertIn("ask-opus", {b["route"] for b in routes.values()})

    def test_kevin_dec13_sanity_check_astra_cross_review(self):
        phrase = "as a sanity check have Astra look at every single page and component"
        c = K.build(phrase, aodl_root=AODL_ROOT)
        self.assertTrue(c["valid"], c["issues"])
        self.assertEqual(c["pattern"], "cross_review")
        self.assertEqual(c["topology"]["id"], "paired")
        routes = c["aodl"]["policies"]["delegation"]["routes"]
        self.assertEqual(routes["maker"]["route"], "build")
        self.assertEqual(routes["review"]["route"], "ask-astra")
        self.assertTrue(routes["review"]["explicitAsk"])

    def test_kevin_dec13_poteto_hill_climb_with_astra(self):
        phrase = "ask Astra, use poteto mode, don't ask me, don't stop"
        c = K.build(phrase, aodl_root=AODL_ROOT)
        self.assertTrue(c["valid"], c["issues"])
        self.assertEqual(c["pattern"], "hill_climb")
        self.assertEqual(c["profile"], "poteto")
        self.assertTrue(c["request"]["hands_off"])
        self.assertEqual(c["delegation_plan"]["preset"], "hillclimb")

    def test_kevin_dec12_50_agents_fx_with_budget(self):
        phrase = (
            "can you ask Astra to rethink everything in ple from first principles? "
            "use 50 agents in parallel on fx, give them 3% weekly usage budget"
        )
        c = K.build(phrase, aodl_root=AODL_ROOT)
        self.assertTrue(c["valid"], c["issues"])
        self.assertEqual(c["agents"], 50)
        self.assertEqual(c["harness"], "fx")
        self.assertEqual(c["budget"], "3% weekly usage budget")
        self.assertEqual(c["aodl"]["constraints"]["budgets"]["ownerBudget"], "3% weekly usage budget")

    def test_public_oss_groq_free_swarm(self):
        phrase = "use 5 agents in parallel on public OSS repos with groq free tier"
        c = K.build(phrase, aodl_root=AODL_ROOT)
        self.assertTrue(c["valid"], c["issues"])
        self.assertEqual(c["pattern"], "fanout")
        self.assertEqual(c["delegation_plan"]["preset"], "swarm-free")
        routes = c["aodl"]["policies"]["delegation"]["routes"]
        self.assertEqual(routes["w1"]["route"], "ask-free")
        self.assertTrue(routes["w1"]["public"])
        self.assertEqual(routes["check"]["route"], "review")

    def test_end_to_end_delegate_dispatch_unlocks_ledger_router_hard_lock(self):
        lr_path = Path(HOME_ROOT) / "plugins" / "ledger-router" / "__init__.py"
        if not lr_path.is_file():
            self.skipTest("ledger-router checkout not present")
        os.environ["HOME_REPO"] = HOME_ROOT
        os.environ["LEDGER_ROUTER_BLOCKS_LOG"] = str(self.tmp / "blocks.jsonl")
        spec = importlib.util.spec_from_file_location("ledger_router_e2e", lr_path)
        LR = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(LR)
        LR._session_msgs.clear()

        c = K.build("run a cross-model council with Astra and Opus + Fable advisor", aodl_root=AODL_ROOT)
        res = dispatch.to_delegate(c, session_id="sess-e2e-42")
        self.assertEqual(res["target"], "delegate")
        self.assertIsNotNone(res["grant"])
        self.assertIn("ask-astra", res["grant"]["routes"])
        self.assertIn("ask-opus", res["grant"]["routes"])

        # ledger-router pre_tool_hook ALLOWS the granted ask-astra & ask-opus (both route & model_map option!)
        allow_astra = LR.pre_tool_hook(
            tool_name="delegate_task",
            args={"tasks": [{"goal": "seat 1", "option": "ask-astra", "aodl_contract": c["id"]}]},
            session_id="sess-e2e-42",
        )
        self.assertIsNone(allow_astra)

        # AND STILL BLOCKS unrequested ask-fable main!
        block_fable = LR.pre_tool_hook(
            tool_name="delegate_task",
            args={"tasks": [{"goal": "sneaky fable", "option": "ask-fable", "aodl_contract": c["id"]}]},
            session_id="sess-e2e-42",
        )
        self.assertIsNotNone(block_fable)
        self.assertEqual(block_fable["action"], "block")


if __name__ == "__main__":
    unittest.main()
