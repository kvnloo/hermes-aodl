---
name: aodl
description: Choose and run the right orchestration for a hard or open-ended problem, using what worked before. Use when a task may need several agents, when deciding between one agent, best-of-n, a split, a shared board or a stronger model, when repeated attempts stop improving, or when asked what is running, stuck or plateaued.
---

# aodl

`aodl` is the executable next to this file. Run it by its full path (`<this folder>/aodl`). It runs no agents: you do the work
with your own tools and write the plan and results down, so nothing stalls unseen.

Skip all of this for a task one agent will clearly finish in one go.

## The loop

1. **Frame.** State the goal and the check. The check must be able to say no, and the worker must not be the one who judges.
   No usable check? Building one is the first task.
2. **Look.** `aodl patterns` lists the methods, when each fits and fails, and what past runs here measured.
   `aodl patterns METHOD` and `aodl patterns --suite S` show every past arm.
3. **Decompose.** If parts differ in kind, give each part its own plan and its own method (`--parent ID`).
4. **Plan.** `aodl plan "GOAL" --method M --why "..." --check "..." [--better lower|higher] [--agents N]`.
   In `--why`, say why one agent would not be enough. If you cannot, use `solo`.
5. **Run it as an experiment.** `aodl start ID` (add `--pid N` for a background worker), do the work, run the check, then
   `aodl record ID --passed|--failed|--score N --note "what this showed"`. Record failures too.
6. **Plateau (exit code 3).** Do not retry. Name the bottleneck, then `aodl change ID --bottleneck B --to M --what "..."`:
   - `specification`: the goal or check is wrong or vague
   - `observability`: you cannot see why it fails
   - `knowledge`: new attempts repeat old ideas; look outside
   - `capability`: the idea is known but the worker cannot carry it out
7. **Widen.** If a change does not help, look outside the approach (`scout`, `council`, another model family). If two changes
   in a row do not help, `aodl brief ID --question "..." --help-wanted "..."` and give the brief to a person.
8. **Close.** `aodl close ID --as done|failed|abandoned --note "..."` keeps the result, so the next choice starts from it.

## What is going on

`aodl status` puts what needs attention first: never started, dead worker, silent, plateaued, stuck, waiting on a person.
Each line says why and what to do next. Exit code 3 means something needs attention, 2 a bad request, 1 an invalid document.
Do not call a plan done until its check passed and it is closed.

## Talking to people

Speak normally, in the user's language and preferred style. Say what happened, what it means and what you need from them.
Method names, plan ids and terms from this file (plateau, bottleneck, observability, arm) stay in the plan, unless the user
uses them or asks for them. Pass on every problem `aodl status` shows, in everyday words.
