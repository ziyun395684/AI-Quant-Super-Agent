# R1-00 自主研发接管基线（2026-12-17）

基线：`develop`，HEAD `2d4f2a00866591d078630e986b8684e368efdfae`。接管前无已跟踪修改或暂存项；未跟踪文件为 V3/V3.1/V3.2、两个开源研究/集成计划、ZIP、锁定导入脚本和 `third_party/`。未有已验证的 V3 执行进度可迁入。以 [V3.2 §4.3](../MASTER_TODO_V3_2.md#43-可执行切片表唯一当前调度与状态入口) 排程。

| 底座与实证边界 | 复用与实际缺口 | 负责切片 |
|---|---|---|
| [本地 worker](../poc/scheduler/local_worker.py#L219-L263)、[任务请求账本](../poc/scheduler/task_requests.py)、[调度器](../poc/scheduler/agent_dispatcher.py)：有类型化请求执行与持久结果；没有请求的旧分支只对 task_id/attempt 生成合成摘要。 | 复用日志、请求、角色分派和租约。新路径不得退回合成成功；现有 worker 先写结果再转终态，下一步把有效租约、取消与安全检查接到发布事务。跨进程恢复留后续。 | R1-01、R3-01 |
| [股票研究执行器](../poc/chat/research_executor.py#L318)：现有聊天入口绑定标的后确实读取日线和计算，但策略为 `FixedThreshold`，并非自主选题或消费冻结策略。 | 复用日线读取、PIT、实验登记和确定性会计；构造隔离数据候选与时点验证，再接冻结的受限策略并手算对账。 | R1-03、R1-05～07 |
| [按角色路由](../poc/model_gateway/role_router.py#L224-L272)：解析配置、审计并调用 transport；该调用点本身没有自主任务预算和 fence 门。现有股票入口测试走注入模型传输，不是模型实测。 | 复用角色与调用证据形态，LAB 只提供显式 MOCK。现有 [预算账本](../poc/budget/ledger.py)、[付费门](../poc/security/paid_call.py)、[安全 fence](../poc/security/control.py#L1071) 是接线底座，不代表真实调用已获准。真实 transport 保持 NOT_RUN。 | R1-02、X-01/02 |
| [策略生成/注册](../poc/research/local_strategy_forge.py)、[研究复盘报告](../poc/research/local_research_report.py)、[记忆](../poc/memory/local_research_memory.py)：已有受限执行与版本、报告及登记局部能力。 | 按实际冻结策略驱动股票计算、档案绑定实际尝试及下一轮输入；不把已有报告或测试当两轮自研。O-01 到 R1-08/09 核对。 | R1-06～09 |

## 本地入口证据

Windows p311 / Python 3.11.17。以下使用 `python -m pytest`、独立 `%TEMP%` basetemp 和禁用 pytest cache，均 exit 0：

```powershell
python -m pytest tests/unit/test_local_research_report.py tests/unit/test_local_strategy_forge.py tests/unit/test_m04_local_worker.py tests/unit/test_role_router.py tests/unit/test_prd_evidence_audit.py -q --basetemp "$env:TEMP\aqs-v32-r100" -p no:cacheprovider --junitxml=artifacts/phase2-r100.xml
python -m pytest tests/unit/test_m14_nl_research.py -k 'service_natural_language_stock_research or worker_executes_request_via_executor' -q --basetemp "$env:TEMP\aqs-v32-stock-entry" -p no:cacheprovider --junitxml=artifacts/phase2-r100-stock.xml
```

分别 79 passed（8.36s）、2 passed / 32 deselected（3.93s）；证据为 [基线 XML](../artifacts/phase2-r100.xml)、[股票入口 XML](../artifacts/phase2-r100-stock.xml)，均仅本地。包含 PRD 一致性测试；未修改原始 PRD、编号及证据审计状态。未全量重测、未运行真实模型或付费、未导入第三方代码。此为接管证据，不是新业务行为或 L1 验收。

下一首选 R1-01：隔离库中由受控 handler 实际读取小数据、发布证据，验重复 tick、STOP、失联及旧租约；备用 R1-02：五角色有界离线契约，阻断真实 transport。对应 [OpenSpec](../openspec/changes/phase2-autonomous-research/tasks.md)。
