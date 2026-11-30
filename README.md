# Portable Agent Handoff

Carry unfinished Git work and its verification history from one coding workflow to another.

This repository starts from the runtime and test suite of [Worktree Ledger](https://github.com/archit15singh/worktree-ledger/tree/1cc0afb3ae793200242c878bb08de3001fd24cb9). The inherited CLI checkpoints work locally and can restore it in another worktree. This follow-up evaluates and builds transfer between independent clones.

## Development

Use Python 3.11 or later and Git.

```sh
python -m continuity --help
python -m unittest discover -s tests -v
```

The [delivery prompts](docs/delivery-prompts.md) define the end-to-end acceptance checks and merge loop.
