"""Hardening regression tests for say, surfaces, and feedback."""
import atexit
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_TMP = Path(tempfile.mkdtemp(prefix="aodl-hard-"))
atexit.register(shutil.rmtree, _TMP, True)
os.environ["AODL_FLOW_HOME"] = str(_TMP / "store")

from aodl_flow import feedback, say, surfaces  # noqa: E402


def test_say_preserves_falsy_overrides_and_empty_policy_and_why_matches_cap():
    old_override = say.OVERRIDE_FILE
    try:
        ov = _TMP / "override-say.json"
        ov.write_text(json.dumps({"always_ask": [], "taste_domains": [], "max_variants": 0}), encoding="utf-8")
        say.OVERRIDE_FILE = ov
        loaded = say.load()
        assert loaded["always_ask"] == []
        assert loaded["taste_domains"] == []
        assert loaded["max_variants"] == 0
    finally:
        say.OVERRIDE_FILE = old_override
    empty = say.decide("delete production database", "ui", False, False, policy={})
    assert empty["gates"] == [] and empty["taste"] is False
    custom = say.decide("make it cleaner", "ui", False, False, policy={"taste_domains": ["ui"]})
    assert custom["max_variants"] == 3
    assert "<= 3" in " ".join(custom["why"]), custom["why"]


def test_surfaces_creates_conductor_dir_and_packs_candidate_keys():
    old_cond, old_arts, old_dream = surfaces.COND, surfaces.ARTS, surfaces.DREAM_ROOT
    try:
        surfaces.COND = _TMP / "missing" / "conductor"
        surfaces.ARTS = _TMP / "arts"
        surfaces.DREAM_ROOT = _TMP / "dream"
        c = {"id": "c-hard", "revision": 0, "status": "draft", "utterance": "hero", "goal": "hero"}
        res = surfaces.show_tv(c, force=True)
        assert res["shown"] is True and (surfaces.COND / "now.json").is_file()
        real = _TMP / "v2.png"
        real.write_bytes(b"PNGDATA")
        out = surfaces.publish_candidates(c, [str(_TMP / "does-not-exist.png"), str(real)], ["first", "second"])
        assert len(out) == 1 and out[0]["key"] == "A", out
        assert feedback.interpret("A", len(out))["picks"] == ["A"]
    finally:
        surfaces.COND, surfaces.ARTS, surfaces.DREAM_ROOT = old_cond, old_arts, old_dream


def test_feedback_respects_candidate_bounds():
    assert feedback.interpret("A bit darker", 0)["picks"] == []
    assert feedback.interpret("third one please", 2)["picks"] == []
    assert feedback.interpret("the last one", 0)["picks"] == []
    assert feedback.interpret("the last one", 12)["picks"] == ["H"]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
