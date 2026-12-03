# Guide: getting more out of agent swarms with AODL

## Why a contract

"Use a swarm" means different things to different systems. AODL makes the shape explicit: who does what,
how results merge, who checks, and where a human decides. This plugin writes that contract for you from
the words you already use, then lets AODL's own validator refuse anything unsafe (unbounded spawning,
implicit fan-in, a reviewer holding merge rights, payment).

## Picking a pattern

| When the work... | Use | Why |
|---|---|---|
| is small and clear | Solo + check | splitting costs more than it saves |
| has a real order | Pipeline | each stage needs the last one's output |
| splits into independent parts | Swarm | parallel parts, one merge lane, one check |
| has a checkable answer but quality varies | Best of N | keep the best of several attempts |
| has a clear bar that is hard to hit first try | Maker-critic loop | bounded rounds of critique |
| is fuzzy, and the split itself needs thought | Lead + workers | a lead plans and merges, depth is bounded |
| is a new capability end to end | C(RAID) | research, analyse, critique, integrate, remember, gated ship |
| is a matter of taste | Dream loop | you pick among rendered variants |

Avoid swarms for parts that share design decisions: agents contradict each other and the merge costs more
than the parallelism saved. Give those parts one writer.

## The workflow dictionary

Every recurring kind of job (upstream PR, dream loop, disk cleanup, release, ...) has a row in the workflow
dictionary: owner bot, pattern, skills, repos, and how its past cards went. Source: kvnloo/home
`map/WORKFLOWS.md` / `map/workflows.json`; the plugin bundles a slim copy in `data/workflows.json` and prefers
the home copy when it is checked out (config `workflows_path` or `$AODL_WORKFLOWS` override both).

- Your named pattern always wins. A taste call is still a dream loop.
- When you name no pattern and your words hit one of a workflow's trigger phrases, that workflow's pattern is
  used and the summary says which workflow and owner bot. A loose word overlap is recorded on the contract
  (`workflow.match = weak`) but never changes the pattern.
- `aodl_workflows` looks a job type up: which bot owns it and how it runs.

## Where you have a say

The AODL intent-contract profile puts it as *automate unwanted friction, preserve chosen challenge*:

- **Taste: you pick.** UI, visuals, video, music, naming, tone. You get 2 meaningfully different rendered
  variants (a 3rd only for a different direction) and say a letter, "B but warmer", "combine A and C",
  "none of these" or "ship it". Picks are cheaper than descriptions.
- **Gates: one yes/no, batched.** Delete, large copies, public posting, money, restarting shared services,
  deploys and merges. A reviewer is a verifier and never holds that power (AODL Keel).
- **Everything else: no questions.** Say "you decide" and taste calls drop to the agent's pick; say "I wanna
  pick" and anything gets a pick step.

Every contract declares your attention as a budget (`constraints.budgets.attention`), usually 0 or 1.

## Flow rules the plugin follows

1. One outcome per contract, carried verbatim from your words to every lane.
2. Picks bind to the exact contract revision; a stale pick is refused, not guessed.
3. No mid-stream questions: gates batch into one yes/no; taste waits for a rendered round.
4. Every worker gets the full request; nobody works from a fragment.
5. Candidates are checked before you see them; broken renders never reach you.
6. Taste memory is scoped by area, editable (`taste.jsonl`), and traceable to rounds.

## What humans test best

Agents are poor judges of feel. Spend human attention on touch and scroll feel, motion, audio delivery and
taste; automate the rest before asking (real gesture replay, hit-target and overflow checks, matched clips at
the problem timecode, blind A/B in both orders). When something called done fails in your hands, say what
missed: it should become an automated check so it never needs your eyes again.
