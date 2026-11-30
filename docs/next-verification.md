# Repeatable handoff verification

## Automated release gates

Use `python -m unittest discover -s tests -v` for the deterministic suite. It covers two existing databases passing the same task A → B → A → B, multiple saves before a return, one winner during concurrent adoption, safe retries, unsaved or divergent work, and historic receipt fingerprints. The runtime stub verifies that guided import launches once in the imported worktree and can explicitly retry there after a failed launch.

## Representative cross-host agent pilot

The source agent was Codex CLI 0.170.0 on macOS. It wrote a failing reproduction on the pinned public [Click revision](https://github.com/pallets/click/tree/dd149eb3129d887a22202c3fafa5ceb0e0d7018d). The sender verified the expected failure and published a v3 bundle containing the reproduction, its receipt, and the pending implementation task. The saved commit, payload digest, and reproduction file digest are pinned in the pilot script.

The GitHub-hosted receiver installs OpenCode 2.1.2, checks out the same Click base, fetches and reviews the published checkpoint, and imports and launches in one worktree. The grader, stored outside the agent workspace, checks the exact reproduction bytes, limits the edit to `src/click/testing.py`, and tests default width, invocation-specific widths, and the existing direct keyword path. The fixture leaves all commits and publishing to the operator.

With working access to the OpenCode models, run:

```sh
python -m evals.cross_host_agent
```

The JSON receipt reports restore integrity, runtime exit, and behavioral grading separately. [Hosted pilot workflow](https://github.com/archit15singh/portable-agent-handoff/actions/workflows/cross-host-agent.yml)

## Operator comparison

Compare manual Git plus a brief with the guided transfer on two similar public tasks. Alternate which workflow each participant uses first. Start with the same concrete unfinished files and brief. Grade restored bytes and final behavior independently. Record hands-on time, elapsed time, commands, retries, and interventions. Report outcomes by workflow and keep mechanical verification separate from human timing.
