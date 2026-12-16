# Agent rules

Shared rules for every coding agent in this repo (Claude Code, the Grok terminal, Grok Build). `CLAUDE.md` only imports this file, so edit the rules here.

## What this is

The DamSafety QGIS plugins (QGIS 3.28 LTR to QGIS 4) for dam-break hazard classification under the North Dakota Dam Safety Standards. This is the live line of the ND suite; `nd_hazard` is a frozen fork of it.

## Build and test

- Fast QGIS-free checks: `python3 tools/ci_checks.py`, then the individual `python3 tools/test_*.py` and `python3 DamSafety_*/tests/test_*.py` scripts listed in `.github/workflows/ci.yml`.
- Tests that need QGIS run in CI under the QGIS workflows; run them locally only with a QGIS Python environment.
- CI fails if any `__pycache__` or `.pyc` file is tracked.

## Branches and pull requests

- Never commit to `main` or push to it. Every change lands through a pull request that PierreD reviews. Don't merge pull requests yourself.
- The folder you are working in picks your branch prefix:
  - `C:\Workspaces\agents\claude\...` uses `claude/<task>`
  - `C:\Workspaces\agents\grok-bot\...` uses `grok-bot/<task>`
  - `C:\Workspaces\agents\grok-build\...` uses `grok-build/<task>`
  - Cloud Grok Build sessions keep the `cursor/...` branch names they are given.
- Start each task from fresh `main`: `git fetch origin` then `git switch -c <prefix>/<task> origin/main`.
- Push when a piece of work is done: `git push -u origin <branch>`. Work that is only on the PC is not backed up.
- Stay in your own folder. Don't edit `C:\Workspaces\localrepo` (it stays on `main` as the source for the worktrees) or another agent's folder.

## Hygiene

- Don't commit secrets, credentials, build output, or `__pycache__` / `.pyc` files.
- Run the tests that cover what you changed before you push, and say in the pull request what you ran.
