---
name: git-workflow
description: 当准备提交代码、管理分支、检查差异、处理冲突或保存开发检查点时使用。
---

# Git change-control workflow

## Steps
1. Start with `git status --short --branch` and inspect the diff. Identify user changes and untracked files.
2. Never run `git reset --hard`, `git clean -fdx`, force-push, or mass-delete unless explicitly authorized for the exact scope.
3. Keep commits focused and tied to a MASTER_TODO task and, where applicable, an OpenSpec change.
4. Before commit, run relevant tests and `git diff --check`; inspect staged diff and verify no secrets, `.env`, `.secrets`, database files, caches, virtual environments, or generated large artifacts are staged.
5. Use meaningful messages containing task ID and outcome. Do not push remotely unless explicitly requested.
6. If interrupted, leave a clean or clearly documented working tree and update `DEVELOPMENT_PROGRESS.md` with the next safe action.

## Acceptance
- No user work is overwritten.
- No credentials or private data are committed.
- Each commit is reviewable and traceable to a task.
- Failed tests are not hidden by commit metadata.
