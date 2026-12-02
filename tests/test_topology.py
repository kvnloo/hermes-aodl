"""Topologies asked in plain words become the AODL spec's graph, and the kanban dispatcher holds runs to it.

The three plain asks must each build a contract that passes kvnloo/aodl's validator and Hermes dry-run compiler and
whose agent graph is well formed; a run that leaves the graph (extra spawn, wrong model, over count, undeclared
merge) must be refused. Board rows live in a scratch SQLite file with the kanban columns the check reads.

Run: AODL_ROOT=<aodl checkout> python3 tests/test_topology.py
"""
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("AODL_FLOW_HOME", tempfile.mkdtemp(prefix="aodl-topology-test-"))

from aodl_flow import contract as K  # noqa: E402
from aodl_flow import dispatch, enforce  # noqa: E402
from aodl_flow import graph as G  # noqa: E402

ROOT = K.find_aodl_root()
if not ROOT:
    sys.exit("AODL checkout not found: clone https://github.com/kvnloo/aodl and set AODL_ROOT")
_SPEC = {}


def spec():
    if not _SPEC:
        _SPEC["validate"], _SPEC["compile"] = K._load_spec(ROOT)
    return _SPEC["validate"], _SPEC["compile"]


def built(text):
    c = K.build(text, aodl_root=ROOT)
    validate, compile_document = spec()
    assert not validate(c["aodl"]), (text, validate(c["aodl"]))
    plan, issues = compile_document(c["aodl"])
    assert plan and not issues, (text, issues)
    assert c["valid"], (text, c["issues"])
    assert G.check(c["topology"]["graph"]) == [], G.check(c["topology"]["graph"])
    return c


# --- 1. plain words -> the spec's graph -----------------------------------------------------------------------

def test_create_a_swarm():
    c = built("create a swarm")
    assert c["pattern"] == "fanout"
    dyn = c["aodl"]["policies"]["dynamic"]
    assert dyn["allowed"] and dyn["maxChildren"] >= 1 and dyn["maxDepth"] == 1   # ir-map swarm.requires
    assert c["aodl"]["constraints"]["budgets"]["children"] >= 1
    assert c["topology"]["asked"] == "swarm" and c["topology"]["requires_ok"], c["topology"]
    g = c["topology"]["graph"]
    assert {e["type"] for e in g["edges"]} == {"manages", "merges", "verifies"}
    assert all(e["type"] == "merges" for e in g["edges"] if e["to"] == "synth")


def test_spin_up_the_council():
    c = built("spin up the council")
    assert c["pattern"] == "council" and c["topology"]["id"] == "council", c["topology"]
    pol = c["aodl"]["policies"]
    assert set(pol["kinds"]) >= {"fanout", "reducer"} and pol["fanIn"] == "quorum" and pol["quorum"] == 3
    rels = {e["relation"] for e in c["aodl"]["intentGraph"]["edges"]}
    assert {"dependency", "critique"} <= rels                                    # ir-map council typicalEdges
    g = c["topology"]["graph"]
    members = [n for n in g["nodes"] if n["role"] == "member"]
    assert len(members) == 4
    assert all({"from": m["id"], "to": "chair", "type": "merges"} in g["edges"] for m in members)


def test_one_opus_managing_five_sonnet_managing_five_haiku_each():
    for text in ("1 Opus managing 5 Sonnet managing 5 Haiku each",
                 "hey, I want one Opus agent managing five Sonnet agents managing five Haiku agents each"):
        c = built(text)
        assert c["pattern"] == "supervisor" and c["agents"] == 31, (c["pattern"], c["agents"])
        g = c["topology"]["graph"]
        assert g["agents"] == 31
        got = {n["id"]: (n["model"], n["count"], n["per_parent"], n["spawn"]) for n in g["nodes"]}
        assert got == {"lead": ("opus", 1, None, "dispatch"), "mgr": ("sonnet", 5, 5, "runtime"),
                       "worker": ("haiku", 25, 5, "runtime")}, got
        assert g["edges"] == [{"from": "lead", "to": "mgr", "type": "manages"},
                              {"from": "mgr", "to": "worker", "type": "manages"}]
        pol = c["aodl"]["policies"]
        assert "recursion" in pol["kinds"] and pol["dynamic"] == {"allowed": True, "maxChildren": 5, "maxDepth": 2}
        assert c["topology"]["id"] == "hierarchy"
        # the IR stays model-free (spec: core excludes vendor/model names)
        assert "opus" not in str(c["aodl"]["intentGraph"]).lower().replace("opus x1", "")


