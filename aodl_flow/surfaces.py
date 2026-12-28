"""Put a contract where the user looks: TV (z0live-tv live-call view) and phone (Ripple review manifest + Dash fast
control). Same contract id, revision and candidate keys on both, so a voice "B" and a tap on B mean one thing.

TV:    write conductor/now.json {seq, view:"ephemeral", args:{}, t, until, title} the way the z0live conductor
       does; seq is wall-clock ms, a different number space from the conductor's counter, and the z0live-tv
       clients only test seq != last, so neither side can mask the other.
       Only pushed when a TV server answers on tv_base.
Phone: Ripple visual-review manifest {session_id,title,built,cards:[{id,title,question,candidates:[...]}]}
       (ripple web/app.ts:18-52) and a Dash/libfx fast control {id,kind:"candidates",prompt,candidates}
       (ripple src/fast-controls/schema.ts:11-46). Exported to the contract folder; live publish needs the
       Ripple server / Dash bridge running.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from pathlib import Path
from urllib.request import urlopen

from . import contract as K

COND = Path(os.environ.get("Z0LIVE_CONDUCTOR", str(Path.home() / ".local/share/z0live/conductor")))
ARTS = Path(os.environ.get("Z0LIVE_TV_ARTIFACTS", str(Path.home() / ".local/share/z0live/tv-artifacts")))
TV_BASE = os.environ.get("Z0LIVE_TV_BASE", "http://127.0.0.1:8793")
KEYS = "ABCDEFGH"


# rounds land as <root>/aodl-dream-<id>/r<rev>/*.png; point z0live-tv's Z0LIVE_DREAM_ROOTS at the same root
DREAM_ROOT = Path(os.environ.get("AODL_DREAM_ROOT", str(K.STORE / "dreams")))


def tv_up(base: str = TV_BASE) -> bool:
    try:
        with urlopen(f"{base}/api/view?name=ephemeral", timeout=3) as r:
            return json.loads(r.read()).get("view") == "ephemeral"
    except Exception:
        return False


def show_tv(c: dict, ttl: int = 900, base: str = TV_BASE, force: bool = False) -> dict:
    """While the user talks the TV shows the live-call `ephemeral` view (z0live-tv views/ephemeral.py): lanes as cards,
    the contract's AODL topology glyph (orchestration card) and the round's lettered variants (dream card).
    A conductor push of `ephemeral` arms it once (serve.py show_of), as OK on the remote would."""
    if not force and not tv_up(base):
        return {"shown": False, "why": "TV server not answering; nothing pushed"}
    now = time.time()
    obj = {"seq": int(now * 1000), "view": "ephemeral", "args": {}, "t": now, "until": now + ttl,
           "title": (c.get("goal") or c["utterance"])[:70]}
    COND.mkdir(parents=True, exist_ok=True)
    tmp = COND / "now.json.aodl-tmp"
    tmp.write_text(json.dumps(obj))
    tmp.replace(COND / "now.json")
    K._log_event("surface.tv", id=c["id"], rev=c["revision"])
    return {"shown": True, "seq": obj["seq"], "until": obj["until"]}


def publish_candidates(c: dict, files: list[str], labels: list[str] | None = None) -> list[dict]:
    """Copy rendered variants into tv-artifacts/aodl-<id>/r<rev>/ (the only place /api/img serves) and record them."""
    rev = c.get("revision", 0)
    rel_dir = f"aodl-{c['id']}/r{rev}"
    d = ARTS / rel_dir
    d.mkdir(parents=True, exist_ok=True)
    out = []
    for i, f in enumerate(files):
        if len(out) >= len(KEYS):
            break
        src = Path(f).expanduser()
        if not src.is_file():
            continue
        key = KEYS[len(out)]
        dst = d / f"{key}{src.suffix.lower()}"
        shutil.copyfile(src, dst)
        out.append({"key": key, "label": (labels[i] if labels and i < len(labels) else src.stem)[:80],
                    "img": f"/api/img?path={rel_dir}/{dst.name}", "file": str(dst),
                    "sha256": hashlib.sha256(dst.read_bytes()).hexdigest(), "rev": rev})
    # the ephemeral dream card reads the newest '*dream*'/<round>/*.png under the dream root (views/ephctx.py dream())
    dd = DREAM_ROOT / f"aodl-dream-{c['id']}" / f"r{rev}"
    dd.mkdir(parents=True, exist_ok=True)
    for x in out:
        shutil.copyfile(x["file"], dd / Path(x["file"]).name)
    c["candidates"] = out
    c["dream_dir"] = str(dd)
    K.save(c)
    return out


def phone_payloads(c: dict) -> dict:
    """Ripple manifest + Dash fast control for the current round; written next to the contract."""
    cands = c.get("candidates") or []
    q = ("Which one? Say or tap a letter; add what to change." if c["say"]["taste"]
         else "Approve?" if c["say"]["gates"] else "Result")
    manifest = {"session_id": f"aodl-{c['id']}-r{c.get('revision', 0)}", "title": c.get("goal") or c["utterance"],
                "built": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "cards": [{"id": c["id"], "title": c["pattern_name"], "question": q, "note": c["why"],
                           "candidates": [{"id": f"{c['id']}:{x['key']}", "key": x["key"], "label": x["label"],
                                           "title": x["label"], "image": x["file"], "w": 0, "h": 0,
                                           "source": {"path": x["file"], "sha256": x["sha256"],
                                                      "mtime": int(time.time()), "round": x["rev"]},
                                           "aliases": [x["key"].lower()], "mask": None} for x in cands]}]}
    control = {"id": f"aodl.{c['id']}.r{c.get('revision', 0)}", "kind": "candidates" if cands else "confirm",
               "prompt": q, "candidates": [{"id": f"{c['id']}:{x['key']}", "label": f"{x['key']} \u00b7 {x['label']}",
                                            "artifactVersion": f"r{x['rev']}"} for x in cands][:8]}
    d = K.STORE / "phone" / c["id"]
    d.mkdir(parents=True, exist_ok=True)
    (d / "manifest.json").write_text(json.dumps(manifest, indent=1))
    (d / "control.json").write_text(json.dumps(control, indent=1))
    return {"manifest": str(d / "manifest.json"), "control": str(d / "control.json"), "candidates": len(cands)}
