# Delivery prompts

## Goal prompt

Build and verify the portable coding-work handoff end to end, publish it in a public GitHub repository, and land it through incrementally verified pull requests. Write and run the goal and execution-loop prompts. Compare existing workflows first, deliver and test portable checkpoint restore and drift-aware continuation, and evaluate the Git transport and second-host validation gates.

Completion requires a reproducible manual baseline, a recorded comparison against the pinned alternatives, a working handoff to an independent clone with its own database, exact and drifted restore cases, an independent grade on a continuation attempt, and reproducible end-user instructions on the merged default branch. Prove reviewed Git transport if the comparison and delivery requirement call for it. Record the actual host and runtime for each trial. Label failed or unavailable scenarios and retry meaningful recoveries.

## Execution-loop prompt

1. Fetch the current default branch. Read the last merged PR and remaining acceptance gates. Select the first unfinished increment with an independent check.
2. Make the smallest related change on a topic branch. Use disposable repos, synthetic changes, and test data safe for a public repository.
3. Exercise the public command and relevant failure cases. Run the full suite, inspect the entire diff, and check the exact publication payload. Fix failed checks before advancing.
4. Commit with the reason and open a public PR with behavior, verification, and known limits. Wait for CI on the intended head, squash-merge, and confirm the merge and checks on the default branch.
5. Record the branch, commit, PR, observed evidence, and remaining gates in the working checkpoint. Immediately take the next increment. Treat optional refinements as lower priority than a broken user path.
6. From a clean checkout of the final revision, follow the public instructions and grade the full workflow. Finish only after the goal gates are verified or an external blocker is demonstrated and the independent work is complete.

Run this loop in the same active goal. One cycle should produce one reviewable PR and a verification result.
