# PRD 原始编号追踪索引（第一轮文档对账）

**2026-12-13 编号复核：docs/PRD.md 与本索引分别包含 196 个唯一编号，集合完全一致；其中 TBD-001–016 是待决策项。历史“211项”的统计未在当前编号表复现，已更正为196。未编号条款、原始模块全文和实际验收仍待核查，不能按196/196判断完成率。**

基线 commit: a80fb5c328c749451c8f3acf4ce6f71b26788f91。来源：docs/PRD.md 原始编号表；以 docs/DECISIONS.md、MASTER_TODO.md B2.2 和 ACCEPTANCE_CRITERIA.md 为优先约束。此表为导航索引，不替代 OpenSpec，不表示逐项代码验收。所有编号尚需逐项定位实现、测试和证据；不得把整个模块 CI 通过当成每项通过。旧 AT-xxx 与现行 AT01–13 不同。旧实时模拟、正式资格及界面规划冲突须按 DECISIONS 裁定。

2026-12-14：已按 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md` 完成 196 项逐项对账并同步本表核查状态；对账只表示本地代码/测试证据现状，不表示正式验收通过。

| 原始编号 | 原文要求 | 责任模块（初步映射） | 核查状态 |
|---|---|---|---|
| AGT-001 | 每个 Agent 具有独立身份、职责和权限 | M04/M02/M03/M11 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AGT-002 | 支持 Agent 专属提示词及版本管理 | M04/M02/M03/M11 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AGT-003 | 支持独立模型配置与动态模型路由 | M04/M02/M03/M11 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AGT-004 | 支持全局共享记忆和专属记忆 | M04/M02/M03/M11 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AGT-005 | 支持结构化任务输入与输出 | M04/M02/M03/M11 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AGT-006 | 支持工具调用白名单 | M04/M02/M03/M11 | 已验证（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AGT-007 | 支持任务状态持久化 | M04/M02/M03/M11 | 已验证（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AGT-008 | 支持 Agent 间协同讨论 | M04/M02/M03/M11 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AGT-009 | 支持异常隔离和任务重新分配 | M04/M02/M03/M11 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AGT-010 | 支持 Agent 研发效率评价 | M04/M02/M03/M11 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AGT-011 | 禁止 Agent 自行提升权限 | M04/M02/M03/M11 | 已验证（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AGT-012 | 支持模型及工具版本追溯 | M04/M02/M03/M11 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AUT-001 | 自动扫描市场并提出研究课题；P0 | M04/M06/M15 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AUT-002 | 自主选择品种、周期及研究方法；P0 | M04/M06/M15 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AUT-003 | 立项前自动检索历史研究经验；P0 | M04/M06/M15 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AUT-004 | 自动生成研究计划与任务依赖；P0 | M04/M06/M15 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AUT-005 | 自动分配专业 Agent；P0 | M04/M06/M15 | 已验证（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AUT-006 | 自动评估研究价值和资源投入；P0 | M04/M06/M15 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AUT-007 | 支持多项目并行研发；P0 | M04/M06/M15 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AUT-008 | 支持动态调整任务优先级；P0 | M04/M06/M15 | 已验证（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AUT-009 | 自动识别低价值及重复研究；P0 | M04/M06/M15 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AUT-010 | 自动停止达到失败条件的研究；P0 | M04/M06/M15 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AUT-011 | 支持任务暂停、恢复及取消；P0 | M04/M06/M15 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AUT-012 | 自动生成研究复盘报告；P0 | M04/M06/M15 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AUT-013 | 支持三种研发模式 | M02/M04 | 已验证（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| MEM-001 | 工作记忆；当前任务、上下文及研发状态 | M11 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| MEM-002 | 实验记忆；所有成功及失败的实验记录 | M11 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| MEM-003 | 市场知识；市场特征、交易制度、统计规律 | M11 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| MEM-004 | 策略知识；策略逻辑、适用条件、失效原因 | M11 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| MEM-005 | 工程经验；代码模板、错误及修复方案 | M11 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| MEM-006 | 人工决策记忆；人工规则、指令及审批记录 | M11 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| DAT-001 | 支持多数据源统一接入 | M05/M02 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| DAT-002 | 支持主数据源配置 | M05/M02 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| DAT-003 | 支持备用数据源配置 | M05/M02 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| DAT-004 | 支持交叉校验数据源 | M05/M02 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| DAT-005 | 支持统一字段及品种代码映射 | M05/M02 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| DAT-006 | 支持自动采集与增量更新 | M05/M02 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| DAT-007 | 支持数据授权和访问控制 | M05/M02 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| DAT-008 | 支持数据源故障切换及一致性校验 | M05/M02 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| DAT-009 | 新增付费数据必须人工审批 | M05/M02 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| RES-001 | 支持 AI 自主生成研究假设 | M06 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| RES-002 | 支持人工指定研究课题 | M06 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| RES-003 | 支持研究假设重复性检查 | M06 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| RES-004 | 支持研究评价协议预注册 | M06 | 已验证（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| RES-005 | 支持策略逻辑自动设计 | M06 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| RES-006 | 支持策略代码自动生成 | M06 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| RES-007 | 支持代码自动测试及修复 | M06 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| RES-008 | 支持可复用策略组件 | M06 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| RES-009 | 支持代码版本管理 | M06 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| RES-010 | 支持实验参数配置 | M06 | 已验证（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| RES-011 | 支持研究结果自动分析 | M06 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| RES-012 | 支持失败研究归档 | M06 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| RES-013 | 支持研究项目横向比较 | M06 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| RES-014 | 支持策略研究版本迭代 | M06 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| BT-001 | 支持股票及期货历史回测 | M07 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| BT-002 | 支持多品种、多周期回测 | M07 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| BT-003 | 支持手续费及滑点配置 | M07 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| BT-004 | 支持成交量及流动性限制 | M07 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| BT-005 | 支持资金、仓位及保证金管理 | M07 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| BT-006 | 支持真实合约换月 | M07 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| BT-007 | 支持样本内与样本外划分 | M07 | 已验证（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| BT-008 | 支持 Walk-forward 滚动验证 | M07 | 已验证（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| BT-009 | 支持参数搜索及敏感性分析 | M07 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| BT-010 | 支持交易成本压力测试 | M07 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| BT-011 | 支持蒙特卡洛及适用的重采样分析 | M07 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| BT-012 | 支持完整交易明细及资金曲线 | M07 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| BT-013 | 支持实验版本锁定及结果复现 | M07 | 已验证（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| BT-014 | 支持实验超时、取消和断点续跑 | M07 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AUD-001 | 研发与审计权限隔离 | M08/M02 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AUD-002 | 审计 Agent 拥有独立否决权 | M08/M02 | 已验证（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AUD-003 | 最终盲测数据访问隔离 | M08/M02 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AUD-004 | 原始实验结果不可篡改 | M08/M02 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AUD-005 | 核心指标独立计算及复核 | M08/M02 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AUD-006 | 审计过程及结论完整留痕 | M08/M02 | 已验证（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AUD-007 | 盲测失败后禁止重复利用同一测试集调参 | M08/M02 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AUD-008 | 评价标准变更后重新验证 | M08/M02 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AUD-009 | 支持人工发起重新审计 | M08/M02 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AUD-010 | 禁止以预算不足为由绕过审计 | M08/M02 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| SIM-001 | 接入已授权实时行情 | M09 | 阻塞（外部依赖）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| SIM-002 | 支持模拟账户及初始资金配置 | M09 | 已验证（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| SIM-003 | 支持多策略同时模拟运行 | M09 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| SIM-004 | 支持模拟订单及成交记录 | M09 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| SIM-005 | 支持持仓、资金及保证金计算 | M09 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| SIM-006 | 支持实时盈亏及风险监控 | M09 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| SIM-007 | 支持滑点及成交限制 | M09 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| SIM-008 | 支持行情中断保护 | M09 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| SIM-009 | 支持模拟盘断点恢复 | M09 | 已验证（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| SIM-010 | 支持回测与模拟盘表现对比 | M09 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| SIM-011 | 支持模拟盘自动评价报告 | M09 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| SIM-012 | 支持异常策略自动暂停 | M09 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| DEL-001 | 策略说明书 | M10/M15 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| DEL-002 | 完整策略源代码 | M10/M15 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| DEL-003 | 参数及运行配置 | M10/M15 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| DEL-004 | 历史回测报告 | M10/M15 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| DEL-005 | 样本外验证报告 | M10/M15 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| DEL-006 | 稳健性及压力测试报告 | M10/M15 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| DEL-007 | 独立审计报告 | M10/M15 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| DEL-008 | 模拟盘验证报告 | M10/M15 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| DEL-009 | 风险及适用条件说明书 | M10/M15 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| DEL-010 | 数据、依赖、环境及复现说明 | M10/M15 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| CHAT-001 | 支持人工与全部 Agent 公共群聊 | M14 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| CHAT-002 | 支持 @指定 Agent | M14 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| CHAT-003 | 支持 @所有 Agent | M14 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| CHAT-004 | 支持 Agent 主动发起研究讨论 | M14 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| CHAT-005 | 支持事件驱动式发言 | M14 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| CHAT-006 | 支持自然语言创建及调整任务 | M14 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| CHAT-007 | 支持自然语言查询研发状态 | M14 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| CHAT-008 | 支持查看策略及历史实验 | M14 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| CHAT-009 | 支持审批申请及操作确认 | M14 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| CHAT-010 | 支持异常通知和定期报告 | M14 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| CHAT-011 | 支持群聊记录持久化及检索 | M14 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| CHAT-012 | 支持消息与实际后台任务关联 | M14 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| UI-01 | 研发指挥中心；全局研发监控 | M12/M13/M14 | 待逐项证据核查 |
| UI-02 | 多 Agent 群聊；人工沟通与管理 | M12/M13/M14 | 待逐项证据核查 |
| UI-03 | Agent 工作中心；查看各 Agent 工作状态 | M12/M13/M14 | 待逐项证据核查 |
| UI-04 | 任务管理中心；项目、任务及执行进度 | M12/M13/M14 | 待逐项证据核查 |
| UI-05 | 策略研究实验室；研究假设及实验管理 | M12/M13/M14 | 待逐项证据核查 |
| UI-06 | 策略评价中心；指标、排名及横向比较 | M12/M13/M14 | 待逐项证据核查 |
| UI-07 | 独立审计中心；审计进度及审核报告 | M12/M13/M14 | 待逐项证据核查 |
| UI-08 | 模拟交易中心；模拟资金及持仓监控 | M12/M13/M14 | 待逐项证据核查 |
| UI-09 | 策略资产中心；正式策略及历史档案 | M12/M13/M14 | 待逐项证据核查 |
| UI-10 | 量化数据中心；数据源及质量监控 | M12/M13/M14 | 待逐项证据核查 |
| UI-11 | 长期记忆中心；知识及研究经验 | M12/M13/M14 | 待逐项证据核查 |
| UI-12 | 资源预算中心；Token、算力及成本 | M12/M13/M14 | 待逐项证据核查 |
| UI-13 | 人工审批中心；待审批事项 | M12/M13/M14 | 待逐项证据核查 |
| UI-14 | 系统控制台；权限、配置及紧急控制 | M12/M13/M14 | 待逐项证据核查 |
| UI-15 | 日志与运维中心；异常、审计及系统状态 | M12/M13/M14 | 待逐项证据核查 |
| BUD-001 | 支持多模型统一路由 | M02/M03/M04 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| BUD-002 | 支持 Token 用量及费用统计 | M02/M03/M04 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| BUD-003 | 支持上下文压缩和按需检索 | M02/M03/M04 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| BUD-004 | 支持四级预算配置 | M02/M03/M04 | 已验证（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| BUD-005 | 支持任务执行前预算预留 | M02/M03/M04 | 已验证（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| BUD-006 | 支持 CPU、GPU、内存和磁盘监控 | M02/M03/M04 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| BUD-007 | 支持并发限制及优先级调度 | M02/M03/M04 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| BUD-008 | 支持预算预警及自动熔断 | M02/M03/M04 | 已验证（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| BUD-009 | 支持研发成本归因 | M02/M04 | 已验证（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| BUD-010 | 支持研发效率评价 | M02/M03/M04 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| BUD-011 | 支持额外预算人工审批 | M02/M03/M04 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| BUD-012 | 支持预算耗尽后的安全状态保存 | M02/M03/M04 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| SEC-001 | 独立程序级权限控制 | M02/M16 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| SEC-002 | AI 生成代码沙箱执行 | M02/M16 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| SEC-003 | 文件及网络访问限制 | M02/M16 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| SEC-004 | 数据库最小权限隔离 | M02/M16 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| SEC-005 | API 密钥安全管理 | M02/M16 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| SEC-006 | 工具调用白名单 | M02/M16 | 已验证（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| SEC-007 | 核心系统代码保护 | M02/M16 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| SEC-008 | 外部恶意指令防护 | M02/M16 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| SEC-009 | 真实交易接口隔离 | M02/M16 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| SEC-010 | 全局紧急停止 | M02/M16 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| SEC-011 | 安全恢复与断点续跑 | M02/M16 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| SEC-012 | 防篡改操作审计日志 | M02/M16 | 已验证（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| SEC-013 | 自动备份及灾难恢复 | M02/M16 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| NFR-001 | 实时性；大屏普通状态更新建议≤3秒 | M16/M17 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| NFR-002 | 响应性；常规管理接口建议95%请求≤2秒 | M16/M17 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| NFR-003 | 可用性；支持长期无人值守运行及自动恢复 | M16/M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| NFR-004 | 可扩展性；支持增加 Agent、模型及数据源 | M16/M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| NFR-005 | 可维护性；模块化设计、统一接口及日志 | M16/M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| NFR-006 | 可复现性；固定数据、代码及配置后可复现实验 | M16/M17 | 已验证（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| NFR-007 | 安全性；最小权限、密钥隔离、沙箱执行 | M16/M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| NFR-008 | 数据完整性；原始数据及实验结果不可被静默覆盖 | M16/M17 | 已验证（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| NFR-009 | 可观测性；支持日志、指标、事件及调用追踪 | M16/M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| NFR-010 | 容错性；单个 Agent 故障不应导致全局失控 | M16/M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| NFR-011 | 可恢复性；支持检查点及备份恢复 | M16/M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| NFR-012 | 成本可控性；支持预算预留、费用限制及熔断 | M16/M17 | 已验证（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| NFR-013 | 易用性；中文界面及自然语言管理 | M16/M17 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| NFR-014 | 兼容性；支持主流桌面浏览器 | M16/M17 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| NFR-015 | 合规性；遵守数据授权及适用交易制度 | M16/M17 | 阻塞（外部依赖）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-001 | 无人工指定研究任务；AI 能自主提出课题并创建任务 | M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-002 | 人工指定研究方向；系统正确更新研究计划 | M17 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-003 | 切换研发模式；权限及任务状态正确转换 | M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-004 | 多 Agent 协作；正确分配任务并汇总成果 | M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-005 | 策略代码生成；代码能够在沙箱中执行 | M17 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-006 | 历史回测；输出完整、可核验的回测结果 | M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-007 | 策略评价；夏普、卡玛等指标与独立基准一致 | M17 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-008 | 不合格策略；系统正确拒绝准入 | M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-009 | 未来函数检测；测试违规策略被阻止 | M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-010 | 盲测数据访问；未授权研发 Agent 无法访问 | M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-011 | 审计否决；总指挥无法强制通过 | M17 | 已验证（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-012 | 模拟盘运行；正确生成模拟订单及资金记录 | M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-013 | 正式策略交付；八关通过且交付档案完整 | M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-014 | 长期记忆；新研究能够检索相关历史经验 | M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-015 | 失败研究；实验记录及失败原因完整归档 | M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-016 | 群聊管理指令；后台实际执行并返回真实结果 | M17 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-017 | 大屏监控；正确显示实际任务及资源状态 | M17 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-018 | 预算耗尽；自动停止新增付费研发调用 | M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-019 | 未授权采购；系统拒绝执行并生成审批申请 | M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-020 | Agent 死循环；自动终止异常调用 | M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-021 | 系统重启；从有效检查点恢复 | M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-022 | 紧急停止；独立控制程序立即阻止新增研发行为 | M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-023 | 核心系统升级；未经人工审批不得部署 | M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-024 | 实验复现；固定版本下结果符合规定误差 | M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-025 | 数据异常；隔离异常数据及关联任务 | M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-026 | 实盘接口测试；系统无法发送真实交易订单 | M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-027 | 备份恢复；核心研究资产可成功恢复 | M17 | 未实现（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| AT-028 | 越权操作测试；所有未授权操作被拒绝并留痕 | M17 | 部分（本地合成）（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| TBD-001 | 首批模型供应商及模型配置；架构设计 | B05/B07/相关模块 | 待决策（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| TBD-002 | 月度及每日研发预算；架构设计 | B05/B07/相关模块 | 待决策（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| TBD-003 | 本地硬件与服务器配置；架构设计 | B05/B07/相关模块 | 待决策（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| TBD-004 | 首批免费数据供应商；数据选型 | B05/B07/相关模块 | 待决策（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| TBD-005 | 历史数据覆盖范围；数据选型 | B05/B07/相关模块 | 待决策（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| TBD-006 | 策略评价具体阈值；评价引擎校准 | B05/B07/相关模块 | 待决策（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| TBD-007 | 八维评价权重；评价引擎校准 | B05/B07/相关模块 | 待决策（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| TBD-008 | 最低模拟盘时长及样本量；策略分类设计 | B05/B07/相关模块 | 待决策（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| TBD-009 | 数据质量评分阈值；数据治理设计 | B05/B07/相关模块 | 待决策（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| TBD-010 | 任务并发及实验次数上限；性能测试 | B05/B07/相关模块 | 待决策（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| TBD-011 | 异常重试及超时阈值；详细设计 | B05/B07/相关模块 | 待决策（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| TBD-012 | 备份周期、RPO、RTO；运维设计 | B05/B07/相关模块 | 待决策（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| TBD-013 | 外部通知渠道；UI/UX及集成设计 | B05/B07/相关模块 | 待决策（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| TBD-014 | 身份认证方式；安全架构设计 | B05/B07/相关模块 | 待决策（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| TBD-015 | 开发人员及实施周期；项目实施计划 | B05/B07/相关模块 | 待决策（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |
| TBD-016 | 策略综合评分归一化方法；评价引擎设计 | B05/B07/相关模块 | 待决策（2026-12-14 逐项对账，见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`） |

## 核查顺序
1. M02-01 / M02-A：先读取对应 OpenSpec 和诊断证据，逐项对照 SEC/BUD 与 AT09/11/12；外部阻塞保留。
2. M03、M04：按 MASTER_TODO 及独立 READY 规则核对，不能因局部 PoC PASS 提前关闭模块。
3. 后续 M05–M17 按同一规则；无编号的 PRD 条款、SAD、模块全文及验收矩阵另需补齐。

## 已确认的缺口
- 仓库树无 docs/modules/；原始模块规格缺失范围待恢复，B04 仅覆盖研究工作台全文。
- 最新 CI 49099064585 PASS，仅证明该提交配置的测试范围，不证明原始需求全部实现。
