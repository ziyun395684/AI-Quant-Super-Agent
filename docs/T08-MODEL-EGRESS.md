# T08 模型出口与恢复边界（DEV）

## 真实发送点清单

| 入口 | 实际链路 | 当前运行域 |
|---|---|---|
| 配置连通测试 | dashboard/model_config_service.py → RoleModelConfigService.test_connection | 默认拒发 |
| 按角色调用 | RoleModelRouter.invoke | 默认拒发 |
| 公共群聊规划 | dashboard/overview_service.py / scripts/run_chat_service.py → chat/nl_planner.py → RoleModelRouter | 默认拒发 |
| Agent 讨论 | scripts/run_local_discussion.py → scheduler/discussion_llm.py → RoleModelRouter | 默认拒发 |
| 假设生成 | scripts/run_local_hypothesis.py → research/llm_hypothesis.py → RoleModelRouter | 默认拒发 |
| 后台任务 | scheduler/local_worker.py → chat/research_executor.py，本地确定性执行；模型规划在前置群聊入口 | 无独立真实出口 |
| 离线 LAB | lab_roles.py / run_autonomous_research.py | MOCK，无真实出口 |

旧共享发送函数 `_http_post_json` 不再允许真实调用。配置、密钥存储与明确的测试传输不等于运行授权。当前 gate 只用可信宿主注入的计数传输做 DEV 验收，不开放 HTTP 适配器；T09 负责后续接入并验证，不允许从旧路径恢复直连。

## 持久化与恢复边界

同一文件 SQLite 权威库，`BEGIN IMMEDIATE` 序列化权威写事务；不跨网络持锁，不假定跨库原子性。新增意图与事件表为向前增量建表，既有预算与审批记录保留。MySQL 等非当前验证的方言拒绝 gate 启动，不声明其原子性。UTC 月/日范围对应四级预算；价格 CNY 最小单位向上取整，免费事实独立于正数预留。

`NEW → RESERVED → DISPATCH_INTENT → ACKNOWLEDGED → SETTLED`，预留及意图事务同库；已提交的单次发送许可是与 STOP 的先后边界，之后不能声称撤回。预留后、许可提交前的拒绝属于确定未发送，零结算；许可提交后失联或崩溃属于 UNKNOWN，保留预留并禁止自动重发。收据先入 inbox，之后结算；重复请求只读取原状态或完成已有收据结算。独立可信对账需要 attestation，不能以自报费用清除风险。

升级：停止本项目派发，备份同一 SQLite 权威库（使用 SQLite backup API，包含已提交 WAL 数据），核对原预算/审批行数及四级金额后初始化新增表。恢复时禁用新出口，从最新一致备份核对意图/收据与账本及外部发送记录；不能通过旧快照回滚抹除已消费次数或费用，任何无法确认的已发送事实保持待对账。回滚仅关闭入口，保留新表与预算记录，不删除数据库、不自动重放。真实受保护身份、可信价格/账单、宿主授权实现与部署隔离仍待后续验收。
