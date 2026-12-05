"""Every pattern must pass kvnloo/aodl's fail-closed validator and the Hermes dry-run compiler.

Run: AODL_ROOT=<aodl checkout> python3 -m pytest -q tests   (or python3 tests/test_core.py)
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("AODL_FLOW_HOME", tempfile.mkdtemp(prefix="aodl-flow-test-"))

from aodl_flow import contract, patterns  # noqa: E402
from aodl_flow.parse import has_orchestration_signal, parse  # noqa: E402

ROOT = contract.find_aodl_root()
if not ROOT:
    sys.exit("AODL checkout not found: clone https://github.com/kvnloo/aodl and set AODL_ROOT")


def test_every_pattern_validates_and_compiles():
    for pid in patterns.PATTERNS:
        for n in (1, 2, 4, 12):
            c = contract.build(f"test {pid}", agents=n, pattern=pid, aodl_root=ROOT)
            assert c["valid"], (pid, n, c["issues"])
            assert c["plan"] and c["plan"]["tasks"], (pid, n)
            # drawn with AODL's own silhouette, and that silhouette passes the ir-map tau rule
            assert c["topology"]["id"] == c["topology"]["wanted"] != "unknown", (pid, n, c["topology"])


PHRASES = [
    # (phrase, expected pattern, expected agents or None, taste gate?)
    ("throw 5 agents at auditing every repo for dead code", "fanout", 5, False),
    ("best of 3 on the conductor planner prompt, codex", "best_of_n", 3, False),
    ("dream loop the TV home view, I wanna pick", "dream_loop", None, True),
    ("give me 4 variants of the landing page hero", "dream_loop", 3, True),  # taste rounds cap at 3 (say-policy)
    ("dream loop the fframes intro", "dream_loop", 2, True),               # default 2 variants
    ("make the dash widget look less cluttered", "dream_loop", None, True),
    ("use a mesh of 3 agents to explore physics papers", "fanout", 3, False),
    ("auction it between codex and claude", "best_of_n", None, False),
    ("craid the voice latency problem", "craid", None, False),
    ("refine the readme until it's tight", "critic_loop", None, False),
    ("fix the flaky test", "solo", None, False),
    # regression: "swarm of 2" must mean 2, and the goal must keep the task, not the "I want" clause
    ("swarm of 2, read only: report the git state of two repos. I want two short status cards", "fanout", 2, False),
    ("team of five on the migration", "fanout", 5, False),
    ("council of 3 on the API error codes", "best_of_n", 3, False),
    ("star of 4 on the migration", "supervisor", 4, False),
    # Kevin 2026-12-04 (t_6454ee47): a council that argues over rounds is a seminar, not a best-of-N vote
    ("use a council of 12 agents running fable advisor over 2 rounds arguing in a socratic seminar",
     "seminar", 12, False),
    ("deploy the tv app with 2 agents", "fanout", 2, False),
]


def test_phrases():
    for text, pid, n, taste in PHRASES:
        c = contract.build(text, aodl_root=ROOT)
        assert c["pattern"] == pid, (text, c["pattern"], c["why"])
        if n is not None:
            assert c["agents"] == n, (text, c["agents"])
        assert c["say"]["taste"] == taste, (text, c["say"])
        assert c["valid"], (text, c["issues"])


def test_goal_keeps_task_and_swarm_text_has_no_dummy_briefs():
    from aodl_flow import dispatch
    c = contract.build("swarm of 2, read only: report the git state of two repos. I want two short status cards",
                       aodl_root=ROOT)
    assert c["goal"].startswith("swarm of 2, read only: report the git state")
    assert c["outcome"] == "two short status cards" and "two short status cards" in c["acceptance"]
    t = dispatch.conductor_text(c)
    assert "use 3 lanes" in t and "part 1 of" not in t and "report the git state" in t, t


def test_gate_on_irreversible():
    c = contract.build("deploy the tv app with 2 agents", aodl_root=ROOT)
    assert "deploy" in c["say"]["gates"]
    assert any(n["kind"] == "humanGate" for n in c["aodl"]["intentGraph"]["nodes"])


def test_hands_off_drops_taste_gate():
    c = contract.build("redo the dashboard colors, you decide", aodl_root=ROOT)
    assert c["say"]["taste"] is False


def test_signal():
    assert has_orchestration_signal("spin up 6 agents on this")
    assert has_orchestration_signal("dream loop it")
    assert not has_orchestration_signal("what time is it in tokyo")
    assert parse("twelve lanes please").agents == 12
    assert parse("50 agents").agents == patterns.MAX_AGENTS


def test_kanban_verifier_waits_for_the_work_it_checks():
    """A verifier card must be a child of every card it verifies (plan reviewChildren /
    intent-graph verification edges), or it is claimed in parallel with nothing to check."""
    from aodl_flow import dispatch
    for pid in patterns.PATTERNS:
        c = contract.build(f"test {pid}", agents=2, pattern=pid, aodl_root=ROOT)
        nodes = {n["id"]: n for n in c["aodl"]["intentGraph"]["nodes"]}
        dry = dispatch.to_kanban(c, dry=True)
        by_node = {x["node"]: x for x in dry["cards"]}
        for e in c["aodl"]["intentGraph"]["edges"]:
            if e["relation"] != "verification" or e["from"] not in by_node or e["to"] not in by_node:
                continue
            assert f"dry-{e['from']}" in by_node[e["to"]]["parents"], (pid, e["id"], by_node[e["to"]])
        for x in dry["cards"]:
            if nodes[x["node"]]["kind"] == "verifier":
                assert x["parents"], (pid, x)


def test_named_taste_surface_is_not_a_taste_call():
    # 11-29: "similar to in the taste canvas view" named an app; the ask was a 5-lane build, not 3 variants
    r = parse("build a system to tighten feedback loop. when i use z0live + tv app, run minimum 5 lanes "
              "searching my references; as the slower lanes search more thoroughly show it on the screen, "
              "similar to in the taste canvas view i can scroll around the board")
    assert r.pattern is None, r.pattern_said
    assert r.taste is None, r.taste
    assert r.agents == 5, r.agents
    assert parse("make the taste canvas look cleaner").taste == "ui"  # a real taste ask still is one


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
