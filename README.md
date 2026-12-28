# hermes-aodl

A [Hermes Agent](https://github.com/NousResearch/hermes-agent) plugin that turns a plain request into an
[AODL](https://github.com/kvnloo/aodl) orchestration contract and runs it.

Say what you want and how: *"best of 3 on the landing page hero, I wanna pick"*, *"swarm of 5 on dead code
across the repos"*, *"dream loop the intro"*. The plugin:

1. parses the agent count, pattern, model family and expected outcome from your words;
2. builds an AODL (wire id `hotl-0.2`) intent graph for one of 10 orchestration patterns;
3. validates it with AODL's own fail-closed validator and compiles it with AODL's Hermes dry-run compiler
   (nothing is re-implemented here; an invalid contract never runs);
4. decides where you have a say: **taste** calls get 2-3 rendered variants to pick from, **irreversible** steps
   (delete, publish, pay, deploy) get one batched yes/no, everything else runs without questions;
5. dispatches the work as Hermes kanban cards (or, with [z0live](https://github.com/kvnloo/z0live), as live
   conductor lanes) and records a receipt;
6. takes your pick or annotation ("B but warmer", "none of these", "ship it"), starts the next round, and keeps
   your picks as taste memory for the next contract in that area.

## Patterns

| Say | Pattern | AODL silhouette |
|---|---|---|
| "just do it", "paired" | Solo + check | `paired` |
| "pipeline", "step by step" | Pipeline | `pipeline` |
| "swarm of 5", "in parallel", "team of five" | Swarm (fan-out / fan-in) | `cluster` |
| "best of 3", "council of 3", "race" | Best of N | `parallel` |
| "refine until it's tight", "loop it" | Maker-critic loop | `paired` |
| "lead with 4 workers", "star of 4" | Lead + workers (bounded recursion) | `hierarchy` |
| "craid X" | C(RAID): scouts, analysis, critic, integrate, memory, gated ship | `supervisor` |
| "dream loop X", "variants of X", "make X look calmer" | Dream loop (taste) | `supervisor` |
| "mesh", "auction" | not compilable for Hermes; runs as Swarm / Best of N and says so | - |

Every contract is checked against AODL's join table (`encodings/ir-map.json`): its silhouette must be
`expressible` with the policy kinds and edges the contract actually declares.

## Install

```bash
git clone https://github.com/kvnloo/aodl ~/aodl            # the spec: validator + Hermes compiler
git clone https://github.com/kvnloo/hermes-aodl ~/.hermes/plugins/aodl
hermes plugins enable aodl
```

The AODL checkout is found via `plugins.entries.aodl.aodl_root`, `$AODL_ROOT`, or one of `~/aodl`,
`~/src/aodl`, `~/code/aodl`, `~/workspace/repos/aodl`, `~/workspace/aodl`.

## Use

- `/aodl best of 3 on the readme intro`: run it; `/aodl plan ...`: preview only; `/aodl`: status.
- Tools for the agent: `aodl_run`, `aodl_plan`, `aodl_status`, `aodl_feedback`, `aodl_candidates`,
  `aodl_patterns`.
- The `pre_llm_call` hook only remembers the owner's exact words for the number lock; it injects 0 bytes on every turn (no `[aodl]` hint). The agent reaches aodl through the tool descriptions.
  It only adds context to the user message, never the system prompt.

## Compare patterns on real runs

`python3 -m aodl_flow.traces <kind> <file> --ref <public name>` turns a finished experiment ledger into AODL run
records (`aodl.run_record.v1`, defined in AODL's `profiles/orchestration-evidence.md`). Kinds: `escalation`, `arena`,
`teams-csv`, `edgebench`, and `table` for any other experiment. Add `--summary` for one line per pattern. Records hold no prompts, answers or transcripts.

## Optional: z0live and a TV

With [z0live](https://github.com/kvnloo/z0live) installed, short visible work goes to its conductor
(`~/.local/share/z0live/conductor/inbox.jsonl`, tagged `[aodl:<id>]` so receipts can be bound), and contracts
are pushed to a z0live-tv server's live-call view when one answers on `tv_base`. Dream rounds are written to
`$AODL_DREAM_ROOT` (default `~/.local/state/aodl-flow/dreams`) as `aodl-dream-<id>/r<rev>/A.png, B.png, ...`;
point the TV's `Z0LIVE_DREAM_ROOTS` at that folder. Phone review payloads (a Ripple review manifest and a
candidate pick control) are written next to each contract.

## Configuration

| Key (`plugins.entries.aodl`) | Default | Meaning |
|---|---|---|
| `aodl_root` | auto | kvnloo/aodl checkout |
| `assignee` | the running profile | profile that works kanban cards |
| `tv_base` | `http://127.0.0.1:8793` | optional z0live-tv server |
| `auto_show` | `true` | push contracts to the TV when it answers |

State lives in `~/.local/state/aodl-flow/` (override with `$AODL_FLOW_HOME`): contracts, `events.jsonl`,
`taste.jsonl`, dream rounds and phone payloads. Put a `say-policy.json` there to override the bundled
[`data/say-policy.json`](data/say-policy.json).

More: [docs/GUIDE.md](docs/GUIDE.md).

## Tests

```bash
AODL_ROOT=~/aodl python3 tests/test_core.py
AODL_ROOT=~/aodl python3 tests/test_plugin.py
hermes plugins validate .
```

For the Kanban integration test, use Python from an already prepared Hermes
virtual environment. The test uses that environment as-is and puts all board
state in disposable scratch. If provisioning an environment, keep `UV_CACHE_DIR`
in a persistent cache outside test scratch.

```bash
AODL_ROOT=~/aodl HERMES_AGENT_ROOT=~/hermes-agent \
  /path/to/hermes-venv/bin/python -B tests/test_kanban_gate_leak.py
```

## License

MIT
