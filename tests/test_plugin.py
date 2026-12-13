"""register(ctx) with a fake Hermes context: every tool, the hook and /aodl, against temp conductor/artifact dirs
(never the live ones) and a dead TV port.

Run: python3 tests/test_plugin.py
"""
import base64
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


class Ctx:
    def __init__(self):
        self.tools, self.hooks, self.commands = {}, {}, {}

    def get_config(self, key, default=None):
        return {"tv_base": "http://127.0.0.1:9"}.get(key, default)

    def register_tool(self, name, toolset, schema, handler, check_fn=None, **kw):
        assert schema["name"] == name, name
        self.tools[name] = (handler, check_fn)

    def register_hook(self, name, cb, **kw):
        self.hooks[name] = cb

    def register_command(self, name, handler, **kw):
        self.commands[name] = handler


def load():
    spec = importlib.util.spec_from_file_location("hermes_aodl_plugin", ROOT / "__init__.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    ctx = Ctx()
    mod.register(ctx)
    return ctx


def call(ctx, name, **args):
    out = json.loads(ctx.tools[name][0](args))
    assert "error" not in out, (name, out)
    return out


def main():
    # Scoped scratch: removed on exit whether the assertions pass or fail.
    with tempfile.TemporaryDirectory(prefix="aodl-plugin-test-") as tmp:
        TMP = Path(tmp)
        os.environ.update({"AODL_FLOW_HOME": str(TMP / "store"), "AODL_FLOW_STATE": str(TMP / "state"),
                           "AODL_ROUTING_LIVE": str(TMP / "live.json"), "Z0LIVE_CONDUCTOR": str(TMP / "cond"),
                           "Z0LIVE_TV_ARTIFACTS": str(TMP / "arts"), "Z0LIVE_TV_BASE": "http://127.0.0.1:9",
                           "AODL_DREAM_ROOT": str(TMP / "dreamroot")})
        os.environ.pop("Z0LIVE_LANE_WORKER", None)
        smoke(TMP)


def smoke(TMP: Path):
    ctx = load()
    assert set(ctx.tools) == {"aodl_run", "aodl_plan", "aodl_status", "aodl_feedback", "aodl_candidates",
                              "aodl_patterns", "aodl_routes", "aodl_workflows"}, ctx.tools
    rts = call(ctx, "aodl_routes")
    assert any(r["name"] == "review" for r in rts["routes"]), rts
    assert any(r["name"] == "ask-fable" and r.get("ask_locked") for r in rts["routes"]), rts
    wf = json.loads(ctx.tools["aodl_workflows"][0]({"query": "dream loop this hero shot"}))
    assert wf["match"] and wf["match"]["id"] == "dream-loop" and wf["match"]["owner"] == "director", wf
    assert "pre_llm_call" in ctx.hooks and "aodl" in ctx.commands

    pats = call(ctx, "aodl_patterns")["patterns"]
    assert len(pats) == 14 and any(p["id"] == "mesh" and not p["runs_in_hermes"] for p in pats)
    assert any(p["id"] == "tier_tree" and p["runs_in_hermes"] for p in pats)
    assert all(any(p["id"] == pid and p["runs_in_hermes"] for p in pats) for pid in ("council", "cross_review", "hill_climb"))

    # target='delegate' compiles wave-ordered delegate_task routes and writes ask-* hard-lock grants
    dr = call(ctx, "aodl_run", text="run a council with Astra and Opus + Fable advisor", target="delegate")
    assert dr["valid"] and dr["pattern"] == "council" and dr["dispatch"]["target"] == "delegate", dr
    assert dr["dispatch"]["grant"] and "ask-astra" in dr["dispatch"]["grant"]["routes"], dr["dispatch"]

    p = call(ctx, "aodl_plan", text="swarm of 4 on auditing dead code across the repos")
    assert p["pattern"] == "fanout" and p["agents"] == 4 and p["valid"] and p["target_if_run"] == "conductor"

    # run -> conductor inbox line with the contract tag and the explicit lane count
    r = call(ctx, "aodl_run", text="dream loop the TV home view, I wanna pick")
    assert r["dispatch"]["target"] == "conductor", r
    assert r["tv"]["shown"] is False  # dead TV port -> refuses to push, says why
    inbox = (TMP / "cond" / "inbox.jsonl").read_text().splitlines()
    line = json.loads(inbox[-1])
    assert line["text"].startswith(f"[aodl:{r['id']}]") and "use 3 lanes" in line["text"], line["text"]
    assert line["aodl"]["id"] == r["id"]

    # the conductor picks it up: fake its ask.received + state.json, then status syncs lane states
    cond = TMP / "cond"
    (cond / "events.jsonl").write_text(json.dumps({"t": 1, "ev": "ask.received", "ask": "999-001", "source": "typed",
                                                   "text": line["text"]}) + "\n")
    (cond / "state.json").write_text(json.dumps({"asks": [{"id": "999-001", "lanes": [
        {"state": "done", "card": "v1"}, {"state": "done", "card": "v2"}, {"state": "done", "card": "crit"}]}]}))
    st = call(ctx, "aodl_status", id=r["id"])["contracts"][0]
    assert st["dispatch"]["ask"] == "999-001" and st["status"] == "awaiting-operator", st

    # variants -> TV-servable copies + phone payloads
    files = []
    for k in "xy":
        f = TMP / f"{k}.png"
        f.write_bytes(PNG)
        files.append(str(f))
    cd = call(ctx, "aodl_candidates", id=r["id"], files=files, labels=["calm", "dense"])
    assert [c["key"] for c in cd["candidates"]] == ["A", "B"]
    assert cd["candidates"][0]["img"].startswith(f"/api/img?path=aodl-{r['id']}/r0/")
    dd = TMP / "dreamroot" / f"aodl-dream-{r['id']}" / "r0"   # where the ephemeral dream card looks
    assert sorted(p.name for p in dd.iterdir()) == ["A.png", "B.png"], list(dd.iterdir())
    man = json.loads(Path(cd["phone"]["manifest"]).read_text())
    assert man["cards"][0]["candidates"][1]["key"] == "B"

    # hook injects nothing, even for pick-like / agent-naming messages while a contract waits (pull-based)
    for msg in ("B but warmer", "spin up 6 agents on the flaky tests", "what's the weather", ""):
        assert ctx.hooks["pre_llm_call"](session_id="s", user_message=msg) is None, msg

    # stale pick refused; current pick -> rev 1, next round dispatched, taste memory written
    stale = call(ctx, "aodl_feedback", text="A", rev=5)
    assert stale["ok"] is False
    fb = call(ctx, "aodl_feedback", text="B but warmer and less text")
    assert fb["ok"] and fb["interpreted"]["picks"] == ["B"] and fb["revision"] == 1, fb
    assert "keep B" in fb["next_round"] and "warmer" in fb["next_round"]
    assert fb["dispatch"]["target"] == "conductor"
    taste = (TMP / "store" / "taste.jsonl").read_text().splitlines()
    assert json.loads(taste[-1])["picked"] == ["B"]
    # the next taste contract in the same domain carries the user's history into the variant briefs
    nxt = call(ctx, "aodl_plan", text="dream loop the dash home view")
    full = json.loads((TMP / "store" / "contracts" / f"{nxt['id']}.json").read_text())
    assert "warmer" in full["lanes"][0]["brief"], full["lanes"][0]["brief"]

    acc = call(ctx, "aodl_feedback", id=r["id"], text="ship it", continue_=None) if False else None  # noqa
    acc = json.loads(ctx.tools["aodl_feedback"][0]({"id": r["id"], "text": "ship it"}))
    assert acc["status"] == "accepted", acc

    # durable work with a gate -> kanban (dry here: no real cards)
    sys.path.insert(0, str(ROOT))
    from aodl_flow import contract as K, dispatch  # noqa: E402
    c = K.build("craid the voice latency problem then deploy it")
    assert dispatch.auto_target(c) == "kanban" and "deploy" in c["say"]["gates"]
    dry = dispatch.to_kanban(c, dry=True)
    titles = [x["title"] for x in dry["cards"]]
    assert titles and not any("The user" in t for t in titles), titles  # the user's gate is never a card
    assert any(x["parents"] for x in dry["cards"]), dry

    # lanes must not start swarms
    os.environ["Z0LIVE_LANE_WORKER"] = "1"
    assert ctx.tools["aodl_run"][1]() is False
    os.environ.pop("Z0LIVE_LANE_WORKER")

    out = ctx.commands["aodl"]("plan best of 2 on the readme intro")
    assert "Best of N x2" in out and "not started" in out, out
    print("ok plugin:", len(ctx.tools), "tools, hook, /aodl; tmp", TMP)


if __name__ == "__main__":
    main()
