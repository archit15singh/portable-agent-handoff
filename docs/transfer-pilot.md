# Pilot on unfinished Git work

The first comparison used disposable repositories and synthetic inputs. The sender had a base commit, staged and unstaged changes, a selected untracked reproduction, an ignored dummy credential, and a pending decision. Compare file bytes and modes, receipt availability, and receiver warnings. Times in the baseline output are descriptive.

| Workflow | Observed outcome |
| --- | --- |
| Manual Git patch, copy of selected files, and brief | Recovered exact tracked and selected files in 3/3 fixtures. All excluded the dummy credential. The operator supplied the review and check history. |
| Worktree Ledger | Local restore preserved all selected files in 3/3 and exported a receipt bound to each fingerprint. Each independent receiver database returned `Unknown task`. The baseline CLI has no import command. |
| Entire 0.13.5 and the session handoff workflow | The synthetic Codex turn created the expected files and passed the assertion. Entire's repo hooks required Codex approval. We attached that session explicitly to an empty, disposable branch commit and fetched the branch and its dedicated checkpoint ref into a second clone. The receiver read the transcript and pending decision using `entire checkpoint explain --transcript`. Neither unfinished file appeared in the receiver. `entire session resume` pointed to native Codex resume. It reused the sender's local log on this host. |
| Cross Agent Handoff | Its standalone helper passed validation on the sender. With the same handoff note in a clone, it flagged both changed or missing files. The injection helper returned the correct pending decision. The operator still needed to move the working files. |

Manual and Ledger ran over text, binary, and executable fixtures. Vendor workflows were exercised on a representative text case with the same shape. This pilot measures the tested workflows. It does not rank agents or establish a live two-host agent continuation result.

```sh
python -m evals.transfer_baseline
```

Pinned sources and vendor commands:

- Entire release [v0.13.5](https://github.com/entireio/cli/releases/tag/v0.13.5) and [session handoff skill](https://github.com/entireio/skills/blob/af6cd3fce1852a7214c43bbf64315900196ad4ee/skills/session-handoff/SKILL.md). In a disposable repo, run `entire enable --agent codex --local --telemetry=false --skip-push-sessions`. Produce the synthetic edit with Codex. Use the documented `session attach` fallback for unapproved hooks, then fetch the scratch branch and checkpoint ref into another clone. Read the transcript through Entire and grade the destination files independently.
- [Cross Agent Handoff at 794b5ab](https://github.com/kristianrolando/cross-agent-handoff/tree/794b5abd14f1754c13a8c2433e6a8fe4efab7bcd). Run its `handoff.py init`, populate the required note and two observed file hashes, and run `check` in the source and again in a fresh clone after copying the note. Run `inject.py` to read the next step.

**Decision.** Add independent-clone import to the existing Ledger checkpoint workflow. The manual control establishes exact recovery as the bar. The product needs to preserve the observed receipt while removing the manual file and state assembly.
