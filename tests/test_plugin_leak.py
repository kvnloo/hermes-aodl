"""Run the plugin smoke script in a subprocess and check its scratch after exit."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def test_plugin_smoke_leaves_scratch_empty():
    smoke = Path(__file__).resolve().with_name("test_plugin.py")
    with tempfile.TemporaryDirectory(prefix="aodl-plugin-leak-check-") as tmp:
        scratch = Path(tmp) / "scratch"
        scratch.mkdir()
        env = dict(os.environ, TMPDIR=str(scratch), TMP=str(scratch), TEMP=str(scratch))
        result = subprocess.run([sys.executable, "-B", str(smoke)], env=env, capture_output=True,
                                text=True, timeout=120)
        leaks = sorted(p.name for p in scratch.iterdir())
        assert not leaks, f"Plugin smoke left files under TMPDIR/scratch: {leaks}\n{result.stdout}{result.stderr}"
        assert result.returncode == 0, result.stdout + result.stderr
        assert "ok plugin:" in result.stdout, result.stdout + result.stderr
        print(result.stdout, end="")


if __name__ == "__main__":
    test_plugin_smoke_leaves_scratch_empty()
    print("ok test_plugin_smoke_leaves_scratch_empty")
