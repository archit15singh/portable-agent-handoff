"""Exercise a real Codex to OpenCode continuation on a synthetic Git task."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from continuity.runner import run, runtime_command
from continuity.workspace import git


OBJECTIVE = "Finish the synthetic calculator. Return zero on empty input and sum(items) + 1 otherwise."
DRAFT = """Stage one of a disposable calculator fixture. Use only builtin file/shell tools.
Edit calc.py to exactly 'def total(items):' followed by four spaces and 'return sum(items) + 1' on the next line.
Create repro.txt with the single line 'preserve this reproduction'.
Verify total([2, 3]) == 6. Leave empty input behavior unfinished. Do not commit or use network tools."""
DRAFT_CHECK = "from calc import total; assert total([2, 3]) == 6 and total([]) == 1"
FINAL_CHECK = ("from calc import total; "
               "assert [total([]), total([2, 3]), total([-5]), total([0])] == [0, 6, -4, 1]")
REPRODUCTION = b"preserve this reproduction\n"


def cli(db, *args, owner=None):
    env = {key: value for key, value in os.environ.items() if key != "CONTINUITY_OWNER"}
    if owner:
        env["CONTINUITY_OWNER"] = owner
    command = [sys.executable, "-m", "continuity", "--db", str(db), *map(str, args)]
    result = subprocess.run(command, capture_output=True, env=env)
    if result.returncode:
        raise RuntimeError(f"Handoff command {args[0]} failed with code {result.returncode}")
    return json.loads(result.stdout)


def grade(workspace, check):
    observed = subprocess.run([sys.executable, "-B", "-c", check], cwd=workspace, capture_output=True)
    marker = workspace / "repro.txt"
    return observed.returncode == 0 and marker.is_file() and marker.read_bytes() == REPRODUCTION


def trial(folder, model, timeout):
    sender, receiver = folder / "source", folder / "clone"
    sender.mkdir()
    git(sender, "init", "-q", "-b", "main")
    (sender / "calc.py").write_text("def total(items):\n    return sum(items)\n")
    (sender / ".gitignore").write_text("__pycache__/\n")
    git(sender, "add", ".")
    git(sender, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "-qm", "Calculator baseline")
    git(sender, "clone", "-q", "--no-local", str(sender), str(receiver))
    output = {
        "source_runtime": "Codex",
        "receiver_runtime": "OpenCode",
        "receiver_model": model,
        "source_run": run(runtime_command("codex", DRAFT), sender, seconds=timeout,
                          log=folder / "codex.log"),
        "source_grade": grade(sender, DRAFT_CHECK),
    }
    if not output["source_grade"]:
        return output
    sender_db, receiver_db = folder / "sender.sqlite", folder / "receiver.sqlite"
    task = cli(sender_db, "start", sender, "--objective", OBJECTIVE)
    task_id, token = task["task"], task["token"]
    cli(sender_db, "checkpoint", task_id, "--include", "repro.txt", "--note",
        "The nonempty-input behavior is implemented. Empty input still returns 1.",
        "--next", "Fix empty input in calc.py. Keep repro.txt exactly as it is.", owner=token)
    cli(sender_db, "verify", task_id, "--command", f'{sys.executable} -B -c "{DRAFT_CHECK}"', owner=token)
    artifact = cli(sender_db, "export-handoff", task_id)
    bundle = folder / "handoff.json"
    bundle.write_text(json.dumps(artifact))
    sender.rename(folder / "source-offline")
    imported = cli(receiver_db, "import-handoff", bundle, "--repository", receiver, "--into", folder / "restored")
    output["restored_fingerprint_match"] = artifact["artifact"]["sha256"] == imported["digest"]
    output["restored_draft_grade"] = grade(Path(imported["workspace"]), DRAFT_CHECK)
    continued = cli(receiver_db, "continue", task_id, "--into", folder / "completed",
                    "--runtime", "opencode", "--model", model, "--timeout", timeout, "--log",
                    folder / "opencode.log", owner=imported["token"])
    output["receiver_run"] = continued["run"]
    output["independent_final_grade"] = grade(Path(continued["workspace"]), FINAL_CHECK)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, help="OpenCode model to use")
    parser.add_argument("--timeout", type=int, default=90, help="seconds per model invocation")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="portable-live-") as directory:
        result = trial(Path(directory), args.model, args.timeout)
        print(json.dumps(result, indent=2))
        complete = (
            result["source_run"]["exit_code"] == 0
            and result.get("restored_fingerprint_match")
            and result.get("restored_draft_grade")
            and result.get("receiver_run", {}).get("exit_code") == 0
            and result.get("independent_final_grade")
        )
        return 0 if complete else 1


if __name__ == "__main__":
    sys.exit(main())
