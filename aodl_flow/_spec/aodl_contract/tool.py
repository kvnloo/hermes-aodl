"""aodl: choose how to run a hard problem, write the plan down, record what happened, see what is stuck.

  aodl patterns [METHOD] [--suite S]    the methods, when each fits or fails, and what past runs measured
  aodl plan "GOAL" --method M --why W --check C    save a validated plan
  aodl start ID                         say that work began
  aodl record ID --passed|--failed|--score N    write down what the check returned
  aodl change ID --bottleneck B --what W [--to M]    change the plan after a plateau
  aodl brief ID --question Q --help-wanted H    write a problem brief for a person
  aodl close ID --as done|failed|abandoned    finish, and keep the result for next time
  aodl status [ID]                      what is running, stuck or never started, and the next move
  aodl check ID|FILE                    validate a plan or any AODL document

It runs no agents. Exit codes: 0 fine, 1 invalid document, 2 bad request, 3 something needs attention.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

from . import plans as P
from .validator import validate


def _arm(r: dict) -> str:
    name = r["pattern"] + (f" x{r['agents']}" if r["agents"] > 1 else "")
    if r["value"] is None:
        return f"{name}: all {r['n']} runs invalid"
    value = f"{r['value']:.0%}" if r["kind"] == "passed" else f"{r['value']:.4g}"
    return f"{name} {value} (n={r['n']}" + (f", {r['tokens']:,.0f} tokens)" if r["tokens"] else ")")


def _title(g: dict) -> str:
    return "/".join(x for x in (g["suite"], g["split"], g["task"]) if x)


def _results(records: list[dict], method: str | None, suite: str | None) -> list[str]:
    groups = [g for g in P.results_by_suite(records) if len(g["arms"]) > 1]
    if suite:
        groups = [g for g in groups if g["suite"] == suite]
    if method:
        groups = [g for g in groups if any(P.ALIAS.get(r["pattern"]) == method for r in g["arms"])]
    out = []
    for g in groups:
        arms = g["arms"]
        if method or suite:
            low = any(r["kind"] == "minimize" for r in arms)
            out.append(f"{_title(g)}" + (" (lower is better)" if low else ""))
            out += [f"    {_arm(r)}  [{r['models']}]" for r in arms]
        else:
            if arms[0]["value"] == arms[-1]["value"]:
                out.append(f"  {_title(g)}: all {len(arms)} arms tied, {_arm(arms[0])}")
                continue
            # the fair rival is one agent on the same model; a different model would be a different question
            alone = [r for r in arms if P.ALIAS.get(r["pattern"]) == "solo"]
            solo = next((r for r in alone if r["models"] in arms[0]["models"].split("+")), None) or next(iter(alone), None)
            picks = [("best", arms[0])] + ([("one agent", solo)] if solo and solo is not arms[0] else [])
            if arms[-1] not in (arms[0], solo):
                picks.append(("worst", arms[-1]))
            out.append(f"  {_title(g)}: " + "; ".join(f"{k}: {_arm(r)} [{r['models']}]" for k, r in picks))
    return out


def _bad_lines(bad: list[str]) -> list[str]:
    more = [f"BAD RECORD   and {len(bad) - 5} more"] if len(bad) > 5 else []
    return [f"BAD RECORD   {b}" for b in bad[:5]] + more


def guide_text(method: str | None = None, suite: str | None = None) -> tuple[str, int]:
    """What `aodl patterns` prints, and its exit code."""
    records, bad = P.read_records()
    m, out, ident = P.METHODS, _bad_lines(bad), None
    if method:
        ident = P.ALIAS.get(method)
        if ident is None:
            raise P.PlanError(f"unknown method {method!r}. Pick one of: {', '.join(P.BY_ID)}")
    everything = not (ident or suite)
    if everything:
        out += ["Ask these first:", *(f"  {n}. {q}" for n, q in enumerate(m["questions"], 1)), "", "Methods:"]
    for x in [P.BY_ID[ident]] if ident else m["methods"] if everything else []:
        out += [f"{x['id']} (usually {x['agents']} agent{'s' if x['agents'] > 1 else ''}): {x['what']}",
                f"    fits:  {x['fits']}", f"    fails: {x['fails']}", *(f"    seen:  {e}" for e in x["evidence"])]
    if everything:
        s = m["size"]
        out += ["", "How many agents:", f"  {s['rule']}", f"  {s['law']}", f"  Best number of relays: {s['best_k']}",
                f"  {s['limits']}", "  Sources: " + "  ".join(s["sources"]),
                "", "When attempts stop improving, name the bottleneck and change the plan:",
                *(f"  {k}: {v}" for k, v in m["bottlenecks"].items())]
    lines, where = _results(records, ident, suite), P.home() / "records"
    if lines:
        out += ["", f"Measured here before ({len(records):,} runs in {where}). Compare only inside one line or block:", *lines]
        if everything:
            out.append("  Every arm: aodl patterns METHOD, or aodl patterns --suite SUITE")
    else:
        out += ["", f"No past runs to compare{'' if everything else ' for this'} in {where}."]
    return "\n".join(out), 3 if bad else 0


def patterns(a: argparse.Namespace) -> int:
    if a.json:
        records, bad = P.read_records()
        print(json.dumps({**P.METHODS, "results": P.results_by_suite(records), "badRecords": bad}, ensure_ascii=False))
        return 3 if bad else 0
    text, code = guide_text(a.method, a.suite)
    print(text)
    return code


def _show(plan: dict) -> int:
    name, why, move = P.state(plan)
    print(f"{plan['id']}: {name}. {why}")
    if move:
        print(f"next: {move}")
    return 3 if name in P.ATTENTION else 0


def plan(a: argparse.Namespace) -> int:
    if not a.method:
        raise P.PlanError("choose --method yourself after reading `aodl patterns`. Nothing is guessed from keywords")
    made = P.new_plan(a.goal, a.method, a.why, a.check, a.checked_by, a.worker, a.agents, a.patience, a.better,
                      a.min_gain, a.start_within, a.silent_after, a.parent, a.suite, a.model)
    print(f"{made['id']}: valid plan, {made['pattern']} with {made['agents']} agent(s), checked by {made['checked_by']}")
    print(f"saved in {P.path_of(made['id'])}")
    print(f"next: aodl start {made['id']}, do the work, then aodl record {made['id']} with what the check returned")
    return 0


def start(a: argparse.Namespace) -> int:
    return _show(P.start(a.id, a.by, a.pid))


def record(a: argparse.Namespace) -> int:
    return _show(P.record(a.id, a.passed, a.score, a.note, a.tokens, a.broken))


def change(a: argparse.Namespace) -> int:
    made = P.change(a.id, a.bottleneck, a.to, a.what, a.agents)
    print(f"{a.bottleneck}: {P.METHODS['bottlenecks'][a.bottleneck]}")
    return _show(made)


def brief(a: argparse.Namespace) -> int:
    _, out = P.brief(a.id, a.question, a.help_wanted)
    print(out.read_text(encoding="utf-8"))
    print(f"saved in {out}. Nothing was sent: give it to the person")
    return 0


def close(a: argparse.Namespace) -> int:
    if bool(a.id) == a.stale:
        raise P.PlanError("give one plan id, or --stale with --before YYYY-MM-DD")
    if a.id:
        made = P.close(a.id, a.outcome, a.note)
        print(f"{made['id']}: closed as {made['status']}")
        return 0
    if not a.before or a.outcome != "abandoned":
        raise P.PlanError("--stale needs --before YYYY-MM-DD and --as abandoned")
    try:
        limit = time.mktime(time.strptime(a.before, "%Y-%m-%d"))
    except ValueError:
        raise P.PlanError("--before must look like 2027-01-31") from None
    ids = [r["id"] for r in P.overview() if r["state"] in P.STALE and r["created"] < limit]
    for i in ids:
        P.close(i, "abandoned", a.note)
    print(f"closed {len(ids)} plans from before {a.before} that nobody is working on")
    return 0


def _line(r: dict) -> str:
    goal = " ".join(r["goal"].split())
    goal = goal if len(goal) <= 70 else goal[:69] + "…"
    head = f"{r['state']:<12} {r['id']}" + (f"  part of {r['parent']}" if r["parent"] else "")
    return "\n".join(x for x in (head, f"             {goal}" if goal else "", f"             why:  {r['why']}" if r["why"] else "",
                                 f"             next: {r['next']}" if r["next"] else "") if x)


def status_text(show_all: bool = False) -> tuple[str, int]:
    """What `aodl status` prints, and its exit code."""
    rows = P.overview()
    _, bad = P.read_records()
    red = [r for r in rows if r["state"] in P.ATTENTION]
    is_open = [r for r in rows if r["state"].lower() not in P.CLOSED]
    out = [f"{len(red)} need attention, {len(is_open) - len(red)} fine, {len(rows) - len(is_open)} closed ({P.home()})"
           if rows else f"no plans in {P.home() / 'contracts'}"]
    today = time.strftime("%Y-%m-%d")
    midnight = time.mktime(time.strptime(today, "%Y-%m-%d"))
    old = [r for r in red if r["state"] in P.STALE and r["created"] < midnight]
    fold = not show_all and len(old) > 3
    out += [_line(r) for r in (rows if show_all else is_open) if not (fold and r in old)]
    if fold:
        kinds = ", ".join(f"{n} {s}" for s, n in Counter(r["state"] for r in old).items())
        out += [f"STALE        {len(old)} plans from before today that nobody is working on: {kinds} (aodl status --all)",
                f"             next: aodl close --stale --before {today} --as abandoned --note \"...\""]
    return "\n".join(out + _bad_lines(bad)), 3 if red or bad else 0


def status(a: argparse.Namespace) -> int:
    if a.id:
        plan = P.load(a.id)
        if a.json:
            name, why, move = P.state(plan)
            print(json.dumps({"id": a.id, "state": name, "why": why, "next": move, "plan": plan}, ensure_ascii=False))
            return 3 if name in P.ATTENTION else 0
        print(f"goal:   {plan.get('goal')}\nmethod: {plan.get('pattern')} x{plan.get('agents')}. {plan.get('why') or ''}")
        if plan.get("schema") == P.PLAN_SCHEMA:
            print(f"check:  {plan['check']} (by {plan['checked_by']})")
            for t in plan["attempts"]:
                print(f"  {t['method']} x{t['agents']}: {P.result_text(t)}" + (f". {t['note']}" if t["note"] else ""))
            for c in plan["changes"]:
                print(f"  changed: {c['bottleneck']}, {c['from']} to {c['to']}. {c['what']}")
        code = _show(plan)
        parts = [r for r in P.overview() if r["parent"] == a.id]
        for r in parts:
            print(_line(r))
        return 3 if any(r["state"] in P.ATTENTION for r in parts) else code
    if a.json:
        rows, bad = P.overview(), P.read_records()[1]
        red = sum(r["state"] in P.ATTENTION for r in rows)
        print(json.dumps({"attention": red, "badRecords": bad, "plans": rows}, ensure_ascii=False))
        return 3 if red or bad else 0
    text, code = status_text(a.all)
    print(text)
    return code


def check(a: argparse.Namespace) -> int:
    if Path(a.target).is_file():
        try:
            doc = json.loads(Path(a.target).read_text(encoding="utf-8"))
        except ValueError as e:
            print(f"INVALID: {a.target} is not JSON: {e}")
            return 1
    else:
        doc = P.load(a.target)
    if isinstance(doc, dict) and isinstance(doc.get("aodl"), dict):
        doc = doc["aodl"]
    issues = validate(doc)
    for i in issues:
        print(f"INVALID: {i}")
    if not issues:
        print(f"valid: {doc.get('graphId')}")
    return 1 if issues else 0


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="aodl", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    def add(name, fn, text):
        s = sub.add_parser(name, help=text, description=text)
        s.set_defaults(fn=fn)
        return s

    s = add("patterns", patterns, "methods, when each fits or fails, and past results")
    s.add_argument("method", nargs="?")
    s.add_argument("--suite", help="every arm measured on one suite")
    s.add_argument("--json", action="store_true")

    s = add("plan", plan, "save a validated plan")
    s.add_argument("goal")
    s.add_argument("--method", help="one id from `aodl patterns`")
    s.add_argument("--why", required=True, help="why this method fits this problem, in one or two sentences")
    s.add_argument("--check", required=True, help="the command or rule that decides whether a result is good")
    s.add_argument("--checked-by", default="script", help="script, person, or the name of another agent")
    s.add_argument("--worker", default="agent", help="who does the work; may not be the checker")
    s.add_argument("--agents", type=int)
    s.add_argument("--better", choices=["lower", "higher"], help="direction of the score, if the check returns one")
    s.add_argument("--min-gain", type=float, default=0.0, help="a smaller gain than this is noise and counts as a tie")
    s.add_argument("--patience", type=int, default=2, help="attempts in a row without progress before PLATEAU")
    s.add_argument("--start-within", type=float, default=30, metavar="MIN")
    s.add_argument("--silent-after", type=float, default=60, metavar="MIN")
    s.add_argument("--parent", help="plan this is one part of; each part can use its own method")
    s.add_argument("--suite", default="own-work", help="name to group comparable runs under")
    s.add_argument("--model", action="append", default=[], help="model used; repeat for several")

    s = add("start", start, "say that work began")
    s.add_argument("id")
    s.add_argument("--by", default="agent")
    s.add_argument("--pid", type=int, help="process to watch; status shows DEAD when it is gone")

    s = add("record", record, "write down what the check returned")
    s.add_argument("id")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--passed", dest="passed", action="store_true", default=None)
    g.add_argument("--failed", dest="passed", action="store_false")
    g.add_argument("--broken", action="store_true", help="the check itself did not run")
    s.add_argument("--score", type=float)
    s.add_argument("--tokens", type=int)
    s.add_argument("--note", default="", help="what was tried and what it showed")

    s = add("change", change, "change the plan after a plateau")
    s.add_argument("id")
    s.add_argument("--bottleneck", required=True, help=", ".join(P.METHODS["bottlenecks"]))
    s.add_argument("--what", required=True, help="what will be different")
    s.add_argument("--to", help="new method")
    s.add_argument("--agents", type=int)

    s = add("brief", brief, "write a problem brief for a person")
    s.add_argument("id")
    s.add_argument("--question", required=True)
    s.add_argument("--help-wanted", required=True)

    s = add("close", close, "finish, and keep the result for next time")
    s.add_argument("id", nargs="?")
    s.add_argument("--as", dest="outcome", required=True, choices=["done", "failed", "abandoned"])
    s.add_argument("--note", default="")
    s.add_argument("--stale", action="store_true", help="every INVALID, SILENT or NOT STARTED plan older than --before")
    s.add_argument("--before", metavar="YYYY-MM-DD")

    s = add("status", status, "what is running, stuck or never started, and the next move")
    s.add_argument("id", nargs="?")
    s.add_argument("--all", action="store_true")
    s.add_argument("--json", action="store_true")

    s = add("check", check, "validate a plan or any AODL document")
    s.add_argument("target")
    return ap


def main(argv: list[str] | None = None) -> int:
    a = parser().parse_args(argv)
    try:
        code = a.fn(a)
        sys.stdout.flush()
        return code
    except P.PlanError as e:
        print(f"aodl: {e}", file=sys.stderr)
        return 2
    except BrokenPipeError:  # `aodl status | head`
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 141


if __name__ == "__main__":
    raise SystemExit(main())
