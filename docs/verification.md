# End-to-end verification

## Live Codex → OpenCode

On 2026-11-30, Codex CLI 0.170.0 produced a synthetic calculator draft and its untracked reproduction. Worktree Ledger exported the checkpoint and restored it in an independent clone and database after the sender checkout was moved out of reach. The computed fingerprint and both draft cases matched. OpenCode 2.1.2 with `opencode/deepseek-v4.1-flash-free` continued from the checkpoint and finished the work. A grader outside the workspace checked empty input, positive input, negative input, zero input, and the exact reproduction bytes. The initial run took 22 seconds and the receiver took 30 seconds on that run.

```sh
python -m evals.live_transfer --model opencode/deepseek-v4.1-flash-free
```

Two runs of this synthetic case passed. The repeat took roughly 21 seconds for the sender and 20 seconds for the receiver. The trial requires working model access for both local CLIs.

## Hosted receiver

The synthetic public fixture adds a line to the README and selects one executable untracked text file. The sender also creates an excluded dummy environment file. The local macOS sender published the reviewed bundle to the project's custom checkpoint ref and confirmed an identical retry. The hosted workflow fetches the fixture over HTTPS. It imports into a fresh worktree and database and checks the review digest, restored fingerprint, file contents and executable mode, sender receipt, and excluded file.

The GitHub-hosted Linux receiver passed those checks against the macOS sender's checkpoint. The workflow is reproducible without model credentials. The agent continuation and hosted file transfer are separate trials. [Hosted run](https://github.com/archit15singh/portable-agent-handoff/actions/runs/46394915756/job/141766362609)
