"""Run the real gate in a subprocess and check its scratch after exit."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def test_kanban_gate_leaves_scratch_empty():
    gate = Path(__file__).resolve().with_name("test_kanban_gate.py")
    with tempfile.TemporaryDirectory(prefix="aodl-gate-leak-check-") as tmp:
        scratch = Path(tmp) / "scratch"
        scratch.mkdir()
        env = dict(os.environ, TMPDIR=str(scratch), TMP=str(scratch), TEMP=str(scratch),
                   HERMES_DISABLE_LAZY_INSTALLS="1")
        command = [sys.executable, "-B", str(gate)]

        def run_and_check_scratch(child_env):
            result = subprocess.run(command, env=child_env, capture_output=True,
                                    text=True, timeout=120)
            leaks = sorted(p.name for p in scratch.iterdir())
            assert not leaks, f"Gate left files under TMPDIR/scratch: {leaks}\n{result.stdout}{result.stderr}"
            return result

        result = run_and_check_scratch(env)
        assert result.returncode == 0, result.stdout + result.stderr
        print(result.stdout, end="")

        # Exercise teardown on an early configuration error as well as on success.
        agent = Path(env.get("HERMES_AGENT_ROOT", "~/.hermes/hermes-agent")).expanduser().resolve()
        home = Path(tmp) / "empty-home"
        home.mkdir()
        bad_env = dict(env, HOME=str(home), USERPROFILE=str(home), HERMES_AGENT_ROOT=str(agent))
        bad_env["AODL_ROOT"] = str(home / "missing")
        result = run_and_check_scratch(bad_env)
        assert result.returncode == 1 and "AODL checkout not found" in result.stderr, (
            result.stdout + result.stderr
        )


if __name__ == "__main__":
    test_kanban_gate_leaves_scratch_empty()
    print("ok test_kanban_gate_leaves_scratch_empty")
