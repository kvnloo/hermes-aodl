"""Orchestration patterns -> AODL hotl-0.2 graphs.

Each pattern is a named program over AODL primitives (kvnloo/aodl: README "Mesh is declared peer edges, not a
kind", profiles/intent-contract.md "named program (not a kind)"). A pattern only builds the intent graph; the
Hermes dry-run compiler (compiler/hermes.py) still decides what Kanban can run, and fails closed on mesh /
message / auction (examples/compile-stop, examples/valid/market.json). Those are mapped to runnable stand-ins
with the reason recorded, never silently.

Roles in the returned lanes: work | candidate | critic | synth | scout | gate. `gate` is the user (humanGate);
it is never dispatched as an agent lane.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from .ir import Graph, static

MAX_AGENTS = 12  # Codex under-burn ceiling (routing live.json max_workflow_agents); clamp, never exceed


@dataclass
class Built:
    policies: dict
    constraints: dict
    lanes: list[dict]  # {"node", "role", "title"}
    notes: list[str] = field(default_factory=list)


@dataclass
class Pattern:
    id: str
    name: str
    aliases: tuple[str, ...]
    plain: str              # one sentence, no jargon
    when: str               # when it improves outcomes
    avoid: str              # when it wastes effort
    default_n: int
    build: Callable[..., Built]
    source: str             # where AODL defines it
    runnable: bool = True   # False = compile-stop in the Hermes profile; plugin maps it to `fallback`
    fallback: str = ""


def _budget(n: int, rounds: int = 1, attention: int = 0, **kw) -> dict:
    b = {"tokens": 0, "agents": n, "rounds": rounds, "attention": attention}
    b.update(kw)
    return b


def _work(g: Graph, i: int, harness: str | None, label: str) -> str:
    return g.node(f"w{i}", "executor", label, harness)


# --- builders -------------------------------------------------------------------------------------------------

def b_solo(g: Graph, n: int, harness: str | None, taste: bool) -> Built:
    g.node("intent", "task", "the outcome")
    w = _work(g, 1, harness, "do it")
    g.node("check", "verifier", "check the result")
    g.edge("dependency", "intent", w)
    g.edge("verification", w, "check", retries=1)
    lanes = [{"node": w, "role": "work", "title": "do it"}]
    return Built(static(["sequence", "retry"]), {"budgets": _budget(1), "termination": {"on": "verifier.succeeded"}},
                 lanes)


def b_pipeline(g: Graph, n: int, harness: str | None, taste: bool) -> Built:
    n = max(2, n)
    g.node("intent", "task", "the outcome")
    prev = "intent"
    lanes = []
    for i in range(1, n + 1):
        w = _work(g, i, harness, f"stage {i}")
        g.edge("dependency", prev, w)
        lanes.append({"node": w, "role": "work", "title": f"stage {i} of {n}"})
        prev = w
    g.node("check", "verifier", "check the final stage")
    g.edge("verification", prev, "check", retries=1)
    return Built(static(["sequence", "retry"]), {"budgets": _budget(n), "termination": {"on": "verifier.succeeded"}},
                 lanes)


def b_fanout(g: Graph, n: int, harness: str | None, taste: bool) -> Built:
    n = max(2, n)
    g.node("intent", "task", "split the outcome into independent parts")
    g.node("synth", "task", "merge the parts")
    lanes = []
    for i in range(1, n + 1):
        w = _work(g, i, harness, f"part {i}")
        g.edge("dependency", "intent", w)
        g.edge("dependency", w, "synth")
        lanes.append({"node": w, "role": "work", "title": f"part {i} of {n}"})
    g.node("check", "verifier", "check the merged result")
    g.edge("verification", "synth", "check", retries=1)
    lanes.append({"node": "synth", "role": "synth", "title": "merge parts"})
    return Built(static(["fanout", "reducer"], "reducer", reducer="synth"),
                 {"budgets": _budget(n + 1), "termination": {"on": "verifier.succeeded"}}, lanes)


def b_best_of_n(g: Graph, n: int, harness: str | None, taste: bool) -> Built:
    n = max(2, n)
    g.node("intent", "task", "the same brief for every candidate")
    g.node("judge", "verifier", "score candidates against the acceptance checks")
    lanes = []
    for i in range(1, n + 1):
        w = g.node(f"c{i}", "executor", f"candidate {i}", harness)
        g.edge("dependency", "intent", w)
        g.edge("verification", w, "judge")
        lanes.append({"node": w, "role": "candidate", "title": f"candidate {i} of {n}"})
    lanes.append({"node": "judge", "role": "critic", "title": "judge candidates"})
    kinds = ["fanout", "retry"]
    term = {"on": "verifier.succeeded"}
    attention = 0
    if taste:
        g.node("operator", "humanGate", "you pick")
        g.edge("control", "judge", "operator")
        g.edge("observation", "operator", "intent")
        kinds.append("human_gate")
        term = {"on": "humanGate.approved"}
        attention = 1
        lanes.append({"node": "operator", "role": "gate", "title": "you pick one"})
    return Built(static(kinds, "any"), {"budgets": _budget(n + 1, attention=attention), "termination": term}, lanes)


def b_critic_loop(g: Graph, n: int, harness: str | None, taste: bool) -> Built:
    rounds = max(2, min(n, 6))
    g.node("intent", "task", "the outcome")
    w = _work(g, 1, harness, "maker")
    g.node("critic", "verifier", "critic: what is still wrong")
    g.edge("dependency", "intent", w)
    g.edge("verification", w, "critic", retries=rounds)
    g.edge("observation", "critic", w)
    lanes = [{"node": w, "role": "work", "title": "make and revise"},
             {"node": "critic", "role": "critic", "title": "critique each round"}]
    return Built(static(["sequence", "retry"]),
                 {"budgets": _budget(2, rounds=rounds), "termination": {"on": "verifier.succeeded"}}, lanes,
                 [f"bounded at {rounds} rounds"])


def b_supervisor(g: Graph, n: int, harness: str | None, taste: bool) -> Built:
    n = max(2, n)
    g.node("lead", "task", "lead: plans, hands out, merges")
    g.node("check", "verifier", "check the merged result")
    lanes = [{"node": "lead", "role": "synth", "title": "lead and merge"}]
    for i in range(1, n + 1):
        w = g.node(f"w{i}", "task", f"worker {i}")
        g.edge("delegation", "lead", w)
        g.edge("verification", w, "check")
        lanes.append({"node": w, "role": "work", "title": f"worker {i} of {n}"})
    pol = static(["recursion", "fanout"], "all")
    pol["dynamic"] = {"allowed": True, "maxChildren": n, "maxDepth": 1}
    return Built(pol, {"budgets": _budget(n + 1, children=n), "termination": {"on": "verifier.succeeded"}}, lanes,
                 ["delegation is bounded: maxChildren=%d, maxDepth=1" % n])


def b_craid(g: Graph, n: int, harness: str | None, taste: bool) -> Built:
    scouts = max(2, min(n - 3, 6)) if n > 4 else 2
    g.node("product", "task", "what we want (product)")
    g.node("research", "task", "research question")
    g.node("analysis", "task", "analysis (reducer)")
    g.node("critic", "verifier", "critic")
    g.node("integrate", "task", "integrate")
    g.node("memory", "memory", "lessons", caps=("store", "execute"))
    g.node("deploy", "task", "ship")
    g.node("operator", "humanGate", "you approve ship")
    g.edge("dependency", "product", "research")
    lanes = []
    for i in range(1, scouts + 1):
        s = g.node(f"scout{i}", "executor", f"scout {i}", harness)
        g.edge("dependency", "research", s)
        g.edge("dependency", s, "analysis")
        lanes.append({"node": s, "role": "scout", "title": f"scout {i} of {scouts}"})
    g.edge("verification", "analysis", "critic")
    g.edge("dependency", "analysis", "integrate")
    g.edge("data", "integrate", "memory")
    g.edge("dependency", "integrate", "deploy")
    g.edge("control", "deploy", "operator")
    g.edge("observation", "deploy", "research")  # D->R learning edge (spec/craid.md); observation, not a cycle
    lanes += [{"node": "analysis", "role": "synth", "title": "analyse findings"},
              {"node": "critic", "role": "critic", "title": "critique analysis"},
              {"node": "integrate", "role": "work", "title": "integrate"},
              {"node": "operator", "role": "gate", "title": "you approve ship"}]
    return Built(static(["sequence", "retry", "fanout", "reducer", "human_gate"], "reducer", reducer="analysis",
                        protocol="craid"),
                 {"budgets": _budget(scouts + 3, attention=1), "termination": {"on": "humanGate.approved"}}, lanes)


def b_dream_loop(g: Graph, n: int, harness: str | None, taste: bool) -> Built:
    """Taste loop: N rendered candidates -> automated critic vs references -> the user picks/annotates by voice ->
    their words go back into the intent and the taste memory. intent-contract profile: automate unwanted friction,
    preserve chosen challenge; the user's attention is a declared budget (one pick per round)."""
    n = max(2, min(n, 4))  # never more than 4 at once; the say-policy caps rounds at 3 (small-set picks beat describing)
    g.node("intent", "task", "the look/feel we are after")
    g.node("taste", "memory", "The user's past picks + references", caps=("store", "execute"))
    g.node("critic", "verifier", "render check + critic vs references")
    g.node("operator", "humanGate", "you pick or annotate")
    lanes = []
    for i in range(1, n + 1):
        c = g.node(f"c{i}", "executor", f"variant {i}", harness)
        g.edge("dependency", "intent", c)
        g.edge("data", "taste", c)
        g.edge("verification", c, "critic")
        lanes.append({"node": c, "role": "candidate", "title": f"variant {i} of {n}"})
    g.edge("control", "critic", "operator")
    g.edge("observation", "operator", "intent")
    g.edge("observation", "operator", "taste")
    lanes += [{"node": "critic", "role": "critic", "title": "render + critique"},
              {"node": "operator", "role": "gate", "title": "you pick"}]
    return Built(static(["fanout", "retry", "human_gate"], "any", protocol="intent-contract"),
                 {"budgets": _budget(n + 1, rounds=3, attention=1), "termination": {"on": "humanGate.approved"}},
                 lanes, ["The user sees at most 3 variants per round, rendered, on TV + phone"])


