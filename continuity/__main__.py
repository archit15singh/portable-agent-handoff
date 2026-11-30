"""Carry unfinished Git work between agents and machines."""

import argparse
import json
import os
from pathlib import Path
import shlex
import sqlite3
import sys

from .handoff import Handoff, encoded
from .publish import publish, settle
from .runner import launch, supervise, verify
from .store import Store
from .transport import fetch_handoff, list_handoffs, publish_handoff
from .workspace import ContinuityError


def parser(prog="python -m continuity"):
    cli = argparse.ArgumentParser(prog=prog, description=__doc__)
    cli.add_argument("--db", default=os.environ.get("CONTINUITY_DB", ".continuity/tasks.sqlite"))
    commands = cli.add_subparsers(dest="action", required=True)
    start = commands.add_parser("start", help="create a task rooted at an existing Git worktree")
    start.add_argument("workspace")
    start.add_argument("--objective", required=True)

    def task_command(name, help_text, owner=True):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("task")
        if owner:
            command.add_argument("--owner", default=os.environ.get("CONTINUITY_OWNER"),
                                 help="prefer setting CONTINUITY_OWNER")
        return command

    def runtime_options(command, *, required=False):
        command.add_argument("--runtime", choices=("codex", "opencode"), required=required)
        command.add_argument("--model")
        command.add_argument("--timeout", type=int, default=180)
        command.add_argument("--log")

    checkpoint = task_command("checkpoint", "capture a recoverable workspace revision")
    checkpoint.add_argument("--include", action="append", default=[], metavar="FILE")
    checkpoint.add_argument("--note", required=True)
    for option in ("constraint", "decision", "next", "acceptance"):
        checkpoint.add_argument(f"--{option}", action="append", default=[])
    manifest = task_command("manifest", "export a versioned task description", owner=False)
    manifest.add_argument("--with-patch", action="store_true", help="include workspace contents")
    export = task_command("export-handoff", "write portable checkpoint JSON to stdout for review", owner=False)
    export.add_argument("--include-check-commands", action="store_true",
                        help="include verification argv; review for credentials before sharing")
    export.add_argument("--with-lineage", action="store_true", help="include checkpoint ancestry in a v3 bundle")
    preview = commands.add_parser("inspect-handoff", help="validate a portable checkpoint and preview its contents")
    preview.add_argument("bundle")
    preview.add_argument("--repository", required=True)
    preview.add_argument("--preview-reconcile", action="store_true", help="test application against the current HEAD")
    preview.add_argument("--show-patch", action="store_true", help="show the Git patch in the review output")
    preview.add_argument("--local-task", action="store_true", help="compare the bundle with the local task database")
    receive = commands.add_parser("import-handoff", help="restore a portable checkpoint into a new worktree")
    receive.add_argument("bundle")
    receive.add_argument("--repository", required=True)
    receive.add_argument("--into", required=True)
    receive.add_argument("--reconcile-at", metavar="PREVIEWED_HEAD", help="apply against the explicit previewed HEAD")
    receive.add_argument("--adopt", metavar="LOCAL_CHECKPOINT", help="adopt an incoming successor after review")
    receive.add_argument("--reviewed-sha256", help="confirm the exact incoming bundle used in review")
    receive.add_argument("--owner", default=os.environ.get("CONTINUITY_OWNER"),
                         help="current local owner for adoption; prefer CONTINUITY_OWNER")
    runtime_options(receive)
    send_handoff = commands.add_parser("publish-handoff", help="push an explicitly reviewed bundle to a Git remote")
    send_handoff.add_argument("bundle")
    send_handoff.add_argument("--reviewed-sha256", required=True)
    fetch = commands.add_parser("fetch-handoff", help="download portable checkpoint JSON to stdout for review")
    fetch.add_argument("checkpoint")
    listing = commands.add_parser("list-handoffs", help="discover portable checkpoint refs on a remote")
    listing.add_argument("--task", help="fetch bundle metadata and filter by task ID")
    for command in (send_handoff, fetch, listing):
        command.add_argument("--repository", required=True)
        command.add_argument("--remote", required=True)
    examine = task_command("inspect", "compare a workspace with its checkpoint", owner=False)
    examine.add_argument("--workspace")

    handoff = task_command("continue", "restore a task in an isolated worktree and transfer ownership")
    handoff.add_argument("--into", required=True)
    runtime_options(handoff)
    resume = task_command("resume-handoff", "launch an agent in the current verified task worktree")
    runtime_options(resume, required=True)

    watcher = task_command("supervise", "replace a failed or timed-out worker from its last checkpoint")
    watcher.add_argument("--first", required=True, help="shell-quoted argv, executed without a shell")
    watcher.add_argument("--replacement", required=True, help="shell-quoted argv, without a shell")
    watcher.add_argument("--into", required=True)
    watcher.add_argument("--timeout", type=int, default=180)
    watcher.add_argument("--recovery-timeout", type=int, default=180)
    watcher.add_argument("--logs", nargs=2)

    rotate = task_command("recover-owner", "recover a task if the current owner token is lost", owner=False)
    rotate.add_argument("--into", required=True)

    check = task_command("verify", "run a verification command in a disposable copy of the checkpoint")
    check.add_argument("--command", required=True, help="shell-quoted argv, executed without a shell")
    check.add_argument("--timeout", type=int, default=120)
    check.add_argument("--log")

    send = task_command("publish", "publish a verified checkpoint to a loopback service")
    send.add_argument("--endpoint", required=True)
    send.add_argument("--name", required=True)
    send.add_argument("--evidence", required=True)
    recover = task_command("reconcile", "look up an operation using the current owner")
    recover.add_argument("operation")
    recover.add_argument("--retry-absent", action="store_true")
    task_command("operations", "list operation IDs and dispositions for this task", owner=False)
    return cli


