"""Manual false-positive sweep for the number lock (not part of the suite: reads the live kanban DB read-only).

Checks every kanban card and comment from the 24 h before --until against Kevin's 11-28 number messages and lists
what would have been blocked. On 11-28 the only true hits are the t_253da1d1 99% plan and texts that quote it.

Run: python3 -I tests/fp_sweep.py [--until EPOCH]
"""
import argparse
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

os.environ["AODL_FLOW_STATE"] = tempfile.mkdtemp()
os.environ["AODL_FLOW_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aodl_flow import numlock as N, verbatim as V  # noqa: E402

KEVIN = ["i don't want to stop taking advantage of this we should be maximizing it to improve haiku & sonnet. for now "
         "tho let's just get to a 100% on veeman961 & I'll use my reset. for the other 2 accounts let's try to squeeze "
         "max usage using sonnet & haiku w/ fable advisor. don't default to Fable wtf, i just want you to USE IT "
         "EFFECTIVELY by spawning agents", "no get to 100% wtf just listen to me",
         "use one hundred percent of my fable usage"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--until", type=int, default=1795918613)
    a = ap.parse_args()
    for k in KEVIN:
        V.remember("sweep", k)
    db = sqlite3.connect("file:" + os.path.expanduser("~/.hermes/kanban.db") + "?mode=ro", uri=True)
    lo = a.until - 86400
    rows = [("comment", r[0], r[1] or "") for r in db.execute(
        "select task_id, body from task_comments where created_at between ? and ?", (lo, a.until))]
    rows += [("card", r[0], (r[1] or "") + "\n" + (r[2] or "")) for r in db.execute(
        "select id, title, body from tasks where created_at between ? and ?", (lo, a.until))]
    hits = [(k, t, N.check("kanban_comment", {"body": x}, "sweep")) for k, t, x in rows]
    hits = [(k, t, d["message"][:200]) for k, t, d in hits if d]
    print(f"checked {len(rows)} real texts; would block {len(hits)}")
    for h in hits:
        print(" ", h)


if __name__ == "__main__":
    main()
