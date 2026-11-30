# Bundled AODL compiler inputs

Source: [kvnloo/aodl at `636f3883add07aa450f1ce37c0c749caf1fc32d8`](https://github.com/kvnloo/aodl/tree/636f3883add07aa450f1ce37c0c749caf1fc32d8). MIT; see the repository's root `LICENSE` (same terms and copyright as the source).

| Path | Purpose | Source revision last touching path |
|---|---|---|
| `compiler/hermes.py` | Read-only HOTL 0.2 → Kanban dry-run plan | `71647f2a9ad2586a6040410af0b701256bebe3de` |
| `aodl_contract/__init__.py` | Public validator exports | `1fa80da2b9d3c7cde70e48b26c452329d657e788` |
| `aodl_contract/validator.py` | Contract validation | `636f3883add07aa450f1ce37c0c749caf1fc32d8` |
| `harnesses/catalog.json` | Validator's executor registry | `14fc125e98c800088fb6b291ce25b68ea06f6daf` |
| `encodings/ir-map.json` | Plugin topology join table | `de0467d83097ee920d29e6fe055159ab8afa875` |

Only the compiler's package import and module invocation differ from upstream. Refresh the five paths together from a reviewed pinned source revision and run the plugin test workflow. The language, corpus, research and deployment files stay upstream. This directory is not a standalone AODL checkout or CLI distribution.