def launch_in_workspace(args, result, prepare):
    try:
        result["run"] = launch(args.runtime, prepare(), args.model, args.timeout, args.log)
    except (ContinuityError, OSError, ValueError) as error:
        result["run"] = {"exit_code": 2, "error": str(error)}
    return result, result["run"]["exit_code"]


def execute(args, store):
    if args.action == "publish-handoff":
        return publish_handoff(args.repository, args.remote, Handoff.read(args.bundle), args.reviewed_sha256), 0
    if args.action == "fetch-handoff":
        return fetch_handoff(args.repository, args.remote, args.checkpoint), 0
    if args.action == "list-handoffs":
        return list_handoffs(args.repository, args.remote, task=args.task), 0
    if args.action == "inspect-handoff":
        bundle = Handoff.read(args.bundle)
        result = bundle.inspect(args.repository, preview_reconcile=args.preview_reconcile,
                                show_patch=args.show_patch)
        if args.local_task:
            result["adoption"] = store.inspect_adoption(bundle)
        return result, 0
    if args.action == "import-handoff":
        if args.runtime and args.reviewed_sha256 is None:
            raise ContinuityError("Agent launch requires --reviewed-sha256 from the preview")
        result = store.import_handoff(Handoff.read(args.bundle), args.repository, args.into,
                                      reconcile_base=args.reconcile_at, adopt=args.adopt,
                                      reviewed_sha256=args.reviewed_sha256, owner_token=args.owner)
        if args.runtime and not result["already_imported"]:
            return launch_in_workspace(args, result, lambda: store.launch_context(result["task"], result["token"]))
        return result, 0
    if args.action == "start":
        return store.create(args.workspace, args.objective), 0
    task = args.task
    if args.action == "inspect":
        return store.inspect(task, args.workspace), 0
    if args.action == "manifest":
        return store.manifest(task, with_patch=args.with_patch), 0
    if args.action == "export-handoff":
        manifest = store.manifest(task, with_patch=True, with_check_commands=args.include_check_commands,
                                  with_lineage=args.with_lineage)
        return Handoff.export(manifest, with_check_commands=args.include_check_commands,
                              with_lineage=args.with_lineage).record, 0
    if args.action == "operations":
        with store.connection() as conn:
            store.task(conn, task)
            rows = conn.execute("SELECT id, status FROM operation WHERE task=? ORDER BY rowid", (task,))
            return [dict(row) for row in rows], 0
    if args.action == "recover-owner":
        recovery = os.environ.get("CONTINUITY_RECOVERY_KEY")
        if not recovery:
            raise ContinuityError("Set CONTINUITY_RECOVERY_KEY to the operator recovery key")
        return store.recover_owner(task, recovery, args.into), 0
    token = args.owner
    if not token:
        raise ContinuityError("Set CONTINUITY_OWNER to the current owner token")
    if args.action == "checkpoint":
        context = {
            "constraints": args.constraint, "decisions": args.decision,
            "next_actions": args.next, "acceptance": args.acceptance,
        }
        return store.checkpoint(task, token, args.include, args.note, context), 0
    if args.action == "continue":
        result = store.takeover(task, token, args.into)
        if args.runtime:
            return launch_in_workspace(args, result, lambda: result)
        return result, 0
    if args.action == "resume-handoff":
        result = store.launch_context(task, token)
        prompt = result.pop("prompt")
        return launch_in_workspace(args, result, lambda: {**result, "prompt": prompt})
    if args.action == "supervise":
        result = supervise(store, task, token, shlex.split(args.first), shlex.split(args.replacement),
                           args.into, args.timeout, args.recovery_timeout, args.logs)
        return result, result.get("replacement", result["initial"])["exit_code"]
    if args.action == "verify":
        result = verify(store, task, token, shlex.split(args.command), args.timeout, args.log)
        return result, result["exit_code"]
    if args.action == "publish":
        result = publish(store, task, token, args.endpoint, args.name, args.evidence)
    else:
        result = settle(store, task, token, args.operation, retry_absent=args.retry_absent)
    return result, 0 if result["status"] == "confirmed" else 3


def main():
    executable = Path(sys.argv[0]).stem
    prog = executable if executable in {"checkpoint-ferry", "continuity"} else "python -m continuity"
    args = parser(prog).parse_args()
    try:
        stateless = args.action in {"publish-handoff", "fetch-handoff", "list-handoffs"} or (
            args.action == "inspect-handoff" and not args.local_task
        )
        result, status = execute(args, None if stateless else Store(args.db))
    except (ContinuityError, OSError, ValueError, sqlite3.Error) as error:
        print(json.dumps({"error": str(error)}), file=sys.stderr)
        return 2
    if args.action in {"export-handoff", "fetch-handoff"}:
        print(encoded(result).decode())
    else:
        print(json.dumps(result, indent=2))
    return status if status >= 0 else 128 - status


if __name__ == "__main__":
    sys.exit(main())
