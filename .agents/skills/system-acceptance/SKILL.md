---
name: system-acceptance
description: 当声明模块完成、准备发布、执行系统启动/恢复演练、端到端验收或核对UI与真实后端联动时使用。
---

# System acceptance workflow

## Completion rule
A task is not complete because code was written, a mock passed, or a page looks correct. Completion requires the acceptance level defined by the task and evidence from the actual runtime.

## Acceptance levels
- L1 Static/code: lint, type, schema, dependency and diff checks.
- L2 Unit: deterministic business logic and edge cases.
- L3 Integration: actual database, queue, model adapter (when authorized), and service contracts.
- L4 Feature: user-visible workflow and persisted outcome.
- L5 End-to-end: cross-module business journey including success and failure paths.
- L6 Runtime: startup, health, reconnect, recovery, backup/restore, bounded soak and resource behavior.

## Steps
1. Read acceptance criteria and OpenSpec tasks; map each criterion to a test/evidence item.
2. Start the app using documented commands and inspect actual service health; do not treat Compose config validation as runtime proof.
3. Exercise UI controls through browser tests and verify backend state changes.
4. Execute at least one success path, one validation failure, one permission denial, and one recoverable interruption for each critical workflow.
5. Validate the full synthetic-data research journey from task creation through research, backtest, evaluation, independent audit, historical replay, and research-asset decision. A rejection or zero eligible strategies is a valid outcome.
6. Verify resource use on the target Windows/WSL2 hardware; record CPU, memory, disk, startup time, and bottlenecks.
7. Separate synthetic/Mock capability proof from authorized real-model and real-market-data validation.
8. Report `PASS`, `FAIL`, `BLOCKED`, `NOT_RUN`, or `PARTIAL` honestly. Never call the whole V1 complete while core requirements remain blocked or untested.

## Acceptance deliverables
Requirement traceability, commands/exit codes, environment versions, screenshots/traces where useful, test reports, known limitations, rollback/recovery evidence, and signed-off release decision.

## B2.2 gate scheduling
Distinguish G-A module-local evidence, G-B cross-module integration and G-C final M17-V release. Do not demand downstream runtime evidence before independent implementation. Keep missing evidence PARTIAL/BLOCKED/NOT_RUN and map it to the original requirement, owner, trigger and final gate. Never enable unverified dangerous execution or relax acceptance. Continue independent coding and fixed authorized fixture tests; do not rerun unchanged passing tests unless regression is relevant.
