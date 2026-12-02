"""Contract -> running work, with receipts.

Two owners, picked by lifespan:
  conductor  short, visible work on the TV: candidates, research, status. Appends one line to the conductor inbox
             (~/.local/share/z0live/conductor/inbox.jsonl, conductor.py inbox()). The text carries "[aodl:<id>]"
             so `sync` can bind the conductor's ask id from events.jsonl (the inbox has no ack of its own), plus
             the explicit lane count the conductor already parses ("use N lanes", "turbo" past 6).
  kanban     durable builds, multi-stage work, anything with a gate. One card per compiled task, parents from
             the Hermes dry-run compiler, idempotency key = compiler key + node, so a re-run never duplicates.
Every dispatch writes contract["dispatch"] and an events.jsonl row: a dispatch nobody can trace is the
"lanes start but the ask falls through" failure.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from . import contract as K
from . import enforce

# model family (the graph node.model) -> kanban --model (and --provider when a row names one). Override with
# $AODL_MODEL_MAP (a JSON file of
# {"haiku": {"model": "...", "provider": "..."}}). A family with no row is passed through as the model name.
MODEL_MAP = {
    "opus": {"model": "claude-opus-5-5"},
    "sonnet": {"model": "claude-sonnet-5-5"},
    "haiku": {"model": "claude-haiku-5-5"},
    "fable": {"model": "claude-fable-5-2"},
}


def model_args(family: str | None) -> list[str]:
    if not family:
        return []
    table = dict(MODEL_MAP)
    try:
        table.update(json.loads(Path(os.environ["AODL_MODEL_MAP"]).read_text()))
    except (KeyError, OSError, ValueError):
        pass
    row = table.get(family) or {"model": family}
    out = ["--model", row["model"]]
    if row.get("provider"):
        out += ["--provider", row["provider"]]
    return out


def spawn_brief(c: dict, node: str, assignee: str) -> str:
    """What a manager card must do to spawn its runtime children inside the graph."""
    g = (c.get("topology") or {}).get("graph") or {}
    byid = {n["id"]: n for n in g.get("nodes", [])}
    kids = [byid[e["to"]] for e in g.get("edges", []) if e["from"] == node and e["type"] == "manages"
            and byid.get(e["to"], {}).get("spawn") == "runtime"]
    if not kids:
        return ""
    out = ["", "Spawn your children inside the AODL graph (the dispatcher refuses anything else):"]
    for k in kids:
        mark = enforce.marker(c["id"], c["revision"], k["id"])
        margs = " ".join(model_args(k.get("model")))
        out.append(f"- exactly {k['per_parent']} cards for node '{k['id']}' ({k.get('model') or 'any model'}): "
                   f"kanban_create with parents=[your task id], assignee={assignee}"
                   + (f", model/provider from `{margs}`" if margs else "")
                   + f", and this as the FIRST line of the body: {mark}")
        grand = [byid[e["to"]] for e in g.get("edges", []) if e["from"] == k["id"] and e["type"] == "manages"]
        for gk in grand:
            out.append(f"  each '{k['id']}' card spawns {gk['per_parent']} '{gk['id']}' cards the same way "
                       f"(first body line {enforce.marker(c['id'], c['revision'], gk['id'])}, "
                       f"{gk.get('model') or 'any model'}); put this paragraph in their bodies")
    out.append("No other child cards, models, counts or merges: they stay unclaimed and are logged as refusals.")
    return "\n".join(out)

COND = Path(os.environ.get("Z0LIVE_CONDUCTOR", str(Path.home() / ".local/share/z0live/conductor")))
CAP_NORMAL = 6  # conductor.py CAP["normal"]; past this it needs "turbo" (12)
LONG_LIVED = {"craid", "supervisor", "pipeline"}


def auto_target(c: dict) -> str:
    if c["pattern"] in LONG_LIVED or c["say"]["gates"]:
        return "kanban"
    return "conductor"


def _log(ev: str, **kw) -> None:
    K.STORE.mkdir(parents=True, exist_ok=True)
    with open(K.STORE / "events.jsonl", "a") as f:
        f.write(json.dumps({"t": time.time(), "ev": ev, **kw}) + "\n")


GENERIC = {"work", "synth"}  # roles whose split needs thinking: the conductor's planner does that, we set the shape


def conductor_text(c: dict) -> str:
    work = [ln for ln in c["lanes"] if ln["role"] != "gate"]
    n = len(work)
    goal = c.get("goal") or c["utterance"]
    mode = " turbo" if n > CAP_NORMAL else ""
    head = f"[aodl:{c['id']}] {goal.rstrip('. ')}."
    if all(ln["role"] in GENERIC for ln in work):
        # swarm / pipeline / lead+workers: dictate the SHAPE, let the conductor planner split the actual work
        # (dictated "part 1 of 4" briefs carry no task)
        shape = {"fanout": f"split it into {n - 1} independent parts, one lane each, plus 1 lane that merges "
                           "them and checks the merged result",
                 "pipeline": f"run it as {n} stages in order, each lane taking the previous stage's output",
                 "supervisor": f"1 lead lane that splits and merges, {n - 1} worker lanes",
                 "solo": "one lane that does it and proves it with real output"}.get(c["pattern"],
                                                                                      f"{n} lanes")
        acc = "; ".join(c.get("acceptance", [])[:2])
        return f"{head} use {n} lanes{mode}: {shape}. Done when: {acc}"[:3900]
    parts = [f"{head} use {n} lanes{mode}, exactly these, in this order:"]
    for i, ln in enumerate(work, 1):
        brief = re.sub(r"\s+", " ", ln["brief"].replace(goal, "").strip())[:260]
        parts.append(f"{i}) {ln['title']}: {brief or 'see goal'}")
    if c["say"]["taste"]:
        parts.append("Each variant lane ends with a rendered image/video path. Do not pick a winner; the user picks.")
    return " ".join(parts)[:3900]


def to_conductor(c: dict) -> dict:
    COND.mkdir(parents=True, exist_ok=True)
    text = conductor_text(c)
    line = json.dumps({"t": time.time(), "text": text, "aodl": {"id": c["id"], "rev": c["revision"]}}) + "\n"
    with open(COND / "inbox.jsonl", "a") as f:
        f.write(line)
    r = {"target": "conductor", "t": time.time(), "text": text, "ask": None, "conductor_running": _cond_alive()}
    c["dispatch"] = r
    c["status"] = "dispatched"
    for ln in c["lanes"]:
        if ln["role"] != "gate":
            ln["state"] = "queued"
    K.save(c)
    _log("dispatch.conductor", id=c["id"], rev=c["revision"])
    return r


def _cond_alive() -> bool:
    """The conductor logs to events.jsonl at least on every ask; a stale file means it may be down."""
    try:
        return time.time() - (COND / "events.jsonl").stat().st_mtime < 6 * 3600
    except OSError:
        return False


def _hermes() -> str:
    return shutil.which("hermes") or str(Path.home() / ".local/bin/hermes")


def to_kanban(c: dict, assignee: str = "default", dry: bool = False) -> dict:
    plan = c.get("plan")
    if not plan:
        raise ValueError("contract has no compiled plan (AODL check failed): " + "; ".join(c.get("issues", [])))
    by_node = {ln["node"]: ln for ln in c["lanes"]}
    nodes = {n["id"]: n for n in c["aodl"]["intentGraph"]["nodes"]}
    gnodes = {n["id"]: n for n in ((c.get("topology") or {}).get("graph") or {}).get("nodes", [])}
    created: dict[str, str] = {}  # compiler task id -> real card id
    tasks = _with_review_parents(plan["tasks"], c["aodl"]["intentGraph"].get("edges", []))
    order = _topo(tasks)
    cards = []
    for t in order:
        node = nodes[t["node"]]
        if node["kind"] in ("humanGate", "memory", "tool"):
            continue  # the user's say goes to TV/phone; memory/tool are inputs, not cards
        gn = gnodes.get(t["node"], {})
        if gn.get("spawn") == "runtime":
            continue  # a parent agent spawns these at run time, inside the graph (spawn_brief); never pre-created
        ln = by_node.get(t["node"], {})
        title = f"[aodl {c['id']}] {ln.get('title') or t['node']}"
        body = (f"AODL contract {c['id']} rev {c['revision']} ({c['pattern_name']}).\n"
                f"The user's words: {c['utterance']}\n\n{ln.get('brief') or 'Do this step and prove it.'}\n\n"
                f"Done when:\n- " + "\n- ".join(c["acceptance"]) +
                f"\n\nContract: {K._path(c['id'])}\n{enforce.marker(c['id'], c['revision'], t['node'])}"
                + spawn_brief(c, t["node"], assignee))
        if node["kind"] == "verifier":
            body += "\n\nYou are the checker: verify against real output; do not approve merges/deploys (the user's gate)."
        parents = [created[p] for p in t["parents"] if p in created]
        args = [_hermes(), "kanban", "create", title, "--body", body, "--assignee", assignee,
                "--idempotency-key", f"{plan['idempotencyKey'][:24]}:{t['node']}", "--json"]
        for p in parents:
            args += ["--parent", p]
        args += model_args(gn.get("model"))
        if dry:
            cards.append({"node": t["node"], "title": title, "parents": parents, "body": body, "args": args})
            created[t["id"]] = f"dry-{t['node']}"
            continue
        out = subprocess.run(args, capture_output=True, text=True, timeout=60)
        if out.returncode != 0:
            raise RuntimeError(f"kanban create failed for {t['node']}: {out.stderr.strip()[:300]}")
        try:
            cid = json.loads(out.stdout).get("id")
        except ValueError:
            m = re.search(r"\bt_[0-9a-f]{6,}\b", out.stdout)
            cid = m.group(0) if m else None
        if not cid:
            raise RuntimeError(f"kanban create gave no id for {t['node']}: {out.stdout[:200]}")
        created[t["id"]] = cid
        cards.append({"node": t["node"], "card": cid, "title": title, "parents": parents})
        if t["node"] in by_node:
            by_node[t["node"]]["card"] = cid
            by_node[t["node"]]["state"] = "queued"
    r = {"target": "kanban", "t": time.time(), "cards": cards, "dry": dry}
    if not dry:
        c["dispatch"] = r
        c["status"] = "dispatched"
        K.save(c)
        _log("dispatch.kanban", id=c["id"], cards=[x.get("card") for x in cards])
    return r


def _with_review_parents(tasks: list[dict], edges: list[dict]) -> list[dict]:
    """Kanban needs a checker to wait for what it checks. The compiler records that as
    reviewChildren on the checked task (and the intent graph as verification edges), not as
    the checker's parents, so fold both into parents (by compiler task id, matched by node)."""
    by_node = {t["node"]: t["id"] for t in tasks}
    extra: dict[str, list[str]] = {t["id"]: [] for t in tasks}
    for t in tasks:
        for child in t.get("reviewChildren") or []:
            if child in extra:
                extra[child].append(t["id"])
    for e in edges:
        if e.get("relation") == "verification" and e.get("from") in by_node and e.get("to") in by_node:
            extra[by_node[e["to"]]].append(by_node[e["from"]])
    out = []
    for t in tasks:
        ps = list(t["parents"])
        for p in extra[t["id"]]:
            if p not in ps and p != t["id"]:
                ps.append(p)
        out.append({**t, "parents": ps})
    return out