SEMINAR_ROUNDS = 2


def b_seminar(g: Graph, n: int, harness: str | None, taste: bool, rounds: int = SEMINAR_ROUNDS) -> Built:
    """Socratic seminar: N seats, each with its own lens, argue over R rounds. Round 1: every seat writes a paper.
    Round r>1: every seat reads ALL papers of round r-1 (through a shared board, a memory node, never peer edges:
    mesh is a compile-stop), answers the questions put to it, challenges one claim, votes on every criterion and
    revises. A moderator reduces the last round into one result; a verifier checks it against the evidence."""
    n = max(2, n)
    rounds = max(2, min(rounds, 4))
    g.node("intent", "task", "the question and the shared evidence")
    lanes = []
    prev_board = ""
    for r in range(1, rounds + 1):
        board = g.node(f"board{r}", "memory", f"round {r} papers", caps=("store", "execute"))
        for i in range(1, n + 1):
            s = g.node(f"r{r}s{i}", "executor", f"seat {i}, round {r}", harness)
            g.edge("dependency", prev_board or "intent", s)
            g.edge("data", s, board)
            lanes.append({"node": s, "role": "work", "title": f"seat {i} of {n}, round {r} of {rounds}"})
        prev_board = board
    g.node("synth", "task", "moderator: merge the last round into one result")
    g.edge("dependency", prev_board, "synth")
    g.node("check", "verifier", "check the result against the evidence")
    g.edge("verification", "synth", "check", retries=1)
    lanes.append({"node": "synth", "role": "synth", "title": "moderator merges the seminar"})
    return Built(static(["sequence", "fanout", "reducer"], "reducer", reducer="synth", protocol="socratic-seminar"),
                 {"budgets": _budget(n + 1, rounds=rounds), "termination": {"on": "verifier.succeeded"}}, lanes,
                 [f"{n} seats x {rounds} rounds; seats read each other only through the round board (no peer edges)"])


