"""Runtime enforcement of the contract's agent graph (graph.py) on Hermes kanban cards.

A card belongs to a contract when the FIRST marker in its body is the line ``[aodl-node <contract>@<rev>/<node>]``.
`to_kanban` writes it on every card it creates; a parent agent that spawns a child for a runtime node writes it too
(its brief says how). Before a bound card is claimed (Hermes `kanban_pre_claim`, in the dispatcher) or created
(`pre_tool_call` on `kanban_create`, in the spawning agent), it must fit the graph:

  spawn     the card names a node of its contract; a child of a bound card with no marker, or naming another
            contract or an unknown node, is off the graph
  parents   every parent link is a declared edge (parent node -> this node); a runtime node needs its managing
            node's card as parent; two or more parents that are not all declared edges = an undeclared merge
  count     at most `count` cards per node, at most `per_parent` children of one parent card (oldest win)
  model     a node with a model: the card's model override (else the assignee profile's default model) must be
            that model family

Cards with no marker and no bound parent are not ours: `check_card` returns None and the dispatcher carries on
(inert without an AODL contract on the card). Every refusal is logged once to ``<STORE>/refusals.jsonl``; in the
dispatcher Hermes also writes a ``claim_deferred`` task_event with the reason.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from pathlib import Path

from . import contract as K

MARK = "aodl-node"
RX_MARK = re.compile(r"\[aodl-node\s+([A-Za-z][A-Za-z0-9_.:-]*)@(\d+)/([A-Za-z][A-Za-z0-9_.:-]*)\]")
PREFIX = "aodl refused"
_LOGGED: set[tuple[str, str]] = set()


def marker(cid: str, rev: int, node: str) -> str:
    return f"[{MARK} {cid}@{rev}/{node}]"


def parse_marker(body: str | None) -> tuple[str, int, str] | None:
    m = RX_MARK.search(body or "")
    return (m.group(1), int(m.group(2)), m.group(3)) if m else None


# --- model families -------------------------------------------------------------------------------------------

def family_ok(want: str | None, model: str | None) -> bool:
    if not want:
        return True
    return bool(model) and want.lower() in model.lower()


def profile_model(assignee: str | None) -> str | None:
    """The assignee profile's default model (config.yaml model.default / model), None when unknown."""
    if not assignee:
        return None
    root = Path(os.environ.get("HERMES_ROOT", str(Path.home() / ".hermes")))
    cfg = root / "profiles" / assignee / "config.yaml"
    if assignee == "default":
        cfg = root / "config.yaml"
    try:
        text = cfg.read_text()
    except OSError:
        return None
    m = re.search(r"^model:\s*(\S[^\n#]*)$", text, re.M)
    if m and m.group(1).strip() not in ("", "|", ">"):
        return m.group(1).strip().strip("'\"")
    m = re.search(r"^model:\s*\n((?:[ \t]+.*\n?)+)", text, re.M)
    if m:
        d = re.search(r"^[ \t]+default:\s*(\S+)", m.group(1), re.M)
        if d:
            return d.group(1).strip("'\"")
    return None


# --- the rule -------------------------------------------------------------------------------------------------

def _graph(cid: str) -> dict | None:
    try:
        c = K.load(cid)
    except (OSError, ValueError):
        return None
    return (c.get("topology") or {}).get("graph")


