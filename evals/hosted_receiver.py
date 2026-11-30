"""Independently verify the synthetic checkpoint shared with the hosted receiver."""

import argparse
import json
import os
from pathlib import Path
import platform
import stat
import subprocess
import sys
import tempfile


def cli(*args):
    command = [sys.executable, "-m", "continuity", *map(str, args)]
    result = subprocess.run(command, capture_output=True, check=True)
    return json.loads(result.stdout)


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", required=True)
    parser.add_argument("--payload-sha256", required=True)
    args = parser.parse_args()
    repository = Path.cwd()
    with tempfile.TemporaryDirectory(prefix="portable-hosted-") as directory:
        path = Path(directory)
        source = cli("fetch-handoff", args.checkpoint, "--repository", repository, "--remote", "origin")
        bundle = path / "handoff.json"
        bundle.write_text(json.dumps(source))
        review = cli("inspect-handoff", bundle, "--repository", repository)
        check(review["payload_sha256"] == args.payload_sha256, "Payload differs from the reviewed sender export")
        check(review["paths"] == ["README.md", "portable-hosted-fixture.txt"], "Unexpected fixture paths")
        check(len(review["verification"]) == 1 and review["verification"][0]["exit"] == 0,
              "Sender verification receipt is missing")
        workspace = path / "restored"
        db = path / "receiver.sqlite"
        result = cli("--db", db, "import-handoff", bundle, "--repository", repository, "--into", workspace)
        try:
            fixture = workspace / "portable-hosted-fixture.txt"
            check(result["digest"] == source["artifact"]["sha256"], "Fingerprint differs after restore")
            check(fixture.read_bytes() == b"portable hosted receiver fixture\n", "Unexpected fixture bytes")
            check(stat.S_IMODE(fixture.stat().st_mode) == 0o755, "Executable mode was lost")
            check("Hosted handoff fixture marker." in (workspace / "README.md").read_text(), "Tracked edit was lost")
            check(not (workspace / ".env").exists(), "Excluded file is present")
            inspected = cli("--db", db, "inspect", result["task"])
            check(inspected["clean_match"] and not inspected["verification"], "Receiver evidence is inconsistent")
            print(json.dumps({
                "checkpoint": args.checkpoint,
                "payload_sha256": args.payload_sha256,
                "snapshot_sha256": result["digest"],
                "sender_os": review["verification"][0]["environment"]["os"],
                "receiver_os": platform.system(),
                "hosted_runner": os.environ.get("GITHUB_ACTIONS") == "true",
                "files_modes_and_receipt_verified": True,
            }, indent=2))
        finally:
            subprocess.run(["git", "worktree", "remove", "--force", str(workspace)],
                           cwd=repository, check=True)


if __name__ == "__main__":
    sys.exit(main())
