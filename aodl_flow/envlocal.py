"""Tiny stdlib loader for the gitignored `.env.local` at the repo root. Real environment variables win."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load(path: Path | None = None) -> None:
    f = path or ROOT / ".env.local"
    try:
        lines = f.read_text().splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip().removeprefix("export ").strip()
        os.environ.setdefault(k, v.strip().strip("'\""))


def get_list(key: str) -> set[str]:
    """Comma-separated env key -> lowercase set. Unset = empty."""
    load()
    return {x.strip().lower() for x in os.environ.get(key, "").split(",") if x.strip()}