def _topo(tasks: list[dict]) -> list[dict]:
    ids = {t["id"]: t for t in tasks}
    seen, out = set(), []

    def visit(t):
        if t["id"] in seen:
            return
        seen.add(t["id"])
        for p in t["parents"]:
            if p in ids:
                visit(ids[p])
        out.append(t)

    for t in tasks:
        visit(t)
    return out


def sync(c: dict) -> dict:
    """Bind the conductor ask id and refresh lane states. Cheap: tail of events.jsonl + state.json."""
    d = c.get("dispatch") or {}
    # cancelled is final: finished lanes must not reopen it as "awaiting-operator" (a short "A" would bind to it)
    if d.get("target") != "conductor" or c.get("status") == "cancelled":
        return c
    tag = f"[aodl:{c['id']}]"
    if not d.get("ask"):
        try:
            with open(COND / "events.jsonl", "rb") as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - 400_000))
                for raw in f.read().splitlines():
                    if tag.encode() in raw and b'"ask.received"' in raw:
                        d["ask"] = json.loads(raw).get("ask")
        except (OSError, ValueError):
            pass
    if d.get("ask"):
        try:
            s = json.loads((COND / "state.json").read_text())
            a = next((x for x in s.get("asks", []) if x.get("id") == d["ask"]), None)
        except (OSError, ValueError):
            a = None
        if a:
            work = [ln for ln in c["lanes"] if ln["role"] != "gate"]
            for ln, cl in zip(work, a.get("lanes", [])):
                ln["state"] = cl.get("state")
                if cl.get("card"):
                    ln["result"] = cl["card"]
            states = [ln.get("state") for ln in work]
            if states and all(s in ("done", "failed", "stopped") for s in states):
                c["status"] = "awaiting-operator" if c["say"]["taste"] or c["say"]["gates"] else "delivered"
            elif any(s == "running" for s in states):
                c["status"] = "running"
    c["dispatch"] = d
    K.save(c)
    return c
