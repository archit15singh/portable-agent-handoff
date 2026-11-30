# Checkpoint Ferry

Pick up unfinished Git work in another clone, with another coding agent, or on another machine. Checkpoint Ferry carries the actual changes, the files you select, a handoff note, and the checks you recorded. The recipient can inspect the bundle, restore it into a fresh worktree, and send the next checkpoint back under the same task ID.

Use it when a branch and a chat summary would leave the next person rebuilding the working state.

## Install

Requires Python 3.11+ and Git. Use an active virtual environment.

```sh
python -m pip install 'git+https://github.com/archit15singh/checkpoint-ferry.git'
checkpoint-ferry --help
```

Install Codex CLI or OpenCode on the receiving machine if you want Checkpoint Ferry to launch it. The `continuity` command also works with existing scripts.

## Try a handoff locally

This creates two disposable Git clones with separate databases. It saves one tracked edit and one selected untracked file, then restores both in a new worktree.

```sh
demo=$(mktemp -d)
git init -q -b main "$demo/source"
printf 'draft\n' > "$demo/source/change.txt"
git -C "$demo/source" add change.txt
git -C "$demo/source" -c user.name=Demo -c user.email=demo@example.invalid commit -qm 'Add draft'
git clone -q "$demo/source" "$demo/receiver"

printf 'ready\n' > "$demo/source/change.txt"
printf 'Review the draft wording.\n' > "$demo/source/notes.txt"

json_field() {
  python -c 'import json,sys; print(json.load(sys.stdin)[sys.argv[1]])' "$1"
}
started=$(checkpoint-ferry --db "$demo/sender.sqlite" start "$demo/source" --objective 'Finish the draft')
task=$(printf '%s' "$started" | json_field task)
owner=$(printf '%s' "$started" | json_field token)
unset started

CONTINUITY_OWNER="$owner" checkpoint-ferry --db "$demo/sender.sqlite" checkpoint "$task" \
  --include notes.txt --note 'Review notes.txt before polishing change.txt.'
CONTINUITY_OWNER="$owner" checkpoint-ferry --db "$demo/sender.sqlite" verify "$task" \
  --command 'grep -Fx ready change.txt'
unset owner

checkpoint-ferry --db "$demo/sender.sqlite" export-handoff "$task" --with-lineage > "$demo/handoff.json"
checkpoint-ferry inspect-handoff "$demo/handoff.json" --repository "$demo/receiver" --show-patch
checkpoint-ferry --db "$demo/receiver.sqlite" import-handoff "$demo/handoff.json" \
  --repository "$demo/receiver" --into "$demo/restored"

cat "$demo/restored/change.txt" "$demo/restored/notes.txt"
```

The last command prints `ready` and `Review the draft wording.` Keep the returned owner token and recovery key private when continuing a real task.

## Use it on a project

- **Launch an agent.** Review the patch and the `payload_sha256` printed by `inspect-handoff`. Add `--reviewed-sha256 <digest> --runtime opencode` to `import-handoff`, or select `codex`. The agent starts in the worktree that was just restored and checked. Use `resume-handoff TASK --runtime opencode` with the local owner token to retry a failed launch.
- **Send the task back.** Save a new checkpoint and export with `--with-lineage`. The recipient runs `inspect-handoff --local-task` with their database. When it shows a successor and the local workspace matches, the recipient uses their local owner token with `import-handoff --adopt <local-checkpoint> --reviewed-sha256 <digest>`. The old worktree remains available.
- **Handle a branch that moved.** Exact import uses the saved base commit. Run `inspect-handoff --preview-reconcile` to try the patch against the receiver's current HEAD. After a clean preview, pass that commit to `import-handoff --reconcile-at <commit>`. Sender checks stay attached to their original snapshot.
- **Share through Git.** A named remote with custom-ref support can carry the bundle. Use `publish-handoff` with the reviewed digest, `list-handoffs --task TASK` to find it, and `fetch-handoff` to download it. Review the code and notes before publishing. Anyone with access to that remote can retain the bundle.

The receiving clone needs the saved Git base. Checkpoints capture working file contents and selected untracked files. Raw agent transcripts and local credentials stay outside the bundle. A sender's check receipt is historical evidence. Run `verify` on the receiving snapshot when you need a fresh result.

## Evidence and development

A live pilot carried a failing Click reproduction from Codex on macOS to OpenCode on GitHub-hosted Linux. The receiver restored the exact checkpoint and completed the fix in one worktree. An independent grader checked the result. [Pilot and reproduction](docs/next-verification.md)

Checkpoint Ferry grew out of the Worktree Ledger research prototype. [Worktree Ledger](https://github.com/archit15singh/worktree-ledger)

Run `python -m unittest discover -s tests -v` from a checkout. [Roadmap](docs/roadmap.md)
