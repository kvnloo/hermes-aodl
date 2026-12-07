"""Regression & validator tests for harness-aware un-clamping (t_522ecff6) and multi-tier trees (t_84f9dcee).

Verifies:
  1. Harness-aware ceilings (DEFAULT_LOCAL_MAX_AGENTS=12, HARNESS_MAX_AGENTS, MAX_AGENTS=256).
  2. "50 haiku agents" (and 100/250/free/multi-modifier counts) parse cleanly without clamping to 12 or
     collapsing to best_of_n x1, and recommend fx/boat placement when n > 12.
  3. Genuine bounded multi-tier hierarchical trees (depth 2..4) via both explicit `tiers=[...]` specs and
     natural-language parsing ("5 opus agents manage 10 sonnet agents each, and each sonnet agent manages
     5 haiku agents", "3 opus -> 5 sonnet -> 4 haiku").
  4. Compact hotl-0.2 IR validated directly against kvnloo/aodl's fail-closed validator_02 and Hermes compiler.
  5. Fail-closed safety refusals for n > 256 (e.g. n=5000) and depth > 4 (e.g. depth=6) without OOMing.

Run: AODL_ROOT=/Users/kvn/workspace/repos/aodl pytest -v tests/test_unclamp_and_trees.py
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("AODL_FLOW_HOME", tempfile.mkdtemp(prefix="aodl-unclamp-test-"))

from aodl_flow import contract, dispatch, ir, patterns  # noqa: E402
from aodl_flow.parse import has_orchestration_signal, parse  # noqa: E402

AODL_ROOT = contract.find_aodl_root()
if not AODL_ROOT:
    raise SystemExit("AODL checkout not found: set AODL_ROOT or clone kvnloo/aodl")

if AODL_ROOT not in sys.path:
    sys.path.insert(0, AODL_ROOT)
from aodl_contract.validator import validate_02  # noqa: E402


class HarnessCeilingsTests(unittest.TestCase):
    def test_constants_and_caps(self):
        self.assertEqual(patterns.DEFAULT_LOCAL_MAX_AGENTS, 12)
        self.assertEqual(patterns.MAX_AGENTS, 256)
        self.assertEqual(patterns.MAX_TREE_DEPTH, 4)
        self.assertEqual(
            patterns.HARNESS_MAX_AGENTS,
            {"hermes": 12, "codex": 12, "pi": 32, "rlm": 64, "fx": 256, "boat": 256},
        )
        self.assertEqual(patterns.harness_cap("hermes"), 12)
        self.assertEqual(patterns.harness_cap("codex"), 12)
        self.assertEqual(patterns.harness_cap("pi"), 32)
        self.assertEqual(patterns.harness_cap("rlm"), 64)
        self.assertEqual(patterns.harness_cap("fx"), 256)
        self.assertEqual(patterns.harness_cap("boat"), 256)
        self.assertEqual(patterns.harness_cap(None), 12)


class HighCountParsingTests(unittest.TestCase):
    def test_50_haiku_agents_unclamped_with_model_and_placement(self):
        r = parse("50 haiku agents")
        self.assertEqual(r.agents, 50)
        self.assertEqual(r.model, "haiku")
        self.assertEqual(r.harness, "claude")
        self.assertIsNone(r.pattern)

        c = contract.build("50 haiku agents", aodl_root=AODL_ROOT)
        self.assertEqual(c["pattern"], "fanout")
        self.assertEqual(c["agents"], 50)
        self.assertEqual(c["model"], "haiku")
        self.assertEqual(c["harness"], "claude")
        self.assertTrue(c["valid"], c["issues"])
        self.assertEqual(validate_02(c["aodl"]), [])
        self.assertEqual(c["topology"]["id"], "cluster")

        pl = c["placement"]
        self.assertTrue(pl["exceedsLocalCap"])
        self.assertEqual(pl["localMaxAgents"], 12)
        self.assertEqual(pl["requestedAgents"], 50)
        self.assertEqual(pl["recommended"], ["fx", "boat"])
        self.assertEqual(pl["wavesIfLocal"], 5)
        self.assertIn("fx", pl["note"])
        self.assertIn("boat", pl["note"])
        self.assertIn(pl["note"], c["notes"])
        self.assertEqual(c["aodl"]["constraints"]["budgets"]["model"], "haiku")
        self.assertEqual(c["aodl"]["constraints"]["budgets"]["placement"]["recommended"], ["fx", "boat"])
        self.assertEqual(dispatch.auto_target(c), "kanban")

    def test_dec1_c1201_013824_a_version_does_not_override_50_haiku_agents(self):
        """Exact regression for t_522ecff6: 'a version ... using 50 haiku agents' used to compile to best_of_n x1."""
        utterance = (
            "ya go ahead. if u see we alr have a skills router & other aspects of our home repo displayed in the "
            "atlas engine. can you show me a version that shows all the home repo & hermes relevant info together? "
            "pls exhaustively gather requirements by using 50 haiku agents"
        )
        r = parse(utterance)
        self.assertEqual(r.agents, 50)
        self.assertEqual(r.model, "haiku")
        self.assertEqual(r.harness, "claude")
        self.assertIsNone(r.pattern)

        c = contract.build(utterance, aodl_root=AODL_ROOT)
        self.assertEqual(c["pattern"], "fanout")
        self.assertEqual(c["agents"], 50)
        self.assertEqual(c["model"], "haiku")
        self.assertTrue(c["valid"], c["issues"])
        self.assertEqual(validate_02(c["aodl"]), [])

    def test_100_free_agents_and_3_digit_counts(self):
        c100 = contract.build("100 free agents", aodl_root=AODL_ROOT)
        self.assertEqual(c100["pattern"], "fanout")
        self.assertEqual(c100["agents"], 100)
        self.assertEqual(c100["model"], "free")
        self.assertTrue(c100["valid"], c100["issues"])
        self.assertEqual(c100["placement"]["recommended"], ["fx", "boat"])
        self.assertEqual(validate_02(c100["aodl"]), [])

        # Multi-modifier 3-digit count (c1201-002903 regression)
        r_multi = parse("run deep research with 100 haiku & luna max agents to find strategies for boat.dev")
        self.assertEqual(r_multi.agents, 100)
        self.assertEqual(r_multi.model, "haiku")

        # 250 and 256 (exact ceiling) never drop to Solo x1
        c250 = contract.build("250 agents", aodl_root=AODL_ROOT)
        self.assertEqual(c250["pattern"], "fanout")
        self.assertEqual(c250["agents"], 250)
        self.assertTrue(c250["valid"], c250["issues"])
        self.assertEqual(validate_02(c250["aodl"]), [])

        c256 = contract.build("256 agents", aodl_root=AODL_ROOT)
        self.assertEqual(c256["agents"], 256)
        self.assertTrue(c256["valid"], c256["issues"])
        self.assertEqual(validate_02(c256["aodl"]), [])

    def test_harness_aware_placement_pi_rlm_fx_boat(self):
        c_pi_ok = contract.build("run 25 agents on pi", aodl_root=AODL_ROOT)
        self.assertEqual(c_pi_ok["harness"], "pi")
        self.assertEqual(c_pi_ok["agents"], 25)
        self.assertTrue(c_pi_ok["placement"]["exceedsLocalCap"])
        self.assertFalse(c_pi_ok["placement"]["exceedsHarnessCap"])
        self.assertEqual(c_pi_ok["placement"]["primary"], "pi")
        self.assertTrue(c_pi_ok["valid"], c_pi_ok["issues"])

        c_pi_over = contract.build("run 50 agents on pi", aodl_root=AODL_ROOT)
        self.assertTrue(c_pi_over["placement"]["exceedsHarnessCap"])
        self.assertEqual(c_pi_over["placement"]["recommended"], ["fx", "boat"])

        # boat is valid in HARNESS_MAX_AGENTS but not in kvnloo/aodl catalog.json -> must not fail validate_02!
        c_boat = contract.build("50 haiku agents on boat.dev", aodl_root=AODL_ROOT)
        self.assertEqual(c_boat["harness"], "boat")
        self.assertEqual(c_boat["model"], "haiku")
        self.assertFalse(c_boat["placement"]["exceedsHarnessCap"])
        self.assertEqual(c_boat["placement"]["primary"], "boat")
        self.assertTrue(c_boat["valid"], c_boat["issues"])
        self.assertEqual(validate_02(c_boat["aodl"]), [])

        c_fx = contract.build("50 haiku agents via fx", aodl_root=AODL_ROOT)
        self.assertEqual(c_fx["harness"], "fx")
        self.assertEqual(c_fx["placement"]["primary"], "fx")
        self.assertTrue(c_fx["valid"], c_fx["issues"])
        exec_nodes = [n for n in c_fx["aodl"]["intentGraph"]["nodes"] if n["kind"] == "executor"]
        self.assertEqual(len(exec_nodes), 50)
        self.assertTrue(all(n.get("harness") == "fx" for n in exec_nodes))


class MultiTierTreeTests(unittest.TestCase):
    def _assert_5_10_5_tree(self, c: dict):
        self.assertTrue(c["valid"], c["issues"])
        self.assertEqual(validate_02(c["aodl"]), [])
        self.assertEqual(c["topology"]["id"], "hierarchy")
        self.assertEqual(c["agents"], 250)

        tree = c["tree"]
        self.assertIsNotNone(tree)
        self.assertEqual(tree["depth"], 3)
        self.assertEqual(tree["total_leaves"], 250)
        self.assertEqual(tree["total_agents"], 305)
        self.assertEqual(tree["max_children"], 10)
        self.assertEqual(
            [(t["depth"], t["model"], t["role"], t["count"], t["total_instances"]) for t in tree["tiers"]],
            [
                (1, "opus", "supervisor", 5, 5),
                (2, "sonnet", "lead", 10, 50),
                (3, "haiku", "worker", 5, 250),
            ],
        )

        # Bounded recursion policy + explicit reducer fan-in
        pol = c["aodl"]["policies"]
        self.assertEqual(pol["dynamic"], {"allowed": True, "maxChildren": 10, "maxDepth": 3})
        self.assertEqual(pol["fanIn"], "reducer")
        self.assertEqual(pol["reducer"], "reduce")
        self.assertIn("recursion", pol["kinds"])

        # Explicit delegationDepth progression (1 -> 2 -> 3)
        deleg = [e for e in c["aodl"]["intentGraph"]["edges"] if e["relation"] == "delegation"]
        self.assertEqual([e["authority"]["delegationDepth"] for e in deleg], [1, 2, 3])
        self.assertTrue(all(e["authority"]["grant"] == ["execute"] for e in deleg))

        # Compact hotl-0.2 graph (no 305-node JSON explosion)
        nodes = c["aodl"]["intentGraph"]["nodes"]
        self.assertEqual(len(nodes), 6)
        self.assertLess(len(json.dumps(c["aodl"])), 10_000)

        # Per-tier tags on executor nodes
        tier_nodes = [n for n in nodes if n["kind"] == "executor"]
        self.assertEqual(
            [(n["tags"]["tier"], n["tags"]["model"], n["tags"]["totalInstances"]) for n in tier_nodes],
            [(1, "opus", 5), (2, "sonnet", 50), (3, "haiku", 250)],
        )

        # Placement recommends fx/boat for 250 leaves
        self.assertTrue(c["placement"]["exceedsLocalCap"])
        self.assertEqual(c["placement"]["recommended"], ["fx", "boat"])
        self.assertEqual(dispatch.auto_target(c), "kanban")

    def test_natural_language_5_opus_10_sonnet_5_haiku(self):
        phrase = "5 opus agents manage 10 sonnet agents each, and each sonnet agent manages 5 haiku agents"
        self.assertTrue(has_orchestration_signal(phrase))
        c = contract.build(phrase, aodl_root=AODL_ROOT)
        self.assertEqual(c["pattern"], "tier_tree")
        self._assert_5_10_5_tree(c)

    def test_arrow_syntax_5_10_5_and_3_5_4(self):
        c250 = contract.build("5 opus -> 10 sonnet -> 5 haiku", aodl_root=AODL_ROOT)
        self.assertEqual(c250["pattern"], "tier_tree")
        self._assert_5_10_5_tree(c250)

        c60 = contract.build("3 opus -> 5 sonnet -> 4 haiku", aodl_root=AODL_ROOT)
        self.assertEqual(c60["pattern"], "tier_tree")
        self.assertEqual(c60["agents"], 60)
        self.assertEqual(c60["tree"]["depth"], 3)
        self.assertEqual(c60["tree"]["total_agents"], 3 + 15 + 60)
        self.assertTrue(c60["valid"], c60["issues"])
        self.assertEqual(validate_02(c60["aodl"]), [])

    def test_spoken_word_numbers_tree(self):
        phrase = "five opus agents manage ten sonnet agents each, and each sonnet agent manages five haiku agents"
        c = contract.build(phrase, aodl_root=AODL_ROOT)
        self.assertEqual(c["pattern"], "tier_tree")
        self._assert_5_10_5_tree(c)

    def test_explicit_tiers_spec_on_tier_tree_and_supervisor(self):
        tiers = [
            {"count": 5, "model": "opus", "role": "supervisor"},
            {"count": 10, "model": "sonnet", "role": "lead"},
            {"count": 5, "model": "haiku", "role": "worker"},
        ]
        c_tree = contract.build("audit all repos hierarchically", pattern="tier_tree", tiers=tiers, aodl_root=AODL_ROOT)
        self.assertEqual(c_tree["pattern"], "tier_tree")
        self._assert_5_10_5_tree(c_tree)

        c_alias = contract.build("audit all repos", pattern="hierarchical_supervisor", tiers=tiers, aodl_root=AODL_ROOT)
        self.assertEqual(c_alias["pattern"], "tier_tree")
        self._assert_5_10_5_tree(c_alias)

        # Upgraded b_supervisor delegates to b_tier_tree when multi-tier spec is given
        c_sup = contract.build("audit all repos", pattern="supervisor", tiers=tiers, aodl_root=AODL_ROOT)
        self.assertEqual(c_sup["pattern"], "supervisor")
        self._assert_5_10_5_tree(c_sup)

    def test_depth_4_boundary_and_explicit_override(self):
        c4 = contract.build("2 opus -> 2 sonnet -> 2 haiku -> 2 free", aodl_root=AODL_ROOT)
        self.assertEqual(c4["tree"]["depth"], 4)
        self.assertEqual(c4["tree"]["total_leaves"], 16)
        self.assertTrue(c4["valid"], c4["issues"])
        self.assertEqual(validate_02(c4["aodl"]), [])

        # Explicit max_agents override allows >256 leaves when intentionally requested
        c_override = contract.build("10 opus -> 10 sonnet -> 5 haiku", max_agents=500, aodl_root=AODL_ROOT)
        self.assertEqual(c_override["agents"], 500)
        self.assertEqual(c_override["tree"]["total_leaves"], 500)
        self.assertTrue(c_override["valid"], c_override["issues"])
        self.assertEqual(validate_02(c_override["aodl"]), [])


class SafetyRefusalTests(unittest.TestCase):
    def test_n_5000_fails_closed_without_allocating(self):
        self.assertEqual(parse("5000 agents").agents, 5000)
        with self.assertRaises(patterns.BoundsError) as ctx:
            contract.build("run 5000 haiku agents", aodl_root=AODL_ROOT)
        self.assertIn("256", str(ctx.exception))

        with self.assertRaises(patterns.BoundsError):
            contract.build("257 agents", aodl_root=AODL_ROOT)

        with self.assertRaises(patterns.BoundsError):
            contract.build("do work", agents=5000, aodl_root=AODL_ROOT)

        with self.assertRaises(patterns.BoundsError):
            contract.build("do work", agents=0, aodl_root=AODL_ROOT)

        # Direct builder fails closed before creating any nodes
        g = ir.Graph("refuse-test", "test", "0" * 64)
        with self.assertRaises(patterns.BoundsError):
            patterns.b_fanout(g, 5000, None, False)
        self.assertEqual(g.nodes, [])

    def test_depth_6_and_leaf_explosion_fail_closed(self):
        deep_phrase = "1 opus -> 2 sonnet -> 2 haiku -> 2 free -> 2 free -> 2 free"
        self.assertEqual(len(parse(deep_phrase).tiers), 6)
        with self.assertRaises(patterns.BoundsError) as ctx:
            contract.build(deep_phrase, aodl_root=AODL_ROOT)
        self.assertIn("depth", str(ctx.exception).lower())

        with self.assertRaises(patterns.BoundsError):
            contract.build("too many leaves", tiers=[{"count": 10}, {"count": 10}, {"count": 100}], aodl_root=AODL_ROOT)

        g = ir.Graph("refuse-depth", "test", "0" * 64)
        with self.assertRaises(patterns.BoundsError):
            patterns.b_tier_tree(g, 1, None, False, tiers=[{"count": 2}] * 6)
        self.assertEqual(g.nodes, [])

    def test_plugin_tools_handle_50_haiku_trees_and_refusals_cleanly(self):
        spec = importlib.util.spec_from_file_location("hermes_aodl_unclamp_plugin", ROOT / "__init__.py")
        mod = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(mod)

        class FakeCtx:
            def __init__(self):
                self.tools, self.hooks, self.commands = {}, {}, {}

            def get_config(self, key, default=None):
                return {"tv_base": "http://127.0.0.1:9", "aodl_root": AODL_ROOT}.get(key, default)

            def register_tool(self, name, toolset, schema, handler, check_fn=None, **kw):
                self.tools[name] = (schema, handler)

            def register_hook(self, name, cb, **kw):
                self.hooks[name] = cb

            def register_command(self, name, handler, **kw):
                self.commands[name] = handler

        ctx = FakeCtx()
        mod.register(ctx)
        self.assertEqual(ctx.tools["aodl_run"][0]["parameters"]["properties"]["agents"]["maximum"], 256)
        self.assertIn("tier_tree", ctx.tools["aodl_plan"][0]["parameters"]["properties"]["pattern"]["enum"])

        plan_50 = json.loads(ctx.tools["aodl_plan"][1]({"text": "50 haiku agents"}))
        self.assertEqual(plan_50["pattern"], "fanout")
        self.assertEqual(plan_50["agents"], 50)
        self.assertEqual(plan_50["model"], "haiku")
        self.assertTrue(plan_50["valid"])
        self.assertEqual(plan_50["placement"]["recommended"], ["fx", "boat"])

        plan_tree = json.loads(ctx.tools["aodl_plan"][1]({"text": "5 opus -> 10 sonnet -> 5 haiku"}))
        self.assertEqual(plan_tree["pattern"], "tier_tree")
        self.assertEqual(plan_tree["agents"], 250)
        self.assertEqual(plan_tree["tree"]["depth"], 3)
        self.assertTrue(plan_tree["valid"])

        refused_n = json.loads(ctx.tools["aodl_plan"][1]({"text": "run 5000 agents"}))
        self.assertIn("error", refused_n)
        self.assertIn("BoundsError", refused_n["error"])

        refused_d = json.loads(ctx.tools["aodl_plan"][1]({"text": "deep", "tiers": [{"count": 2}] * 6}))
        self.assertIn("error", refused_d)
        self.assertIn("BoundsError", refused_d["error"])

        cmd_refused = ctx.commands["aodl"]("plan 5000 agents")
        self.assertIn("AODL refused", cmd_refused)


if __name__ == "__main__":
    unittest.main(verbosity=2)