PATTERNS: dict[str, Pattern] = {p.id: p for p in [
    Pattern("solo", "Solo + check", ("solo", "one agent", "single agent", "just do it", "1 agent", "paired",
                                     "pair programming", "maker checker"),
            "One agent does it, a checker confirms it.",
            "Small, clear asks where splitting costs more than it saves.",
            "Big asks with independent parts (slow) or taste calls (needs options).",
            1, b_solo, "examples/valid/pipeline.json"),
    Pattern("pipeline", "Pipeline", ("pipeline", "chain", "stages", "step by step", "then"),
            "Stages run in order; each stage hands its output to the next.",
            "Work with real order: research -> design -> build -> test.",
            "Independent parts (they wait on each other for nothing).",
            3, b_pipeline, "examples/valid/pipeline.json; policies.kinds sequence"),
    Pattern("fanout", "Swarm (fan-out / fan-in)", ("swarm", "fan out", "fanout", "parallel", "split", "in parallel",
                                                   "divide", "sections", "each one"),
            "Split the job into independent parts, run them at once, then merge.",
            "Many independent parts: audits across repos, research across sources, multi-file chores.",
            "Parts that share design decisions (agents contradict each other; merge pain).",
            4, b_fanout, "examples/valid/fanout-fanin.json; policies.fanIn reducer"),
    Pattern("best_of_n", "Best of N", ("best of", "candidates", "options", "variants", "race", "voting", "compete",
                                       "bake-off", "bakeoff", "shootout", "council", "jury"),
            "Several agents attempt the same brief; a judge (or the user) keeps the best.",
            "Hard problems with a checkable answer, or when quality varies a lot run to run.",
            "Cheap deterministic tasks (N times the cost for the same answer).",
            3, b_best_of_n, "examples/valid/market.json minus payment; fanIn any + verifier"),
    Pattern("critic_loop", "Maker-critic loop", ("loop", "iterate", "refine", "polish", "until", "critic",
                                                 "review loop", "evaluator", "keep going"),
            "One agent makes, a critic says what is wrong, repeat a bounded number of rounds.",
            "Quality bar is clear but hard to hit first try (writing, perf, tests).",
            "No objective critic exists (it loops on opinion; use dream loop instead).",
            3, b_critic_loop, "intent-contract: verification -> observation repair"),
    Pattern("supervisor", "Lead + workers", ("supervisor", "lead", "orchestrator", "manager", "delegate",
                                             "coordinator", "hierarchy", "recursive", "star"),
            "A lead agent plans, hands parts to workers, and merges what comes back.",
            "Ask is fuzzy: the split itself needs thinking before work starts.",
            "Ask already splits cleanly (a plain swarm is cheaper).",
            4, b_supervisor, "examples/valid/bounded-recursion.json"),
    Pattern("craid", "C(RAID) full cycle", ("craid", "c raid", "raid", "full cycle", "research to ship",
                                            "research and integrate"),
            "Research with scouts, analyse, critique, integrate, remember the lesson, ship after the user approves.",
            "New capability end to end, where the lesson should feed the next cycle.",
            "Small fixes (too much ceremony).",
            6, b_craid, "spec/craid.md; examples/valid/craid.json"),
    Pattern("dream_loop", "Dream loop (taste)", ("dream loop", "dreamloop", "dream-loop", "taste", "make it look",
                                                 "look and feel", "vibe", "design", "ui", "ux", "style",
                                                 "fframes", "video", "film", "render", "visual"),
            "Agents render a few variants, a critic filters, the user picks or says what to change, repeat.",
            "Anything that is a matter of taste: UI, UX, visuals, video, music, naming, voice.",
            "Correctness-only work (the user's attention is wasted on it).",
            3, b_dream_loop, "profiles/intent-contract.md; examples/valid/intent-loop.json"),
    Pattern("seminar", "Socratic seminar", ("socratic", "seminar", "debate", "argue", "rounds of"),
            "Several agents, each with its own point of view, argue over a few rounds; each round they read every "
            "paper, question each other and vote; a moderator merges the result.",
            "Writing standards, rubrics or decisions where the points of view truly differ and must be reconciled.",
            "Tasks with one checkable answer (best of N is cheaper) or pure taste picks (the user should pick).",
            12, b_seminar, "fanout + reducer per round through a memory board; examples/valid/fanout-fanin.json"),
    Pattern("mesh", "Mesh (peers)", ("mesh", "peer to peer", "peers", "talk to each other"),
            "Agents talk to each other directly with no lead.",
            "Rarely: open-ended exploration between peers.",
            "Almost always for coding: the Hermes compiler stops on mesh.",
            3, b_fanout, "examples/compile-stop/mesh.json", runnable=False, fallback="fanout"),
    Pattern("auction", "Marketplace", ("auction", "marketplace", "market", "bid", "bidding"),
            "Agents bid for the job and the best bid gets it.",
            "Choosing which harness/model should own a task.",
            "In Hermes today: the compiler stops on auction; payment is unsupported.",
            3, b_best_of_n, "examples/valid/market.json", runnable=False, fallback="best_of_n"),
]}


def get(pid: str) -> Pattern:
    return PATTERNS[pid]
