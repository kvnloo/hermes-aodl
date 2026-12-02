# hermes-aodl

A [Hermes Agent](https://github.com/NousResearch/hermes-agent) plugin that turns a plain request into an
[AODL](https://github.com/kvnloo/aodl) orchestration contract and runs it.

Say what you want and how: *"best of 3 on the landing page hero, I wanna pick"*, *"swarm of 5 on dead code
across the repos"*, *"dream loop the intro"*. The plugin:

1. parses the agent count, pattern, model family and expected outcome from your words;
2. builds an AODL (wire id `hotl-0.2`) intent graph for one of 11 orchestration patterns (or a stated tree of agents);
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
| "create a swarm", "swarm of 5", "in parallel" | Swarm (fan-out / fan-in, bounded dynamic spawn per ir-map `swarm.requires`) | `cluster` |
| "best of 3", "race" | Best of N | `parallel` |
| "spin up the council", "council of 5" | Council: members answer, critique each other, a chair decides by quorum | `council` |
| "1 Opus managing 5 Sonnet managing 5 Haiku each" | Tree: lead + bounded runtime spawn per level, one model per level | `hierarchy` |
| "refine until it's tight", "loop it" | Maker-critic loop | `paired` |
| "lead with 4 workers", "star of 4" | Lead + workers (bounded recursion) | `hierarchy` |
| "craid X" | C(RAID): scouts, analysis, critic, integrate, memory, gated ship | `supervisor` |
| "dream loop X", "variants of X", "make X look calmer" | Dream loop (taste) | `supervisor` |
| "mesh", "auction" | not compilable for Hermes; runs as Swarm / Best of N and says so | - |

Every contract is checked against AODL's join table (`encodings/ir-map.json`): its silhouette must be
`expressible` with the policy kinds and edges the contract actually declares.

## The agent graph, enforced

Every contract carries `topology.graph`: a projection of its AODL intent graph with the parts the spec keeps out of
the IR (the model and count the user stated). Nodes are `{id, role, model, count, per_parent, spawn}`; edges are
`{from, to, type}` with type `manages` (delegation, or a plain dependency), `merges` (a dependency into a fan-in
node) or `verifies` (verification/critique into a verifier). Kanban cards made from a contract carry the line
`[aodl-node <contract>@<rev>/<node>]`; a manager spawns its runtime children with the same line.

The kanban dispatcher holds every such card to its graph through the `kanban_pre_claim` hook
([`aodl_flow/enforce.py`](aodl_flow/enforce.py)): a child with no node, an unknown node, a parent link that is not a
declared edge (two or more = an undeclared merge), more cards than a node's `count` / `per_parent`, or a model that
is not the node's model family stays unclaimed. The reason lands as a `claim_deferred` task event and in
`~/.local/state/aodl-flow/refusals.jsonl`. `kanban_create` calls are checked the same way before the card is
written. Cards with no AODL marker and no marked parent are never touched.

The dispatcher runs in the gateway's root home, so install the slim `enforce/` plugin there (hook only, no tools):

```bash
ln -s /path/to/hermes-aodl/enforce ~/.hermes/plugins/aodl-enforce
hermes plugins enable aodl-enforce      # in the root home; then restart the gateway
```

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
- A `pre_llm_call` hook adds a short hint when a message names agents or a pattern, or answers an open pick.
  It only adds context to the user message, never the system prompt.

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
