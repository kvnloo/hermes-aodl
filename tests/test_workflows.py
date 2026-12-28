"""Workflow dictionary: a strong match supplies the pattern only when the user named none; their words still win."""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_TMP = tempfile.mkdtemp(prefix="aodl-wf-test-")
os.environ["AODL_FLOW_HOME"] = _TMP + "/store"
os.environ["AODL_FLOW_STATE"] = _TMP + "/state"
os.environ.setdefault("AODL_ROUTING_LIVE", str(Path(tempfile.mkdtemp()) / "live.json"))

from aodl_flow import contract as K, workflows  # noqa: E402

BUNDLED = str(ROOT / "data" / "workflows.json")
AODL = os.environ.get("AODL_ROOT", "")


def test_bundled_copy_loads():
    wfs = workflows.load(BUNDLED)
    assert len(wfs) >= 30, len(wfs)
    ids = {w["id"] for w in wfs}
    assert {"dream-loop", "upstream", "route-to-owner", "swarm-research"} <= ids, ids
    for w in wfs:
        assert w["pattern"] and w["owner"], w["id"]


def test_strong_match_on_trigger_phrase():
    m = workflows.match("dream loop this hero shot", BUNDLED)
    assert m and m["id"] == "dream-loop" and m["match"] == "strong", m


def test_no_match_on_unrelated_words():
    assert workflows.match("what time is it in tokyo", BUNDLED) is None


def test_search_finds_owner():
    rows = workflows.search("upstream contribution", BUNDLED)
    assert rows and rows[0]["id"] == "upstream", [r["id"] for r in rows]


def _build(text, **kw):
    return K.build(text, aodl_root=AODL, source="test", workflows_path=BUNDLED, **kw)


def test_named_pattern_beats_workflow():
    w = workflows.match("best of 3 on the upstream contribution", BUNDLED)
    c = _build("best of 3 on the upstream contribution")
    assert c["pattern"] == "best_of_n", (c["pattern"], c["why"], w)


def test_workflow_supplies_pattern_when_none_named():
    trig = next(t for t in workflows.load(BUNDLED)[0]["triggers"] or [] if len(t) >= 4) if workflows.load(BUNDLED)[0]["triggers"] else None
    wf = workflows.load(BUNDLED)[0]
    if not trig:
        return
    c = _build(f"3 agents: {trig}")
    assert c["workflow"]["id"] == wf["id"] and c["workflow"]["match"] == "strong", c["workflow"]
    if wf["pattern"] != "solo":
        assert c["pattern"] in (wf["pattern"], wf.get("fallback")), (c["pattern"], c["why"])
        assert "workflow" in c["why"], c["why"]
    assert c["valid"], c["issues"]


def test_broken_dictionary_never_stops_a_contract():
    bad = Path(tempfile.mkdtemp()) / "workflows.json"
    bad.write_text("{not json")
    c = K.build("swarm of 3 on the repos", aodl_root=AODL, source="test", workflows_path=str(bad))
    assert c["valid"] and c["pattern"] == "fanout", (c["pattern"], c["issues"])




def test_match_prefers_longest_trigger_and_cache_detects_size_change():
    with tempfile.TemporaryDirectory(prefix="aodl-wf-hard-") as td:
        p = Path(td) / "workflows.json"
        doc = {
            "schema": "wf.v1",
            "workflows": [
                {"id": "generic-build", "name": "Build", "pattern": "solo", "owner": "dev",
                 "triggers": ["build", "build release package"]},
                {"id": "release-helper", "name": "Release", "pattern": "fanout", "owner": "ops",
                 "triggers": ["build release"]},
            ],
        }
        p.write_text(json.dumps(doc), encoding="utf-8")
        m = workflows.match("please build release package now", str(p))
        assert m and m["id"] == "generic-build" and m["hit"] == "build release package", m
        st = p.stat()
        doc["workflows"][0]["owner"] = "updated-owner-name"
        p.write_text(json.dumps(doc), encoding="utf-8")
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
        reloaded = workflows.load(str(p))
        assert reloaded[0]["owner"] == "updated-owner-name", reloaded


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
