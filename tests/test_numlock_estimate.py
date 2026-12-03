"""Number lock must not block a plan file whose percent is a saving estimate next to a dollar figure (12-02, t_dd83d47a).

Run: python3 -I tests/test_numlock_estimate.py
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aodl_flow import numlock as N  # noqa: E402

OWNER = ["i want duet equivalent hermes opus usage at 99%"]
PLAN = ("Base: ~$1,598 Opus-equivalent in 18h (Duet $896 + Hermes $702). "
        "Target cut: ~$410-690 (26-43%), estimates applied in sequence so overlaps aren't double counted.")


class EstimateIsNotASetting(unittest.TestCase):
    def test_plan_with_dollar_range_share_passes(self):
        self.assertEqual(N.conflicts(OWNER, PLAN), [])

    def test_single_share_after_dollars_passes(self):
        self.assertEqual(N.conflicts(OWNER, "Target: Hermes Opus saving $150-240 = 9%."), [])
        self.assertEqual(N.conflicts(OWNER, "Duet Hermes Opus target: saves $35-50 (2-3%)"), [])

    def test_real_cap_below_his_number_still_blocks(self):
        for t in ("Duet Hermes Opus: stop at 43%", "Duet Hermes Opus cap ~43%", "Duet Hermes Opus target 40-43%",
                  "Duet Hermes Opus; limit $5 then stop at 43%"):
            self.assertTrue(N.conflicts(OWNER, t), t)

    def test_check_write_file_does_not_block_plan(self):
        from aodl_flow import verbatim
        orig = verbatim.recall
        verbatim.recall = lambda sid: [{"text": m} for m in OWNER]
        try:
            self.assertIsNone(N.check("write_file", {"path": "PLAN.md", "content": PLAN}, "s1"))
            self.assertIsNotNone(N.check("write_file", {"path": "x", "content": "Duet Hermes Opus: stop at 43%"}, "s1"))
        finally:
            verbatim.recall = orig


if __name__ == "__main__":
    unittest.main()