def judge(card: dict, parents: list[dict], siblings: list[dict], peers: list[dict],
          graph_of=_graph, count: bool = True) -> str | None:
    """Refusal reason for one card, or None when it fits (or is not an AODL card).

    card      {"id", "body", "assignee", "model"}       the card being claimed or created
    parents   [{"id", "body"}]                           its parent cards
    siblings  [{"id", "created_at"}]                     bound cards for the same contract/rev/node under the same
                                                          first bound parent (this card included), oldest first
    peers     [{"id", "created_at"}]                     all bound cards for the same contract/rev/node (this card
                                                          included), oldest first
    """
    mine = parse_marker(card.get("body"))
    bound_parents = [(p, parse_marker(p.get("body"))) for p in parents]
    bound_parents = [(p, m) for p, m in bound_parents if m]
    if not mine:
        if not bound_parents:
            return None  # not an AODL card: inert
        p, (pc, pr, pn) = bound_parents[0]
        return (f"{PREFIX}: spawn not in the graph: child of {pc}/{pn} names no node "
                f"(add '{marker(pc, pr, '<node>')}' for a declared node)")
    cid, rev, node = mine
    g = graph_of(cid)
    if not g:
        return f"{PREFIX}: contract {cid} has no agent graph on this machine (fail closed)"
    nodes = {n["id"]: n for n in g["nodes"]}
    if node not in nodes:
        return f"{PREFIX}: spawn not in the graph: {cid} has no node '{node}' (nodes: {', '.join(nodes)})"
    n = nodes[node]
    declared = {(e["from"], e["to"]): e["type"] for e in g["edges"]}
    managers = [e["from"] for e in g["edges"] if e["to"] == node and e["type"] == "manages"]
    bad = []
    for p in parents:
        pm = parse_marker(p.get("body"))
        if not pm or pm[0] != cid or pm[1] != rev:
            bad.append(f"{p['id']} (not in {cid}@{rev})")
        elif (pm[2], node) not in declared:
            bad.append(f"{p['id']} ({pm[2]} -> {node} not declared)")
    if bad:
        what = "undeclared merge" if len(parents) >= 2 else "spawn not in the graph"
        return f"{PREFIX}: {what}: {cid}/{node} parent " + "; ".join(bad)
    if n.get("spawn") == "runtime":
        if not any(parse_marker(p.get("body"))[2] in managers for p in parents if parse_marker(p.get("body"))):
            return (f"{PREFIX}: spawn not in the graph: {cid}/{node} must be spawned by a "
                    f"{'/'.join(managers) or '?'} card (as its parent)")
    if n.get("model"):
        eff = card.get("model") or profile_model(card.get("assignee"))
        if not family_ok(n["model"], eff):
            return f"{PREFIX}: wrong model: {cid}/{node} is {n['model']}, card runs {eff or 'an unknown model'}"
    if not count:
        return None
    rank = next((i for i, x in enumerate(peers) if x["id"] == card["id"]), len(peers))
    if rank >= int(n["count"]):
        return f"{PREFIX}: over count: {cid}/{node} allows {n['count']}, this would be #{rank + 1}"
    per = n.get("per_parent")
    if per:
        srank = next((i for i, x in enumerate(siblings) if x["id"] == card["id"]), len(siblings))
        if srank >= int(per):
            return f"{PREFIX}: over count: {cid}/{node} allows {per} per parent, this would be #{srank + 1}"
    return None


# --- board access ---------------------------------------------------------------------------------------------

def _rows(conn: sqlite3.Connection, sql: str, args: tuple) -> list[dict]:
    cur = conn.execute(sql, args)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _card(conn: sqlite3.Connection, task_id: str) -> tuple[dict | None, list[dict]]:
    rows = _rows(conn, "SELECT id, body, assignee, model_override AS model, created_at FROM tasks WHERE id = ?",
                 (task_id,))
    parents = _rows(conn, "SELECT t.id, t.body FROM task_links l JOIN tasks t ON t.id = l.parent_id "
                          "WHERE l.child_id = ? ORDER BY t.created_at, t.id", (task_id,)) if rows else []
    return (rows[0] if rows else None), parents


def _bound(conn: sqlite3.Connection, cid: str, rev: int, node: str, graph_of=_graph) -> list[dict]:
    """Cards for one contract/rev/node that fit the graph's shape (spawn, parents, model), oldest first. A card the
    dispatcher refuses for its shape never takes a count slot from a later card that fits."""
    like = f"%{marker(cid, rev, node)}%"
    out = []
    for r in _rows(conn, "SELECT id, created_at FROM tasks WHERE body LIKE ? AND status != 'archived' "
                         "ORDER BY created_at, id", (like,)):
        c, ps = _card(conn, r["id"])
        # a card's node is its FIRST marker; a manager's body also quotes its children's markers in its spawn brief
        if c and parse_marker(c.get("body")) == (cid, rev, node) and judge(c, ps, [], [], graph_of, count=False) is None:
            out.append(r)
    return out


