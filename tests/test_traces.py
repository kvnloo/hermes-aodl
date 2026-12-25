"""Ledger importers: every record passes AODL's own check, and unknown arms or counts stay visible."""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
AODL = Path(os.environ.get("AODL_ROOT") or Path.home() / "aodl")
if not (AODL / "aodl_contract" / "run_record.py").exists():
    print(f"SKIP: {AODL} has no run_record contract yet")
    sys.exit(0)
sys.path.insert(0, str(AODL))

from aodl_contract import validate_run_record  # noqa: E402
from aodl_flow import traces  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="aodl-traces-test-"))


def put(name, text):
    (TMP / name).write_text(text, encoding="utf-8")
    return TMP / name


def checked(records):
    records = list(records)
    for r in records:
        assert not validate_run_record(r), validate_run_record(r)
    return records


def esc(arm, **kw):
    return json.dumps({"exp_id": "e-" + arm, "arm_id": arm, "lane_slug": "lane", "task_id": "t1", "split": "val",
                       "passed": 1, "oracle_kind": "hidden", "measured_usd": 0.01, "measured_wall_sec": 2,
                       "n_model_calls": 1, "raw_answer": "SECRET", **kw})


def arena(policy, **kw):
    return json.dumps({"run_id": "r-" + policy[:9], "policy_id": policy, "task_id": "q1", "benchmark": "b",
                       "verified_pass": True, "total_usd": 0.0, "total_wall_ms": 1500.0, "frontier_tokens": 0,
                       "slm_tokens": 0, "oracle_kind": "exact", "final_answer": "SECRET", **kw})


def test_escalation():
    rows = [esc(a) for a in [*traces.ESCALATION_ARMS, *sorted(traces.ESCALATION_SKIP)]]
    rows.append(esc("A0_haiku_solo", api_failed=1, passed=0, n_model_calls=None))
    out = checked(traces.from_escalation(put("e.jsonl", "\n".join(rows)), "ref"))
    assert len(out) == len(traces.ESCALATION_ARMS) + 1
    assert "SECRET" not in json.dumps(out)
    assert out[-1]["outcome"]["valid"] is False and out[-1]["outcome"]["passed"] is None
    assert out[-1]["cost"]["modelCalls"] is None


def test_unknown_arm_raises():
    for make, text in ((traces.from_escalation, esc("A9_new")), (traces.from_arena, arena("Mystery[solver=m]"))):
        try:
            list(make(put("u.jsonl", text), "ref"))
        except traces.UnknownPattern:
            continue
        raise AssertionError(f"{make.__name__} accepted an unknown arm")


def test_arena_zero_is_unknown():
    rows = [arena("FrontierSolo[solver=big]", frontier_tokens=9, total_usd=0.2), arena("TinySolo[proposer=small]"),
            arena("BottomUpP1Cascade[proposer=small,diffprobe=1,escalate=big]", frontier_tokens=9)]
    solo, vote, cascade = checked(traces.from_arena(put("a.jsonl", "\n".join(rows)), "ref"))
    assert (solo["pattern"]["id"], solo["cost"]["tokens"], solo["cost"]["usd"]) == ("solo", 9, 0.2)
    assert (vote["pattern"]["id"], vote["cost"]["tokens"], vote["cost"]["usd"]) == ("vote", None, None)
    assert (vote["pattern"]["agents"], vote["pattern"]["teams"]) == (8, 8)
    assert cascade["models"] == ["small", "big"] and cascade["cost"]["tokens"] is None


def test_arena_settings_are_not_models():
    row = arena("TopDownFrontierOffload[planner=big,offload=small,finalizer=big,v=2]")
    (r,) = checked(traces.from_arena(put("v.jsonl", row), "ref"))
    assert r["pattern"]["id"] == "plan-then-offload-v2"
    assert r["models"] == ["big", "small"] and r["pattern"]["agents"] == 2
    try:  # the same answers repriced are not new runs
        list(traces.from_arena(put("c.jsonl", arena("ThreeTierCascade[proposer=a,mid=b,escalate=c,cost=x]")), "ref"))
    except traces.UnknownPattern:
        return
    raise AssertionError("accepted an unknown policy key")


def test_table():
    row = ["r1", "consensus", "4", "4", "none", "suite", "dev", "", "small", "true", "", "51.6", "maximize", "exact match",
           "", "", "100", "", "metrics", "0" * 64]
    text = ",".join(traces.TABLE_COLUMNS) + "\n" + ",".join(row) + "\n"
    (r,) = checked(traces.from_table(put("t.csv", text), "ref"))
    assert r["cost"] == {"usd": None, "wallSeconds": None, "tokens": 100, "modelCalls": None}
    assert r["outcome"]["passed"] is None and r["task"]["split"] is None
    try:
        list(traces.from_table(put("t2.csv", text.replace("agents", "size", 1)), "ref"))
    except ValueError:
        return
    raise AssertionError("accepted a table with the wrong columns")


def test_summary_needs_every_cost():
    rows = [arena("BottomUpP1Cascade[proposer=small,escalate=big]", total_usd=c) for c in (0.0, 0.2)]
    (line,) = traces.summarise(checked(traces.from_arena(put("m.jsonl", "\n".join(rows)), "ref")))
    assert line["meanUsd"] is None and line["usdRuns"] == 1 and line["runs"] == 2
    head = "model,task,arm,team_size,score,input_tokens,cache_read_tokens,output_tokens\n"
    scored = traces.from_teams_csv(put("m.csv", head + "m,a,solo,1,50,1,1,1\nm,b,solo,1,70,1,1,1\n"), "ref")
    assert [x["meanScore"] for x in traces.summarise(checked(scored))] == [50.0, 70.0]


def test_teams_csv():
    head = "model,task,arm,team_size,score,input_tokens,cache_read_tokens,output_tokens\n"
    body = "m,graph,solo,1,50,1,2,3\nm,graph,forum,10,79,,,\nm,graph,orch,10,,1,1,1\n"
    solo, team, blank = checked(traces.from_teams_csv(put("s.csv", head + body), "ref"))
    assert solo["cost"]["tokens"] == 6 and team["cost"]["tokens"] is None
    assert team["pattern"] == {"id": "shared-board-team", "agents": 10, "teams": 1, "coordination": "shared-board"}
    assert blank["outcome"]["valid"] is False


def test_edgebench():
    rep = {"task_id": "vliw", "submission_id": "s1", "score": 147734.0, "valid": True, "summary": "cycles; lower is better"}
    (r,) = checked(traces.from_edgebench(put("r.json", json.dumps(rep)), "ref", models=["m"]))
    assert r["outcome"]["direction"] == "minimize"
    rep["summary"] = ""
    try:
        list(traces.from_edgebench(put("r2.json", json.dumps(rep)), "ref"))
    except ValueError:
        pass
    else:
        raise AssertionError("guessed a score direction")
    rep.update(valid=False, score=None)
    checked(traces.from_edgebench(put("r3.json", json.dumps(rep)), "ref"))


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
