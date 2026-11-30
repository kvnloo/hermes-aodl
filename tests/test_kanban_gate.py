"""A checker card must not become ready (or claimable) until the work it checks is done.

Regression for a solo plan with the verification edge w1 -> check: dispatch used to
create the check card with parents=[], so it ran before the work card finished.
test_core.py covers the dry-run parent lists; this
test drives the real Hermes kanban state machine (create_task / recompute_ready /
claim_task / complete_task) on a throwaway DB, so it checks readiness, not just lists.

It never touches the live board: HERMES_HOME points into a temp dir, every board
connection gets an explicit temp path, and `hermes kanban create` is replaced by a
direct create_task call that parses the same argv dispatch.to_kanban builds.

Run this script (or test_kanban_gate_leak.py) with an existing Hermes venv's Python.
Set AODL_ROOT and HERMES_AGENT_ROOT to the source checkouts.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

def _fresh_db(name: str) -> Path:
    db = TMP / f"{name}.db"
    assert db.resolve().is_relative_to(TMP)
    default_db = kb.kanban_db_path().resolve()
    assert default_db.is_relative_to(TMP), default_db
    return db


def _fake_hermes(db: Path):
    """Stand in for `hermes kanban create ... --parent X --json` against the temp DB."""
    def run(args, **kw):
        assert args[1:3] == ["kanban", "create"], args
        title, parents, opts, i = args[3], [], {}, 4
        while i < len(args):
            a = args[i]
            if a == "--json":
                i += 1
                continue
            if a == "--parent":
                parents.append(args[i + 1])
            else:
                opts[a] = args[i + 1]
            i += 2
        conn = kbc.connect(db)
        try:
            tid = kb.create_task(conn, title=title, body=opts.get("--body"), assignee=opts.get("--assignee"),
                                 parents=parents, idempotency_key=opts.get("--idempotency-key"))
        finally:
            conn.close()
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps({"id": tid}), stderr="")
    return run


def _dispatch(c: dict, db: Path, translate=None) -> dict:
    """Run the real dispatch.to_kanban (non-dry) into db; optionally swap the parent fold."""
    real_run, real_fold = dispatch.subprocess.run, getattr(dispatch, "_with_review_parents", None)
    dispatch.subprocess.run = _fake_hermes(db)
    if translate is not None:
        dispatch._with_review_parents = translate
    try:
        r = dispatch.to_kanban(c, assignee="nobody", dry=False)
    finally:
        dispatch.subprocess.run = real_run
        if real_fold is not None:
            dispatch._with_review_parents = real_fold
    return {x["node"]: x["card"] for x in r["cards"]}


def _status(conn, tid):
    return kb.get_task(conn, tid).status


def _finish(conn, tid):
    """Claim-and-complete like a worker would (fails loudly if the card was not claimable)."""
    kb.recompute_ready(conn)
    t = kb.claim_task(conn, tid, claimer="gate-test")
    assert t is not None, (tid, _status(conn, tid))
    assert kb.complete_task(conn, tid, summary="done in gate test", expected_run_id=t.current_run_id,
                            fire_lifecycle_hook=False)


def _verified_by(c: dict) -> dict[str, set[str]]:
    """check node -> the nodes it verifies (intent-graph verification edges + plan reviewChildren)."""
    tasks = {t["id"]: t["node"] for t in c["plan"]["tasks"]}
    out: dict[str, set[str]] = {}
    for e in c["aodl"]["intentGraph"]["edges"]:
        if e["relation"] == "verification":
            out.setdefault(e["to"], set()).add(e["from"])
    for t in c["plan"]["tasks"]:
        for ch in t.get("reviewChildren") or []:
            out.setdefault(tasks[ch], set()).add(t["node"])
    return out


def assert_check_waits(c: dict, cards: dict, db: Path) -> None:
    nodes = {n["id"]: n for n in c["aodl"]["intentGraph"]["nodes"]}
    gates = {v: ws & cards.keys() for v, ws in _verified_by(c).items()
             if v in cards and nodes[v]["kind"] == "verifier"}
    assert gates, ("no verifier gate in contract", c["pattern"])
    conn = kbc.connect(db)
    try:
        for v, works in gates.items():
            assert works, (c["pattern"], v)
            # Before any work is done: the checker is not ready and cannot be claimed.
            kb.recompute_ready(conn)
            assert _status(conn, cards[v]) == "todo", (c["pattern"], v, _status(conn, cards[v]))
            assert kb.claim_task(conn, cards[v], claimer="gate-test") is None, (c["pattern"], v)
            # Finish everything except the checker one card at a time in dependency order;
            # the checker stays gated until the last verified card is done.
            remaining = set(works)
            fold = getattr(dispatch, "_with_review_parents", _original_translation)
            order = [x["node"] for x in dispatch._topo(fold(
                c["plan"]["tasks"], c["aodl"]["intentGraph"]["edges"])) if x["node"] in cards]
            for node in order:
                if node == v or node in gates:
                    continue
                if _status(conn, cards[node]) == "done":
                    continue
                kb.recompute_ready(conn)
                if remaining:
                    assert _status(conn, cards[v]) == "todo", (c["pattern"], v, "early before", node)
                    assert kb.claim_task(conn, cards[v], claimer="gate-test") is None, (c["pattern"], v, node)
                _finish(conn, cards[node])
                remaining.discard(node)
            assert not remaining, (c["pattern"], v, remaining)
            # After every verified card is done: the checker is promoted and claimable.
            kb.recompute_ready(conn)
            assert _status(conn, cards[v]) == "ready", (c["pattern"], v, _status(conn, cards[v]))
            assert kb.claim_task(conn, cards[v], claimer="gate-test") is not None, (c["pattern"], v)
    finally:
        conn.close()


def _original_translation(tasks, edges):
    """Pre-fix to_kanban used plan["tasks"] as-is (no reviewChildren / verification fold)."""
    return tasks


def _test_solo_check_waits_for_w1_on_a_real_board():
    c = contract.build("review the draft", agents=1, pattern="solo", aodl_root=ROOT)
    assert any(e["relation"] == "verification" and (e["from"], e["to"]) == ("w1", "check")
               for e in c["aodl"]["intentGraph"]["edges"])
    db = _fresh_db("solo-fixed")
    cards = _dispatch(c, db)
    conn = kbc.connect(db)
    try:
        assert kb.parent_ids(conn, cards["check"]) == [cards["w1"]], kb.parent_ids(conn, cards["check"])
    finally:
        conn.close()
    assert_check_waits(c, cards, db)


def _test_original_translation_lets_check_run_first():
    """The bug, reproduced: without the fold the check card is born ready and claimable
    while w1 is still waiting on intent. assert_check_waits must reject it."""
    c = contract.build("review the draft", agents=1, pattern="solo", aodl_root=ROOT)
    db = _fresh_db("solo-original")
    cards = _dispatch(c, db, translate=_original_translation)
    conn = kbc.connect(db)
    try:
        assert kb.parent_ids(conn, cards["check"]) == []
        kb.recompute_ready(conn)
        assert _status(conn, cards["w1"]) == "todo"
        assert _status(conn, cards["check"]) == "ready"
    finally:
        conn.close()
    try:
        assert_check_waits(c, cards, db)
    except AssertionError:
        return
    raise AssertionError("gate test passed on the original translation; it would not catch the bug")


def _test_every_pattern_with_a_checker_waits_on_a_real_board():
    seen = 0
    for pid in patterns.PATTERNS:
        c = contract.build(f"test {pid}", agents=2, pattern=pid, aodl_root=ROOT)
        nodes = {n["id"]: n for n in c["aodl"]["intentGraph"]["nodes"]}
        if not any(n["kind"] == "verifier" for n in nodes.values()):
            continue
        db = _fresh_db(f"pattern-{pid}")
        cards = _dispatch(c, db)
        if not any(nodes[n]["kind"] == "verifier" for n in cards):
            continue
        assert_check_waits(c, cards, db)
        seen += 1
    assert seen, "no pattern produced a verifier card"
    print(f"  patterns with a gated checker: {seen}")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="aodl-kanban-gate-") as tmp:
        TMP = Path(tmp).resolve()
        # Set isolation before importing either project; some paths are cached on import.
        for key in tuple(os.environ):
            if key.startswith("HERMES_KANBAN_"):
                os.environ.pop(key)
        os.environ.update(AODL_FLOW_HOME=str(TMP / "aodl-flow"),
                          HERMES_HOME=str(TMP / "hermes-home"),
                          HERMES_KANBAN_WORKSPACES_ROOT=str(TMP / "workspaces"),
                          HERMES_KANBAN_ATTACHMENTS_ROOT=str(TMP / "attachments"))
        agent = Path(os.environ.get("HERMES_AGENT_ROOT", "~/.hermes/hermes-agent")).expanduser().resolve()
        sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(agent)]
        # Import the DB library directly from the preinstalled environment. The CLI
        # bootstrap can re-exec or provision a venv keyed by the temporary HERMES_HOME.
        sys.dont_write_bytecode = True
        from aodl_flow import contract, dispatch, patterns
        try:
            from hermes_cli import kanban_db as kb, kanban_db_connect as kbc
        except ImportError as exc:
            raise SystemExit(f"Use a working Hermes venv and set HERMES_AGENT_ROOT: {exc}") from exc

        ROOT = contract.find_aodl_root()
        if not (Path(ROOT) / "aodl_contract" / "validator.py").is_file():
            sys.exit("AODL checkout not found: check AODL_ROOT")
        for fn in (_test_solo_check_waits_for_w1_on_a_real_board,
                   _test_original_translation_lets_check_run_first,
                   _test_every_pattern_with_a_checker_waits_on_a_real_board):
            fn()
            print("ok", fn.__name__.lstrip("_"))