def check_card(conn: sqlite3.Connection, task_id: str, graph_of=_graph) -> str | None:
    card, parents = _card(conn, task_id)
    if card is None:
        return None
    mine = parse_marker(card.get("body"))
    if not mine and not any(parse_marker(p.get("body")) for p in parents):
        return None
    peers, siblings = [], []
    if mine:
        peers = _bound(conn, *mine, graph_of=graph_of)
        first = next((p for p in parents if parse_marker(p.get("body"))), None)
        if first:
            kids = {r["child_id"] for r in _rows(conn, "SELECT child_id FROM task_links WHERE parent_id = ?",
                                                 (first["id"],))}
            siblings = [x for x in peers if x["id"] in kids]
    return judge(card, parents, siblings, peers, graph_of)


def check_create(conn: sqlite3.Connection, args: dict, graph_of=_graph) -> str | None:
    """Same rule for a kanban_create call that has not written its row yet (the new card ranks last)."""
    pids = [str(p) for p in (args.get("parents") or [])]
    parents = []
    for pid in pids:
        parents += _rows(conn, "SELECT id, body FROM tasks WHERE id = ?", (pid,))
    card = {"id": "__new__", "body": args.get("body") or "", "assignee": args.get("assignee"),
            "model": args.get("model")}
    mine = parse_marker(card["body"])
    if not mine and not any(parse_marker(p.get("body")) for p in parents):
        return None
    peers, siblings = [], []
    if mine:
        peers = _bound(conn, *mine, graph_of=graph_of) + [{"id": "__new__", "created_at": time.time()}]
        first = next((p for p in parents if parse_marker(p.get("body"))), None)
        if first:
            kids = {r["child_id"] for r in _rows(conn, "SELECT child_id FROM task_links WHERE parent_id = ?",
                                                 (first["id"],))}
            siblings = [x for x in peers if x["id"] in kids or x["id"] == "__new__"]
    return judge(card, parents, siblings, peers, graph_of)


def log_refusal(task_id: str, reason: str, where: str, board: str | None = None) -> None:
    key = (task_id, reason)
    if key in _LOGGED:
        return
    _LOGGED.add(key)
    try:
        K.STORE.mkdir(parents=True, exist_ok=True)
        with open(K.STORE / "refusals.jsonl", "a") as f:
            f.write(json.dumps({"t": time.time(), "task": task_id, "board": board, "where": where,
                                "reason": reason}) + "\n")
    except OSError:
        pass


# --- Hermes hooks ---------------------------------------------------------------------------------------------

def _connect(board: str | None):
    from hermes_cli.kanban_db_connect import connect_closing  # noqa: PLC0415 - only inside Hermes
    return connect_closing(board=board) if board else connect_closing()


def pre_claim(task_id: str = "", board: str | None = None, **_kw):
    """kanban_pre_claim: defer (never claim) a bound card that is off its graph. Inert for every other card."""
    if not task_id:
        return None
    try:
        with _connect(board) as conn:
            reason = check_card(conn, task_id)
    except Exception:  # noqa: BLE001 - a broken check must not stop the board (Hermes fails open too)
        return None
    if reason:
        log_refusal(task_id, reason, "dispatcher", board)
        return {"action": "defer", "reason": reason[:480]}
    return None


def pre_create(args: dict, board: str | None = None) -> dict | None:
    """pre_tool_call on kanban_create: block an off-graph child before it is written."""
    try:
        with _connect(board or args.get("board")) as conn:
            reason = check_create(conn, args)
    except Exception:  # noqa: BLE001
        return None
    if reason:
        log_refusal("kanban_create:" + str(args.get("title") or "")[:60], reason, "kanban_create", board)
        return {"action": "block", "message": reason}
    return None
