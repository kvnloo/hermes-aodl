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
             "improve it until it hits a high quality bar", "hill_climb"),                      # c1128-230916
            ("use the abab metaresearch loop across hermes dependency graph", "hill_climb"),     # c1129-202711
            ("in parallel run the same system for decision models, SLMs, local decision models", "fanout"),  # 021034
            ("so I really just need you to orchestrate all of this and keep everything in line like your only goal "
             "is to be a product manager and coordinate all of these lanes", "supervisor"),      # c1129-114826
        ]
        for sentence, pid in cases:
            r = parse(KEVIN + "\n\n" + sentence)
            self.assertEqual(r.pattern, pid, (sentence, r.pattern_said))

    def test_modal_request_forms_still_count(self):
        # review round 1: a first narrowing dropped every sentence with might/may/could/would; each worked on ee810e5
        cases = [
            ("I would like 3 agents on this", 3, None),
            ("could we run 5 agents on the disk history", 5, None),
            ("you may use 4 agents for this", 4, None),
            ("spawn 5 agents, it would be faster", 5, None),
            ("we could fan out 3 agents to analyze bug timing against fix speed", 3, "fanout"),
            ("run a critic loop on the readme, it might take a while", None, "critic_loop"),
            ("iterate on the readme with a critic until it is tight, it could take a while", None, "critic_loop"),
            ("would love a swarm on this", None, "fanout"),
        ]
        for text, n, pid in cases:
            r = parse(text)
            if n is not None:
                self.assertEqual(r.agents, n, (text, r.said))
            if pid is not None:
                self.assertEqual(r.pattern, pid, (text, r.pattern_said))
            self.assertTrue(has_orchestration_signal(text), text)

    def test_evaluative_and_need_forms_still_count(self):
        # review round 2: RX_MUSING read these requests as musing; each worked on ee810e5
        cases = [
            ("would be great if you ran 3 agents on this", 3, None),
            ("it would be nice to have a critic loop on the readme", None, "critic_loop"),
            ("would be awesome to fan out 5 agents", 5, "fanout"),
            ("might as well run 5 agents on it", 5, None),
            ("we might need 3 agents for this", 3, None),
            ("could have 3 agents look at the disk history", 3, None),
        ]
        for text, n, pid in cases:
            r = parse(text)
            if n is not None:
                self.assertEqual(r.agents, n, (text, r.said))
            if pid is not None:
                self.assertEqual(r.pattern, pid, (text, r.pattern_said))
            self.assertTrue(has_orchestration_signal(text), text)

    def test_worth_and_good_idea_forms_still_count(self):
        # review round 4: "be worth / be a good idea" is a soft proposal, not musing; each worked on ee810e5
        cases = [
            ("it might be worth running 3 agents on this", 3, None),
            ("it may be a good idea to run 3 agents", 3, None),
            ("could be worth a critic loop on the readme", None, "critic_loop"),
            ("it would probably be a smart move to fan out 4 agents", 4, "fanout"),
            ("might be sensible to run 2 agents here", 2, None),
        ]
        for text, n, pid in cases:
            r = parse(text)
            if n is not None:
                self.assertEqual(r.agents, n, (text, r.said))
            if pid is not None:
                self.assertEqual(r.pattern, pid, (text, r.pattern_said))
            self.assertTrue(has_orchestration_signal(text), text)

    def test_might_plus_plain_verb_is_a_proposal(self):
        # review round 3: "might <verb>" is a proposal; only might be/have+participle/seem is musing
        cases = [
            ("we might run 5 agents on it", 5, None),
            ("we might fan out 3 agents to check the logs", 3, "fanout"),
            ("you might run 3 agents in parallel", 3, "fanout"),
            ("I might use a critic loop here", None, "critic_loop"),
            ("maybe we might spawn 4 agents tonight", 4, None),
            ("we might try 3 agents first", 3, None),
        ]
        for text, n, pid in cases:
            r = parse(text)
            if n is not None:
                self.assertEqual(r.agents, n, (text, r.said))
            if pid is not None:
                self.assertEqual(r.pattern, pid, (text, r.pattern_said))
            self.assertTrue(has_orchestration_signal(text), text)

    def test_might_musing_shapes_are_dropped(self):
        for text in ("it might be better suited for running a hundred agents",
                     "I might have continued to iterate on it", "a swarm might seem faster with 5 agents"):
            self.assertFalse(has_orchestration_signal(text), text)
            self.assertIsNone(parse(text).agents, text)

    def test_perfect_tense_modal_is_still_musing(self):
        for text in ("I could have run 3 agents on it", "we would have been fine with 5 agents",
                     "it may have iterated with a critic"):
            self.assertFalse(has_orchestration_signal(text), text)
            self.assertIsNone(parse(text).agents, text)

    def test_musing_clause_is_dropped_but_its_sentence_is_kept(self):
        t = "run 3 agents on the disk history, though pi might be better for a hundred agents"
        self.assertEqual(parse(t).agents, 3)
        self.assertFalse(parse("it might not be very good at managing swarms").pattern)

    def test_feedback_loop_goal_does_not_fire_the_hook(self):
        # verbatim 20261129_201812: the broad modal rule hid this; the hook must neutralise named surfaces like parse
        t = KEVIN + "\n\nBecause any latency improvements that we can make to tighten the feedback loop would help, so much"
        self.assertFalse(has_orchestration_signal(t))

    def test_short_taste_ask_is_still_taste(self):
        self.assertEqual(parse("make the dash widget look less cluttered").taste, "ui")
        self.assertEqual(parse("redo the home ux, I wanna pick").taste, "ui")

    def test_single_agent_still_counts(self):
        self.assertEqual(parse("use a single agent for this").agents, 1)
        self.assertEqual(parse("one agent, just fix it").agents, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