def test_tree_over_limit_is_refused_not_clamped():
    c = K.build("1 opus managing 9 sonnet managing 9 haiku each", aodl_root=ROOT)
    assert c["agents"] == 91 and not c["valid"] and any("64-agent" in i for i in c["issues"]), c["issues"]


def test_kanban_dry_run_creates_only_the_lead_with_marker_and_model():
    c = built("1 Opus managing 5 Sonnet managing 5 Haiku each")
    r = dispatch.to_kanban(c, assignee="worker", dry=True)
    assert [x["node"] for x in r["cards"]] == ["lead"], r["cards"]
    card = r["cards"][0]
    assert enforce.marker(c["id"], 0, "lead") in card["body"]
    assert "--model" in card["args"] and "claude-opus-5-5" in card["args"]
    assert "exactly 5 cards for node 'mgr'" in card["body"] and enforce.marker(c["id"], 0, "mgr") in card["body"]


# --- 2. runtime: off-graph runs are refused -------------------------------------------------------------------

class Board:
    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript("CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT, body TEXT, assignee TEXT, "
                                "status TEXT, created_at INTEGER, model_override TEXT);"
                                "CREATE TABLE task_links (parent_id TEXT, child_id TEXT);")
        self.t = 0

    def card(self, ident, c=None, node=None, model=None, parents=(), body=""):
        self.t += 1
        if c is not None:
            body = f"{body}\n{enforce.marker(c['id'], c['revision'], node)}"
        self.conn.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?,?)",
                          (ident, ident, body, "worker", "ready", self.t, model))
        for p in parents:
            self.conn.execute("INSERT INTO task_links VALUES (?,?)", (p, ident))
        return ident

    def why(self, ident):
        return enforce.check_card(self.conn, ident)


def _tree_board():
    c = built("1 Opus managing 5 Sonnet managing 5 Haiku each")
    b = Board()
    b.card("lead", c, "lead", "claude-opus-5-5")
    for i in range(1, 6):
        b.card(f"m{i}", c, "mgr", "claude-sonnet-5-5", ["lead"])
        for j in range(1, 6):
            b.card(f"m{i}w{j}", c, "worker", "claude-haiku-5-5", [f"m{i}"])
    return c, b


def test_a_managers_spawn_brief_does_not_count_as_a_child():
    # live 12-02: the lead's body quotes the worker marker in its spawn brief and was counted as worker #1
    c = built("1 haiku managing 2 haiku")
    lead_body = dispatch.to_kanban(c, assignee="worker", dry=True)["cards"][0]["body"]
    b = Board()
    b.card("lead", body=lead_body, model="claude-haiku-5-5")
    b.card("w1", c, "worker", "claude-haiku-5-5", ["lead"])
    b.card("w2", c, "worker", "claude-haiku-5-5", ["lead"])
    assert b.why("lead") is None and b.why("w1") is None and b.why("w2") is None, (b.why("w1"), b.why("w2"))
    b.card("w3", c, "worker", "claude-haiku-5-5", ["lead"])
    assert "over count" in b.why("w3")


def test_on_graph_31_agents_all_pass():
    c, b = _tree_board()
    ids = [r[0] for r in b.conn.execute("SELECT id FROM tasks")]
    assert len(ids) == 31
    assert [i for i in ids if b.why(i)] == [], {i: b.why(i) for i in ids if b.why(i)}


