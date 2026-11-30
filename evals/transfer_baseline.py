"""Compare portable file recovery on the same disposable Git fixtures."""

import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time

from continuity.workspace import git


FIXTURES = {
    "text": ("src.txt", b"base\n", b"staged\n", b"final tracked text\n", b"selected text\n", 0o644),
    "binary": ("asset.bin", b"\0base", b"\0staged", b"\0final", b"\0selected", 0o644),
    "executable": ("script.sh", b"#!/bin/sh\n", b"#!/bin/sh\nexit 1\n",
                   b"#!/bin/sh\nexit 0\n", b"#!/bin/sh\ntrue\n", 0o755),
}
SELECTED = "repro"
IGNORED = "dummy.env"
NOTE = "Decide how empty input should behave."


def cli(db, *args, owner=None, allow_error=False):
    env = dict(os.environ)
    if owner:
        env["CONTINUITY_OWNER"] = owner
    result = subprocess.run([sys.executable, "-m", "continuity", "--db", str(db), *map(str, args)],
                            env=env, capture_output=True, check=not allow_error)
    return result.returncode, json.loads(result.stdout or result.stderr)


def fixture(folder, case):
    path, base, staged, edited, extra, mode = FIXTURES[case]
    source = folder / "source"
    source.mkdir(parents=True)
    git(source, "init", "-q", "-b", "main")
    git(source, "config", "user.name", "Handoff Pilot")
    git(source, "config", "user.email", "pilot@example.invalid")
    (source / ".gitignore").write_text(f"{IGNORED}\n")
    (source / path).write_bytes(base)
    git(source, "add", ".")
    git(source, "commit", "-qm", "Create baseline")
    (source / path).write_bytes(staged)
    git(source, "add", path)
    (source / path).write_bytes(edited)
    (source / SELECTED).write_bytes(extra)
    (source / SELECTED).chmod(mode)
    (source / IGNORED).write_text("synthetic-excluded-marker\n")
    return source


def grade(destination, case):
    path, _, _, edited, extra, mode = FIXTURES[case]
    return {
        "tracked_exact": (destination / path).read_bytes() == edited,
        "selected_exact": (destination / SELECTED).is_file()
        and (destination / SELECTED).read_bytes() == extra
        and stat.S_IMODE((destination / SELECTED).stat().st_mode) == mode,
        "ignored_excluded": not (destination / IGNORED).exists(),
    }


def manual(source, folder, case):
    start = time.monotonic()
    clone = folder / "manual"
    git(source, "clone", "-q", "--no-local", str(source), str(clone))
    patch = git(source, "diff", "--binary", "--full-index", "HEAD")
    git(clone, "apply", "-", data=patch)
    shutil.copy2(source / SELECTED, clone / SELECTED)
    return {**grade(clone, case), "seconds": round(time.monotonic() - start, 3)}


def ledger(source, folder, case):
    db = folder / "sender.sqlite"
    _, task = cli(db, "start", source, "--objective", "Resume fixture")
    owner = task["token"]
    cli(db, "checkpoint", task["task"], "--note", NOTE, "--include", SELECTED, owner=owner)
    cli(db, "verify", task["task"], "--command", 'python3 -c "from pathlib import Path; assert Path(\'repro\').is_file()"',
        owner=owner)
    _, payload = cli(db, "manifest", task["task"], "--with-patch")
    _, replacement = cli(db, "continue", task["task"], "--into", folder / "local", owner=owner)
    status, unavailable = cli(folder / "receiver.sqlite", "manifest", task["task"], allow_error=True)
    return {"same_repository": grade(Path(replacement["workspace"]), case),
            "has_snapshot_receipt": payload["verification"][0]["snapshot_sha256"] == payload["artifact"]["sha256"],
            "independent_db_status": status, "independent_db_message": unavailable["error"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="portable-benchmark-") as directory:
        records = {}
        for case in FIXTURES:
            folder = Path(directory) / case
            source = fixture(folder, case)
            records[case] = {"manual": manual(source, folder, case), "worktree_ledger": ledger(source, folder, case)}
        print(json.dumps(records, indent=2))


if __name__ == "__main__":
    main()
