# OpenSpec 历史工件可移植性核查

日期：2026-12-13。核查范围为当前 develop 快照中 OpenSpec `tasks.md` 的已勾选条目内明确反引号路径。此清单只核查文件可达性，不判定任务验收真伪。

- 核查：25个开放变更；78条已勾选任务路径引用；发现 21 条缺失路径引用。
- 缺失路径全部落在被忽略的 `artifacts/`；不能从干净 clone 读取。历史工件在原 master 工作区的本地忽略目录中可找到，但未对每个文件完成敏感内容、数据授权与许可复核。
- 处置：不复制、不改变忽略规则、不把工件纳入版本控制。对有已跟踪报告/测试的条目，只能以报告记载的历史测试范围作为静态历史记录；不得将其当成当前重跑或 M17-V 验收。正式状态由对应模块验收矩阵和 blockers 决定。
- 后续：逐份判定是否可安全纳入经过脱敏/最小化的可追踪证据；否则保留报告级可复核证据并显式注明原始工件不可移植。任何处理前保留原始源目录不变。

| OpenSpec change | 任务号 | develop中不可达路径 | 同行可跟踪路径（仅供复核） |
|---|---|---|---|
| `m02-independent-control-budget` | `1.4a` | `artifacts/m02-mysql-real-deadlock/verified-final.xml` | 无同任务行可跟踪路径 |
| `m02-independent-control-budget` | `2.4` | `artifacts/m02-audit-tail/` | 无同任务行可跟踪路径 |
| `m02-independent-control-budget` | `2.5` | `artifacts/m02-audit-tail/mysql-final.xml` | 无同任务行可跟踪路径 |
| `m02-recovery-evidence` | `3.1` | `artifacts/m02-recovery-reauth/` | 无同任务行可跟踪路径 |
| `m03-offline-model-gateway` | `1.2` | `artifacts/m03-offline-model-gateway/targeted.xml` | 无同任务行可跟踪路径 |
| `m03-offline-model-gateway` | `1.2` | `artifacts/m04-task-state-machine/affected.xml` | 无同任务行可跟踪路径 |
| `m03-offline-model-gateway` | `2.1a` | `artifacts/m03-process-fixture/affected.xml` | docs/poc-reports/M03-PROCESS-FIXTURE-REPORT.md |
| `m03-offline-model-gateway` | `2.1b` | `artifacts/m03-litellm-candidate/` | docs/poc-reports/M03-PROCESS-FIXTURE-REPORT.md, poc/model_gateway/candidate/litellm-requirements.lock, scripts/m03_litellm_candidate_probe.py |
| `m04-task-state-machine` | `1.1` | `artifacts/m04-task-state-machine/affected.xml` | 无同任务行可跟踪路径 |
| `m04-task-state-machine` | `1.2` | `artifacts/m04-task-journal/final.xml` | 无同任务行可跟踪路径 |
| `m04-task-state-machine` | `1.3` | `artifacts/m04-mysql-task-journal/first.xml` | 无同任务行可跟踪路径 |
| `m06-synthetic-experiment-register` | `1.3` | `artifacts/m06-m07-close-experiment/final.xml` | 无同任务行可跟踪路径 |
| `m08-synthetic-blind-exposure` | `1.1` | `artifacts/m08-synthetic-blind-exposure/targeted.xml` | 无同任务行可跟踪路径 |
| `m08-synthetic-blind-exposure` | `1.2` | `artifacts/m08-synthetic-audit-submission/targeted.xml` | 无同任务行可跟踪路径 |
| `m09-synthetic-replay-clock` | `1.1` | `artifacts/m09-synthetic-replay-clock/targeted.xml` | 无同任务行可跟踪路径 |
| `m10-synthetic-research-evidence` | `1.1` | `artifacts/m10-synthetic-research-evidence/targeted.xml` | 无同任务行可跟踪路径 |
| `m11-synthetic-evolution` | `1.1` | `artifacts/m11-synthetic-evolution/targeted.xml` | 无同任务行可跟踪路径 |
| `m11-synthetic-knowledge-lineage` | `1.1` | `artifacts/m11-synthetic-knowledge-lineage/targeted.xml` | 无同任务行可跟踪路径 |
| `m14-synthetic-control-preview` | `1.1` | `artifacts/m14-synthetic-control-preview/targeted.xml` | 无同任务行可跟踪路径 |
| `m15-synthetic-research-handoff` | `1.1` | `artifacts/m15-synthetic-research-handoff/final.xml` | 无同任务行可跟踪路径 |
| `m15-synthetic-research-handoff` | `1.2` | `artifacts/m16-synthetic-restore/targeted.xml` | 无同任务行可跟踪路径 |
