# Portable Agent Handoff

Carry unfinished Git work and its verification history from one coding workflow to another.

This repository starts from the runtime and test suite of [Worktree Ledger](https://github.com/archit15singh/worktree-ledger/tree/1cc0afb3ae793200242c878bb08de3001fd24cb9). The inherited CLI checkpoints work locally and can restore it in another worktree. This follow-up evaluates and builds transfer between independent clones.

## Development

Use Python 3.11 or later and Git.

```sh
python -m pip install .
continuity --help
python -m unittest discover -s tests -v
```

The [delivery prompts](docs/delivery-prompts.md) define the end-to-end acceptance checks and merge loop.

## Transfer a checkpoint between clones

Use a separate receiver database and an unused worktree path. The receiver clone needs the saved base commit.

1. On the sender, use `continuity --db sender.sqlite start /path/to/source --objective "Continue the change"`. Keep the returned owner token and recovery key private. Set `CONTINUITY_OWNER` to the token for the checkpoint command.
2. Save selected work with `continuity --db sender.sqlite checkpoint TASK --include repro.dat --note "What remains"`. Repeat `--include` for each selected untracked file.
3. Optionally record a check with `continuity --db sender.sqlite verify TASK --command 'python -m unittest'`. Export with `continuity --db sender.sqlite export-handoff TASK > handoff.json`.
4. Review the notes and patch before sending the file. The patch is base64-encoded Git data under `artifact.git_binary_patch_base64`. It can contain source code and data from changed tracked files. The export carries sender-reported verification, without local ownership or recovery credentials.
   Add `--include-check-commands` to opt in to the actual verification arguments. Review the arguments and any paths before sharing.
5. On the receiver, run `continuity inspect-handoff handoff.json --repository /path/to/receiver-clone`. Restore with `continuity --db receiver.sqlite import-handoff handoff.json --repository /path/to/receiver-clone --into /path/to/new-worktree`. Save the new token and recovery key privately before continuing.

Use `export-handoff TASK --with-lineage` to include checkpoint ancestry and historical verification in a v3 bundle. The default export still supports earlier receivers. When starting a new checkpoint for a repeated handoff, choose the lineage format before publishing its immutable ref.

Import restores the saved commit into a fresh, detached worktree and checks the result against the original fingerprint. It leaves the clone's current branch in place. Imported test results are historical assertions from the sender. Verify locally with the new owner token when current evidence is required.

### Restore after the receiver branch moved

The preview shows the saved base, the receiver's current HEAD, and overlapping paths. Exact import still restores the saved revision. To check whether the unfinished work can apply to the receiver's HEAD, run:

```sh
continuity inspect-handoff handoff.json --repository /path/to/receiver-clone --preview-reconcile
```

If the result is `clean`, pass the reported `destination_base` to `import-handoff --reconcile-at HEAD_FROM_PREVIEW`. If the branch has moved again, preview again. Conflicts are reported without modifying the clone or creating the requested worktree. A clean reconciliation creates a new checkpoint fingerprint. The sender's receipts retain the original fingerprint and the recipient can run fresh checks.

### Share a reviewed bundle through Git

Use a named remote that supports custom refs. Git transport shares the whole bundle, including its patch. Read the notes and decode and review the patch before publishing. The publication check also scans changed file contents and metadata for common credential patterns. Review is still necessary because the scanner covers a limited set of patterns.

```sh
continuity inspect-handoff handoff.json --repository /path/to/source --show-patch
continuity publish-handoff handoff.json --repository /path/to/source --remote origin \
  --reviewed-sha256 PAYLOAD_SHA256_FROM_INSPECTION

continuity list-handoffs --repository /path/to/clone --remote origin
continuity fetch-handoff CHECKPOINT --repository /path/to/clone --remote origin > handoff.json
```

Each checkpoint lives under `refs/portable-handoffs/`. Repeating publication with the same payload is safe. Save a new checkpoint before publishing revised evidence. Publication refuses to replace a checkpoint ID with different content. Fetch the saved code base through your ordinary Git workflow and use `inspect-handoff` before importing. Remote readers can retain any shared bundle.

### Return a task to a database that already knows it

Export the sending checkpoint with `--with-lineage`. On the receiving machine, review the bundle and its relationship to the current local task.

```sh
continuity --db receiver.sqlite inspect-handoff handoff.json --repository /path/to/clone --local-task --show-patch
```

When `adoption.state` is `successor` and `local_workspace_matches` is true, use the current local owner token and the checkpoint and digest shown during review.

```sh
continuity --db receiver.sqlite import-handoff handoff.json --repository /path/to/clone \
  --into /path/to/new-worktree --adopt LOCAL_CHECKPOINT --reviewed-sha256 PAYLOAD_SHA256
```

The old worktree stays available, and adoption returns new local credentials. Each database manages its own ownership. If the branch advanced, you can combine adoption with a previewed `--reconcile-at` commit. The reconciled checkpoint keeps the incoming snapshot in its ancestry.

### Launch from the worktree you just verified

Use `list-handoffs --task TASK` with your repository and remote to find checkpoints for a known task. Fetch the selected checkpoint and inspect the bundle to review its notes, patch, and digest. Then add an agent to the import command.

```sh
continuity --db receiver.sqlite import-handoff handoff.json --repository /path/to/clone \
  --into /path/to/agent-worktree --reviewed-sha256 PAYLOAD_SHA256 --runtime opencode
```

For a returning task, add `--adopt LOCAL_CHECKPOINT` and set the current local owner token. The agent starts in the imported worktree. A repeated import reports the existing arrival. If the runtime fails, retain the returned local credentials and use `continuity --db receiver.sqlite resume-handoff TASK --runtime opencode` with the current owner token. Review or checkpoint any files the first agent changed before trying again.

See [the representative cross-host pilot](docs/next-verification.md) for the reproduction and grading procedure.
