# AQS Autonomous Development Controller

## What is implemented
- A versioned task queue in `.github/aqs-queue.json`.
- A deterministic dependency-aware planner in `scripts/dev_controller.py`.
- A GitHub Actions workflow that validates the queue and publishes a checkpoint artifact on a schedule or manual dispatch.
- Explicit safety policy: synthetic data only, no paid API calls, no live trading, no automatic PR merge.

## Important execution boundary
This controller is currently a **planner and checkpoint mechanism**, not an autonomous coding agent. GitHub Actions can run deterministic scripts and tests, but it cannot author implementation code by itself. To obtain unattended code implementation, the repository owner must provision a trusted self-hosted runner with a coding agent (for example Codex CLI) and narrowly scoped credentials. That runner must:
1. use an isolated ephemeral workspace;
2. receive only the selected task and repository instructions;
3. have no real-market credentials or broker access;
4. operate on a feature branch, never directly on `main`;
5. run tests and security scans;
6. open a PR, never auto-merge;
7. stop on authorization, secrets, destructive operations, or unresolved architectural conflicts.

Do not put personal access tokens or model API keys in repository files. Use GitHub Actions secrets/environment protection only after the owner explicitly configures them.

## How to use
- Scheduled planner: runs every six hours and uploads a checkpoint artifact.
- Manual planner: Actions -> AQS Autonomous Development Planner -> Run workflow.
- Local validation: `python scripts/dev_controller.py validate`
- Local planning: `python scripts/dev_controller.py plan --limit 3`

## 2026-12-13 失效状态处理

历史 M09/M08/M10/M11 队列与其后实施的合成切片重叠，尚未逐任务核实正式验收。本批将9个队列任务暂标为 `blocked`（非任务本身技术阻塞，纯规划冻结），保留原始标题、依赖和验收条件；`execution_mode=safe-planner` 继续供工作流结构验证，`plan` 现在应选择空数组，不能当作开发待办。恢复前逐条对照 `MASTER_TODO.md`、OpenSpec、实际代码与真实测试，将队列限定为仍需执行且证据明确的任务；禁止为通过率直接改为 `done`。

## Current planned batches
1. M09 replay integrity and runtime.
2. M08 audit integration.
3. M10 strategy assets.
4. M11 memory and controlled evolution.

Queue statuses: `ready`, `queued`, `blocked`, `done`. A task is eligible only when all dependencies are done. The planner does not mutate queue status; completion must be backed by a reviewed commit and CI evidence.