def test_extra_spawn_is_refused():
    c, b = _tree_board()
    b.card("stray", parents=["m1"], body="a follow-up card the manager made up")   # child of a bound card, no node
    assert "spawn not in the graph" in b.why("stray"), b.why("stray")
    b.card("skip", c, "worker", "claude-haiku-5-5", ["lead"])                     # lead -> worker is not an edge
    assert "spawn not in the graph" in b.why("skip"), b.why("skip")
    b.card("ghost", c, "reviewer", "claude-haiku-5-5", ["lead"])                  # no such node
    assert "no node 'reviewer'" in b.why("ghost"), b.why("ghost")
    b.card("orphan", c, "worker", "claude-haiku-5-5")                             # runtime node with no manager
    assert "must be spawned by a mgr card" in b.why("orphan"), b.why("orphan")


def test_wrong_model_is_refused():
    c, b = _tree_board()
    b.conn.execute("DELETE FROM tasks WHERE id = 'm2w5'")
    b.card("m2w5x", c, "worker", "claude-opus-5-5", ["m2"])                       # opus on a haiku node
    assert "wrong model" in b.why("m2w5x") and "haiku" in b.why("m2w5x"), b.why("m2w5x")


def test_over_count_is_refused():
    c, b = _tree_board()
    b.card("m6", c, "mgr", "claude-sonnet-5-5", ["lead"])                         # 6th manager: count is 5
    assert "over count" in b.why("m6") and "allows 5" in b.why("m6"), b.why("m6")
    b.card("m1w6", c, "worker", "claude-haiku-5-5", ["m1"])                       # 6th worker under m1
    assert "over count" in b.why("m1w6"), b.why("m1w6")
    # a refused card never takes a slot: the wrong-model card above does not push a later good one over
    c2, b2 = _tree_board()
    b2.conn.execute("DELETE FROM tasks WHERE id = 'm3w5'")
    b2.card("bad", c2, "worker", "claude-opus-5-5", ["m3"])
    b2.card("good", c2, "worker", "claude-haiku-5-5", ["m3"])
    assert "wrong model" in b2.why("bad") and b2.why("good") is None, (b2.why("bad"), b2.why("good"))


def test_undeclared_merge_is_refused():
    c, b = _tree_board()
    b.card("join", c, "worker", "claude-haiku-5-5", ["m1", "lead"])               # lead -> worker undeclared
    assert "undeclared merge" in b.why("join"), b.why("join")
    s = built("swarm of 2 on dead code")
    b.card("s-check", s, "check", None, [])
    b.card("s-w1", s, "w1", None, [])
    b.card("s-synth", s, "synth", None, ["s-w1"])
    b.card("s-check2", s, "check", None, ["s-synth", "s-w1"])                     # w1 -> check is not declared
    assert "undeclared merge" in b.why("s-check2"), b.why("s-check2")
    b.card("other", built("create a swarm"), "synth", None, ["s-w1"])             # merge across contracts
    assert "not in" in b.why("other"), b.why("other")


def test_kanban_create_is_blocked_before_it_is_written():
    c, b = _tree_board()
    ok = {"title": "x", "assignee": "worker", "parents": ["lead"], "model": "claude-sonnet-5-5",
          "body": enforce.marker(c["id"], 0, "mgr")}
    assert "over count" in enforce.check_create(b.conn, ok)                       # 5 managers already exist
    b.conn.execute("DELETE FROM tasks WHERE id = 'm5'")
    assert enforce.check_create(b.conn, ok) is None
    assert "wrong model" in enforce.check_create(b.conn, {**ok, "model": "claude-haiku-5-5"})
    assert "spawn not in the graph" in enforce.check_create(b.conn, {**ok, "body": "untagged"})


def test_cards_without_a_contract_are_untouched():
    b = Board()
    b.card("plain")
    b.card("plain-child", parents=["plain"], model="whatever")
    assert b.why("plain") is None and b.why("plain-child") is None
    assert enforce.check_create(b.conn, {"title": "x", "parents": ["plain"], "body": "hi"}) is None


def test_missing_contract_fails_closed():
    b = Board()
    b.card("lost", body="[aodl-node c0000-000000-nope@0/lead]")
    assert "fail closed" in b.why("lost")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
