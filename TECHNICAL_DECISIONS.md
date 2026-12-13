# B2工程决策登记
B1 D01–D10继续有效。B2采用后：PoC嵌入开发；里程碑评审替代逐项审批；p311优先且不改共享依赖；普通Bridge仅本地合成PoC；取消HAProxy；OpenSpec项目局部初始化。MySQL报告支持继续采用候选，不代表生产安全通过；Redis、LangGraph、LiteLLM、Milvus、Neo4j及其他组件仍待验证。新增ADR记录日期、任务、选项、理由、证据、回滚及状态。


## ADR-B2-001 — OpenSpec项目局部工具与基线保护（2026-12-12）
- 状态：已实施。
- 任务：M00。
- 决策：使用项目局部、精确锁定的 `@fission-ai/openspec@2.4.0`；Codex支持；不运行全局安装。Git首次快照提交前排除秘密目录/环境文件/生成的node_modules，并验证暂存文本不包含本地凭证值。
- 理由：可复现、与现有工程规则一致，降低误提交风险。
- 验证：CLI版本、doctor、spec-driven schema校验均通过；单元测试和测试收集通过。
- 回滚：移除 `.tools/openspec`依赖目录和生成的`.agents/skills`/`openspec`配置；不改用户规则及秘密文件。


## ADR-B2-002 — MySQL权威Outbox与Redis Streams本地验证（2026-12-12）
- 状态：本地PoC候选，非生产批准。任务：M01。
- 决策：MySQL保留权威事件；Redis Streams负责至少一次分发；Inbox/聚合版本检查负责副作用幂等。
- 理由：符合D06事件驱动、D07独立控制/审计及B2的DB→事件边界；不把Redis提升为权威存储。
- 证据：`docs/poc-reports/M01-REDIS-OUTBOX-REPORT.md`及OpenSpec change。固定镜像digest，仅限loopback、本地合成数据。
- 风险：EVT01–16限定本地PoC矩阵通过；Redis许可证/CVE及全量SBOM审查未完成。不得部署到生产或处理真实敏感数据。
- 回滚：停止本项目Redis服务并保留其专属命名卷；MySQL Outbox不依赖Redis保存历史。不得使用`down -v`或删除卷。
