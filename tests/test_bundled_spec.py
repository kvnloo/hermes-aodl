"""Fresh-home plan and explicit override checks; no external compiler needed."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def test_bundled_spec():
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, HOME=tmp, USERPROFILE=tmp, AODL_FLOW_HOME=tmp)
        env.pop("AODL_ROOT", None)
        env.pop("PYTHONPATH", None)
        code = '''
import os
from aodl_flow.contract import build
c = build("summarize this sample", agents=2, pattern="fanout")
assert c["valid"], c["issues"]
assert c["plan"]["status"] == "dry-run", c["plan"]
assert c["topology"]["id"] == "cluster", c["topology"]
rejected = build("summarize this sample", aodl_root=os.path.join(os.environ["HOME"], "missing"))
assert not rejected["valid"] and rejected["plan"] is None, rejected
assert any("spec unavailable" in issue for issue in rejected["issues"]), rejected
'''
        subprocess.run([sys.executable, "-B", "-c", code], env=env, cwd=root, check=True)


if __name__ == "__main__":
    test_bundled_spec()
    print("ok test_bundled_spec")
