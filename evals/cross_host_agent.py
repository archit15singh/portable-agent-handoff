"""Fetch the reviewed public Click checkpoint, launch a receiver, and grade its edit."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

from continuity.handoff import Handoff, encoded
from continuity.transport import fetch_handoff
from continuity.workspace import git


BASE = "dd149eb3129d887a22202c3fafa5ceb0e0d7018d"
CHECKPOINT = "65890c7514b544a6b57ed3a58ed3d830"
PAYLOAD = "39992558b7974801763e726f138d7a1dfce4275936d6c6c3d8457f0196de66c4"
SNAPSHOT = "f123f4b82a48ee1a9fbebac255bdab6abc49e1f8f26b248e6e29aa587491b630"
REPRO_SHA = "c348a96c5bd61f08f98993af143bd2d708c0fce9204bb30efeb6252865311739"
MODELS = ["opencode/deepseek-v4.1-flash-free", "opencode/mimo-v2.6-flash-free"]
GRADE = """
import sys
sys.path.insert(0, "src")
import click
from click.testing import CliRunner

@click.command(context_settings={"terminal_width": 60})
@click.pass_context
def example(ctx):
    click.echo(ctx.terminal_width)

runner = CliRunner()
for options, expected in (
    ({}, "60"),
    ({"context_settings": {"terminal_width": 100}}, "100"),
    ({"terminal_width": 88}, "88"),
    ({"context_settings": {"terminal_width": 71}}, "71"),
    ({}, "60"),
):
    result = runner.invoke(example, **options)
    assert (result.exit_code, result.output) == (0, expected + "\\n"), (result.exception, options)
"""


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def trial(folder, model):
    clone = folder / "clone"
    clone.mkdir(parents=True)
    git(clone, "init", "-q")
    git(clone, "fetch", "--quiet", "--depth=1", "https://github.com/pallets/click.git", BASE)
    git(clone, "checkout", "--quiet", "--detach", "FETCH_HEAD")
    git(clone, "remote", "add", "handoffs", "https://github.com/archit15singh/portable-agent-handoff.git")
    record = fetch_handoff(clone, "handoffs", CHECKPOINT)
    handoff = Handoff.from_record(record)
    review = handoff.inspect(clone)
    require(review["payload_sha256"] == PAYLOAD and handoff.artifact["sha256"] == SNAPSHOT, "Review digest mismatch")
    require(review["paths"] == ["repro_handoff.py"] and review["saved_base"] == BASE, "Unexpected input paths or base")
    require(len(review["verification"]) == 1 and review["verification"][0]["exit"] == 1,
            "The sender's expected failing reproduction receipt is missing")
    bundle = folder / "bundle.json"
    bundle.write_bytes(encoded(record))
    restored = folder / "restored"
    log = folder / "receiver.log"
    command = [
        sys.executable, "-m", "continuity", "--db", str(folder / "receiver.sqlite"), "import-handoff", str(bundle),
        "--repository", str(clone), "--into", str(restored), "--reviewed-sha256", PAYLOAD,
        "--runtime", "opencode", "--model", model, "--timeout", "135", "--log", str(log),
    ]
    result = subprocess.run(command, capture_output=True)
    require(result.stdout, f"Import failed before launch (exit {result.returncode}): {result.stderr.decode()}")
    output = json.loads(result.stdout)
    restored_exactly = output["digest"] == SNAPSHOT and Path(output["workspace"]) == restored.resolve()
    one_worktree = git(clone, "worktree", "list", "--porcelain").count(b"worktree ") == 2
    evidence = {
        "model": model, "source_runtime": "Codex", "receiver_runtime": "OpenCode",
        "sender_os": review["verification"][0]["environment"]["os"], "receiver_os": platform.system(),
        "hosted": os.getenv("GITHUB_ACTIONS") == "true", "matched_snapshot": restored_exactly,
        "single_receiver_worktree": one_worktree, "runtime": output.get("run"),
    }
    repro = restored / "repro_handoff.py"
    unchanged = repro.is_file() and hashlib.sha256(repro.read_bytes()).hexdigest() == REPRO_SHA
    changed = set(git(restored, "diff", "--name-only", "HEAD", "--").decode().splitlines())
    untracked = set(git(restored, "ls-files", "--others", "--exclude-standard").decode().splitlines())
    allowed = changed == {"src/click/testing.py"} and untracked == {"repro_handoff.py"}
    repro_pass = unchanged and subprocess.run([sys.executable, "-B", str(repro)], cwd=restored,
                                               capture_output=True).returncode == 0
    independent_pass = subprocess.run([sys.executable, "-B", "-c", GRADE], cwd=restored,
                                      capture_output=True).returncode == 0
    evidence.update(repro_preserved=unchanged, allowed_files_only=allowed, repro_passed=repro_pass,
                    independent_behavior_passed=independent_pass)
    evidence["passed"] = (
        result.returncode == 0 and restored_exactly and one_worktree and allowed and repro_pass and independent_pass
    )
    if not evidence["passed"] and log.exists():
        # Pilot inputs and this agent trace are public. Emit only a bounded diagnostic.
        print(log.read_text(errors="replace")[-2500:], file=sys.stderr)
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", action="append", help="model to try in a fresh clone, repeat for a fallback")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="portable-cross-host-") as temporary:
        for index, model in enumerate(args.model or MODELS):
            result = trial(Path(temporary) / str(index), model)
            print(json.dumps(result, indent=2), flush=True)
            if result["passed"]:
                return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
