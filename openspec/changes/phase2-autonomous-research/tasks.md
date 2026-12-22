## 1. 接管及运行底座

- [x] 1.1 R1-00：同步调度入口并核查本地底座及股票入口；证据见 [接管基线](../../../docs/AUTONOMOUS-BASELINE.md)。
- [x] 1.2 R1-01：接入受控 TaskRequest handler，验证读取与证据发布、重复 tick、STOP、失联及旧租约。证据见 [R1-01 检查点](../../../DEVELOPMENT_PROGRESS.md)。
- [x] 1.3 R1-02：接入五角色严格契约与显式 Mock，验证有界输出及零真实传输。证据见 [R1-02 检查点](../../../DEVELOPMENT_PROGRESS.md)。

## 2. L1 股票研究与实际反馈

- [x] 2.1a R1-03：合成股票时点扫描、坏数据拒绝与固定回测对账。证据见 [R1-03 检查点](../../../DEVELOPMENT_PROGRESS.md)。
- [x] 2.1b R1-04：Mission 单轮启动、Mock 选题和原子派发；见 [验证记录](../../../DEVELOPMENT_PROGRESS.md)。
- [x] 2.1c R1-05：A02 假设、授权非盲切分与事务冻结；见 [验证记录](../../../DEVELOPMENT_PROGRESS.md)。
- [x] 2.2a R1-06：A04 生成、自检并登记冻结协议绑定的策略版本；见 [验证记录](../../../DEVELOPMENT_PROGRESS.md)。
- [x] 2.2b R1-07：冻结策略驱动下一收盘交易，手算对账及单次非盲 OOS；见 [验证记录](../../../DEVELOPMENT_PROGRESS.md)。
- [x] 2.3a R1-08：读取 M06 账本，确定性评价、成败归档、待验证记忆；O-01 选用有界原生摘要，见 [验证记录](../../../DEVELOPMENT_PROGRESS.md)。
- [x] 2.3b R1-09：两轮反馈实际改变选择或停止；L1 离线机制与 AQH-05 原生等价行为通过，见 [验证记录](../../../DEVELOPMENT_PROGRESS.md)。
- [x] 2.4 V3.3 T04：独立机会占用与 A02 真实假设键、策略/实验身份、跨 Mission 去重、双进程竞争、共享 V1 规格和旧档只读映射。定向 11 项、受影响回归 168 项通过；[证据](../../../artifacts/v33/T04/T04-20261221-1428/result.json)。限 LAB_OFFLINE DEV，不授予正式资格。
- [x] 2.5 V3.3 T05：同一次 CLI 增强双轮 Mission、实际不同策略及对账、固定候选池首轮反馈反事实、跨轮隔离与最少折、证据索引、STOP/过期/篡改/重复启动。7 项定向、91 项受影响回归通过；[证据](../../../artifacts/v33/T05/T05-20261221-1447/result.json)。审计/G6/回放 NOT_RUN，不代表 R2-11S 整体通过。
- [x] 2.9 T07 复核余项（3ed97ed）：第二轮零成交量、缺失行情提前 NO_CANDIDATES，保留前轮摘要及完整归档；2 红测、113 回归通过，[证据](../../../artifacts/v33/REVIEW-3ed97ed/T07/result.json)。
- [x] 2.8 T07 专项复核（a7f2e88）：独立紧停不依赖研究配置，归档损坏统一拒绝，实际双轮 NO_OP/CANCELLED 完整归档与幂等，115 回归及 24 最终定向通过。[复核证据](../../../artifacts/v33/REVIEW-a7f2e88/T07/result.json)。
- [x] 2.7 V3.3 T07：严格 MissionSpec、独立注册宿主、只读计划、持久范围与限额、统一 CLI 和独立控制；132 定向、19 旧 CLI 回归、5 最终控制复验（含于定向）。[收据](../../../artifacts/v33/T07/T07-20261221/result.json)。仅预置 MOCK/SYNTHETIC DEV；完整模式、三轮和一键宿主及真实路径仍待 T17/T23/T31/T34 等，不归档本变更。
- [x] 2.6 T01–T05 专项复核（535e8c1）：原生多失败原因硬阻断与模型越权拒绝、正收益未达标语义、独立充分性/实际持有期及声明绑定、旧错误样本只读重验；51 项专项、228 项受影响回归及 16 项会计验证通过。[实测证据](../../../artifacts/v33/REVIEW-535e8c1/actual-missions.json)、[重新验收收据](../../../artifacts/v33/T05/T05-RECHECK-535e8c1/result.json)。原证据保留，B11 OPEN，T06 暂停，正式验收未扩大。
- [x] 2.10 V3.3 T17 联验（W02 第二次专项修复，`3ef153eb`）。同一 Mission 从 3 个合法候选选择非首位，在首轮亏损后基于冻结训练窗判定有效修订，核对交易约束、跨轮协议及已到达阶段的归档。见[双轮证据](../../../artifacts/v33/W02FIX4/integration/actual-release/trace.json)与[复核报告](../../../artifacts/v33/W02FIX4/E/review-3ef153eb.md)。仅限本地合成机制，正式审计、盲测与真实传输仍未验证，变更保持开放。
- [x] 2.11 V3.3 T17 第三次专项联验（`495b3cb4`）。同题分窗独立复验，同证据停止，按已执行阶段核对训练对照与归档内容。[第三次主审](../../../artifacts/v33/REVIEW-495b3cb/REVIEW.md)通过 F07，F08 的失败回执余项由 2.12 跟踪。
- [x] 2.12 V3.3 T17 第四次专项复核（`6bdd9a4`）。A05 失败原因及摘要、A02/A04 拒绝响应及预算的 7 个反例均正确拒绝。62 项专项测试、103 项独立断言及 6 组双轮复验通过，4 项 Windows 夹具已在本机补测通过。见[主审报告](../../../artifacts/v33/REVIEW-6bdd9a4/REVIEW.md)、[验收收据](../../../artifacts/v33/T17/W02FIX6/result.json)与[分批对账](../../../artifacts/v33/T17/W02FIX6/batches.json)。仅限本地 DEV，真实传输、盲测与正式审计未验证，变更保持开放。
