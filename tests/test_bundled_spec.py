"""The plugin works from a fresh install, and its bundled spec is the same as kvnloo/aodl ($AODL_ROOT, when set)."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "aodl_flow" / "_spec"


def fresh(home: str, args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-B", *args], cwd=home, env={"HOME": home, "PATH": os.environ["PATH"]},
                          capture_output=True, text=True, timeout=60)


def test_contract_validates_with_no_checkout_and_an_empty_home():
    with tempfile.TemporaryDirectory() as home:
        r = fresh(home, ["-c", f"import sys; sys.path.insert(0, {str(ROOT)!r})\n"
                         "from aodl_flow import contract as K\n"
                         "c = K.build('swarm of 3 on the flaky tests')\n"
                         "assert c['valid'], c['issues']\n"])
        assert r.returncode == 0, r.stderr


def test_bundled_command_runs_with_an_empty_home():
    with tempfile.TemporaryDirectory() as home:
        aodl = str(SPEC / "skills" / "aodl" / "aodl")
        r = fresh(home, [aodl, "plan", "beat the baseline", "--method", "best-of-n", "--why", "tries vary",
                         "--check", "score.py"])
        assert r.returncode == 0, r.stdout + r.stderr
        r = fresh(home, [aodl, "status"])
        assert "beat-the-baseline" in r.stdout + r.stderr, r.stdout + r.stderr


def test_bundle_matches_the_checkout():
    checkout = os.environ.get("AODL_ROOT")
    if not checkout:
        print("SKIPPED the comparison with kvnloo/aodl: set AODL_ROOT")
        return
    files = [f.relative_to(SPEC) for f in SPEC.rglob("*") if f.is_file() and f.suffix != ".pyc"]
    differ = [str(f) for f in files if (SPEC / f).read_bytes() != (Path(checkout) / f).read_bytes()]
    assert files and not differ, f"refresh aodl_flow/_spec (see README): {differ}"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
