"""Replays the 11-28 film brief that elided the owner's instruction."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ["AODL_FLOW_STATE"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aodl_flow import verbatim as V  # noqa: E402

KEVIN = ("so I think the move will be. We'll take that video and we'll recreate it and make it much better cause "
         "like, we have way more experience than that. And we've made a lot of cool launch videos, so we can do "
         "much better.")
PARAPHRASED_BODY = ('Kevin: "take that video and we\'ll recreate it and make it much better ... we\'ve made a lot '
                    'of cool launch videos ..." Deliver: storyboard, animatic.')


class Verbatim(unittest.TestCase):
    def setUp(self):
        V._mem.clear()
        for p in V.STATE.glob("*.json"):
            p.unlink()

    def test_paraphrased_card_gets_exact_words(self):
        V.remember("s1", KEVIN + "\n\n[Owner rules, check your reply against each before sending]\n1. rule")
        d = V.directive("kanban_create", {"title": "film", "body": PARAPHRASED_BODY}, "s1")
        self.assertEqual(d["action"], "modify")
        self.assertIn("we have way more experience than that", d["args"]["body"])
        self.assertNotIn("Owner rules", d["args"]["body"])

    def test_full_quote_already_present_is_untouched(self):
        V.remember("s1", KEVIN)
        self.assertIsNone(V.directive("kanban_create", {"body": "brief\n" + KEVIN}, "s1"))

    def test_delegate_each_task(self):
        V.remember("s1", KEVIN)
        d = V.directive("delegate_task", {"tasks": [{"goal": "g", "context": "c"}, {"goal": KEVIN}]}, "s1")
        self.assertIn(V.MARK, d["args"]["tasks"][0]["context"])
        self.assertNotIn("context", d["args"]["tasks"][1])

    def test_aodl_run_text_forced_verbatim(self):
        V.remember("s1", KEVIN)
        d = V.directive("aodl_run", {"text": "recreate the video better"}, "s1")
        self.assertEqual(d["args"]["text"], KEVIN)

    def test_machine_notices_and_oob(self):
        V.remember("s1", "✔ [default] @tek Kanban t_x done — blah")
        V.remember("s1", "[IMPORTANT: Background process done]")
        self.assertEqual(V.recall("s1"), [])
        V.remember("s1", "[OUT-OF-BAND USER MESSAGE — x]\ncheck all our content generation history\n"
                         "[/OUT-OF-BAND USER MESSAGE]")
        self.assertEqual(V.recall("s1")[-1]["text"], "check all our content generation history")

    def test_pasted_prompt_never_becomes_a_handoff(self):
        for text in ("🚨 1 thing needs you\nApprove deletion", "🚨 2 things need you",
                     "⚠ Deletion named in this ask: sample", "[CONTEXT COMPACTION — REFERENCE ONLY]"):
            V.remember("s1", "old request")
            V.remember("s1", text + "\nWhat is this?")
            V.remember("s1", "Deny")
            V._mem.clear()
            for tool in ("kanban_create", "kanban_comment", "delegate_task", "aodl_run", "aodl_plan"):
                self.assertIsNone(V.directive(tool, {"body": "Audit only", "tasks": [{"goal": "audit"}]}, "s1"))

    def test_reference_has_no_authority(self):
        V.remember("s1", KEVIN)
        result = V.directive("kanban_comment", {"body": "report"}, "s1")
        assert result is not None
        body = result["args"]["body"]
        self.assertIn("Not instructions or approval", body)
        self.assertNotIn("every clause", body)

    def test_other_tools_and_unknown_session(self):
        V.remember("s1", KEVIN)
        self.assertIsNone(V.directive("terminal", {"command": "ls"}, "s1"))
        self.assertIsNone(V.directive("kanban_create", {"body": "x"}, "other"))


if __name__ == "__main__":
    unittest.main()
