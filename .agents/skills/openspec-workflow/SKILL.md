---
name: openspec-workflow
description: 当新增功能、改变模块行为、调整API/数据模型/架构，或需要创建、实施、验证、归档OpenSpec变更时使用。
---

# OpenSpec workflow integration

## Important
This skill coordinates the project with the official OpenSpec skills. It does not copy or replace OpenSpec-managed `openspec-*` skills. Use the installed official skills (in Codex, commonly `$openspec-propose`, `$openspec-apply-change`, `$openspec-verify-change`, `$openspec-archive-change`) according to the installed version and CLI help.

## Steps
1. Check `openspec --version`, `openspec list`, project `openspec/config.yaml`, and `.agents/skills/openspec-*` availability. Do not assume a version or command syntax.
2. For meaningful behavior changes, create or update a change proposal, design, delta specs, and tasks using the official current schema.
3. Keep `MASTER_TODO.md` as the milestone roadmap; OpenSpec tasks are change-level implementation detail; `DEVELOPMENT_PROGRESS.md` is a status/checkpoint index. Do not duplicate the same detailed checklist in all three.
4. Mark only verified current behavior in `openspec/specs/`. Planned behavior belongs in an active change, not baseline specs.
5. Implement tasks, run acceptance tests, verify the change, then archive only after acceptance. Do not archive incomplete or blocked work.
6. Small internal refactors or isolated bug fixes may use a focused Git/task record without a full proposal when behavior/specs do not change.

## Acceptance
- OpenSpec CLI/schema version recorded.
- Change links to requirements and tests.
- Baseline specs reflect only verified behavior.
- No duplicate OpenSpec skills are manually created under official names.
