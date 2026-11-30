"""Replay of the 11-29 misread: a long reflective research ask became a UI critic loop.

aodl_run got Kevin's message (fixture: the exact bytes stored in contract c1129-203857-critic_loop) and returned
pattern=critic_loop ("you said 'iterate'"), agents=1, say "taste (ui) -> you pick among <= 3 rendered variants".
Where each came from:
  - "iterate":  "it might seem like I'm happy with the outcome, but I might have continued to iterate on it"
  - agents=1:   "similar to using a specialist bot profile"
  - taste ui:   "i also previously really liked omp's ux"
  - the hook:   "It might be better suited for running a hundred agents or 1000 agents even."
The ask was data analysis (bug analysis time vs fix speed, recurring failures, disk complaints as an experiment).

Run: python3 -I tests/test_replay_1129.py
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="aodl-replay1129-"))
os.environ.update({"AODL_FLOW_STATE": str(TMP / "state"), "AODL_FLOW_HOME": str(TMP / "store"),
                   "AODL_ROUTING_LIVE": str(TMP / "live.json"), "Z0LIVE_CONDUCTOR": str(TMP / "cond")})
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aodl_flow import contract as K  # noqa: E402
from aodl_flow.parse import has_orchestration_signal, parse  # noqa: E402

KEVIN = (ROOT / "tests" / "fixtures" / "kevin_1129_research.txt").read_text()
AODL_ROOT = K.find_aodl_root()


class ResearchAskIsNotATasteLoop(unittest.TestCase):
    def test_fixture_is_the_real_message(self):
        self.assertEqual(len(KEVIN), 4218)
        self.assertIn("I might have continued to iterate on it", KEVIN)

    def test_no_pattern_from_a_lone_narrative_word(self):
        r = parse(KEVIN)
        self.assertIsNone(r.pattern, f"picked {r.pattern} from {r.pattern_said!r}")

    def test_no_ui_taste_on_a_research_ask(self):
        self.assertIsNone(parse(KEVIN).taste)

    def test_no_agent_count_from_noun_phrases_or_hypotheticals(self):
        r = parse(KEVIN)
        self.assertIsNone(r.agents, r.said)
        self.assertFalse(r.many, r.said)

    def test_hook_does_not_fire(self):
        self.assertFalse(has_orchestration_signal(KEVIN))

    @unittest.skipUnless(AODL_ROOT, "AODL checkout not found")
    def test_contract_is_not_a_ui_loop(self):
        c = K.build(KEVIN, aodl_root=AODL_ROOT)
        self.assertNotIn(c["pattern"], ("critic_loop", "dream_loop"), c["why"])
        self.assertFalse(c["say"]["taste"], c["say"]["why"])


class CancelledContractStaysCancelled(unittest.TestCase):
    """c1129-203857 was misread, so it is cancelled. Its conductor lanes finished; a sync must not turn it back into
    'awaiting-operator' (its say.taste is true), or Kevin's next short 'A' would be routed as a pick on it."""

    @unittest.skipUnless(AODL_ROOT, "AODL checkout not found")
    def test_sync_keeps_cancelled(self):
        import json
        from aodl_flow import dispatch
        c = K.build("dream loop the TV home view, I wanna pick", aodl_root=AODL_ROOT)
        c.update(status="cancelled", dispatch={"target": "conductor", "ask": None})
        cond = Path(os.environ["Z0LIVE_CONDUCTOR"])
        cond.mkdir(parents=True, exist_ok=True)
        (cond / "events.jsonl").write_text(json.dumps({"ev": "ask.received", "ask": "x-1",
                                                       "text": f"[aodl:{c['id']}] ..."}) + "\n")
        (cond / "state.json").write_text(json.dumps({"asks": [{"id": "x-1", "lanes": [{"state": "done"}] * 4}]}))
        self.assertEqual(dispatch.sync(c)["status"], "cancelled")


class RealAsksStillWork(unittest.TestCase):
    """The fix must not turn real requests off: a directive count, a short loop ask, a short taste ask."""

    def test_directive_count_inside_a_long_reflection(self):
        t = KEVIN + "\n\nok run 3 agents on the disk complaint history and compare the quiet months."
        r = parse(t)
        self.assertEqual(r.agents, 3)
        self.assertTrue(has_orchestration_signal(t))

    def test_polite_question_is_still_a_request(self):
        t = "could you run 3 agents on the disk complaint history"
        self.assertEqual(parse(t).agents, 3)
        self.assertTrue(has_orchestration_signal(t))

    def test_hypothetical_count_alone_is_not_a_request(self):
        t = "pi uses less memory, so it might be better suited for running a hundred agents or 1000 agents even"
        self.assertFalse(has_orchestration_signal(t))
        self.assertFalse(parse(t).many)

    def test_short_loop_ask_keeps_its_pattern(self):
        self.assertEqual(parse("refine the readme until it's tight").pattern, "critic_loop")
        self.assertEqual(parse("iterate on the conductor prompt until the eval passes").pattern, "critic_loop")

    def test_iterate_in_a_directive_sentence_of_a_long_message(self):
        t = KEVIN + "\n\nuse 2 agents and iterate on the analysis until the correlation holds up."
        r = parse(t)
        self.assertEqual(r.pattern, "critic_loop", r.pattern_said)
        self.assertEqual(r.agents, 2)

    def test_real_directives_from_long_messages_keep_their_pattern(self):
        # Kevin's exact sentences from earlier contracts (all long messages); a first cut of this fix dropped them
        cases = [
            ("then, once we have a rubric, you can start a hill climb and continuously iterate on the issue and "
             "improve it until it hits a high quality bar", "critic_loop"),                    # c1128-230916
            ("use the abab metaresearch loop across hermes dependency graph", "critic_loop"),    # c1129-202711
            ("in parallel run the same system for decision models, SLMs, local decision models", "fanout"),  # 021034
            ("so I really just need you to orchestrate all of this and keep everything in line like your only goal "
             "is to be a product manager and coordinate all of these lanes", "supervisor"),      # c1129-114826
        ]
        for sentence, pid in cases:
            r = parse(KEVIN + "\n\n" + sentence)
            self.assertEqual(r.pattern, pid, (sentence, r.pattern_said))

    def test_short_taste_ask_is_still_taste(self):
        self.assertEqual(parse("make the dash widget look less cluttered").taste, "ui")
        self.assertEqual(parse("redo the home ux, I wanna pick").taste, "ui")

    def test_single_agent_still_counts(self):
        self.assertEqual(parse("use a single agent for this").agents, 1)
        self.assertEqual(parse("one agent, just fix it").agents, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
