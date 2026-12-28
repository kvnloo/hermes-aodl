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
git clone https://github.com/kvnloo/hermes-aodl ~/.hermes/plugins/aodl
hermes plugins enable aodl
```

Nothing else is needed: the AODL spec, methods guide and status view ship in `aodl_flow/_spec`. To use a checkout of
kvnloo/aodl instead, set `plugins.entries.aodl.settings.aodl_root` or `$AODL_ROOT`; a wrong path is an error.

You may not need this plugin. The `aodl` skill in kvnloo/aodl gives any harness, Hermes included, the guide, plans,
records and status. The plugin adds starting kanban cards from a phrase, and picking between rendered variants.

## Use

- `/aodl best of 3 on the readme intro`: run it; `/aodl plan ...`: preview only; `/aodl`: status.
- Tools for the agent: `aodl_run`, `aodl_plan`, `aodl_status`, `aodl_feedback`, `aodl_candidates`,
  `aodl_patterns`, `aodl_workflows`.
- Status covers plans from every harness on this machine and names what never started, went silent, plateaued or
  waits on a person.
- No hook runs by default and nothing is added to a turn. The agent finds AODL through the tool descriptions.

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

| Key (`plugins.entries.aodl.settings`) | Default | Meaning |
|---|---|---|
| `aodl_root` | bundled copy | kvnloo/aodl checkout to use instead |
| `assignee` | the running profile | profile that works kanban cards |
| `tv_base` | `http://127.0.0.1:8793` | optional z0live-tv server |
| `auto_show` | `true` | push contracts to the TV when it answers |
| `workflows_path` | bundled copy | another workflow dictionary |
| `numlock_mode` | `off` | `warn` notes, and `block` refuses, a write that changes a number the owner gave. Often wrong: try `warn` first |
| `carry_words` | `false` | add the owner's exact words to new cards, card comments and delegated tasks |

State lives in `~/.local/state/aodl-flow/` (override with `$AODL_FLOW_HOME`): contracts, `events.jsonl`,
`taste.jsonl`, dream rounds and phone payloads. Put a `say-policy.json` there to override the bundled
[`data/say-policy.json`](data/say-policy.json).

More: [docs/GUIDE.md](docs/GUIDE.md).

## Tests

```bash
for t in core plugin plugin_leak traces workflows unclamp_and_trees verbatim replay_1128 replay_1129; do python3 -B tests/test_$t.py || break; done
AODL_ROOT=~/aodl python3 -B tests/test_bundled_spec.py   # also fails when the bundled copy differs from the checkout
hermes plugins validate .
```

To refresh the bundled copy after a change in kvnloo/aodl:

```bash
(cd aodl_flow/_spec && find . -type f ! -name '*.pyc') | while read -r f; do cp -p ~/aodl/"$f" aodl_flow/_spec/"$f"; done
```

For the Kanban integration test, use Python from an already prepared Hermes
virtual environment. The test uses that environment as-is and puts all board
state in disposable scratch. If provisioning an environment, keep `UV_CACHE_DIR`
in a persistent cache outside test scratch.

```bash
HERMES_AGENT_ROOT=~/hermes-agent \
  /path/to/hermes-venv/bin/python -B tests/test_kanban_gate_leak.py
```

## License

MIT
