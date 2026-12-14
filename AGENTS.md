# AQS B2.2 自主开发执行规则
本规则在用户采用B2后生效，替代B1中仅S0、逐PoC审批、先完成所有PoC再开发的流程限制；不替代产品硬约束。实际工程为 aqs-poc，父目录 docs/ 与 prototypes/ 为设计输入。先读 MASTER_TODO.md、DEVELOPMENT_PROGRESS.md、BLOCKERS.md、ACCEPTANCE_CRITERIA.md，再按任务读取父目录对应文档；不读 archive 或秘密文件内容（运行时仅通过受保护接口注入）。父目录 DECISIONS.md 的 D01–D10 优先于旧摘录；B2仅覆盖执行流程及明确列出的本地PoC例外。业务冲突登记，不自行改变产品目标。

## B2.2 开发依赖与验收规则（优先于旧执行顺序）
- G-A：模块自身基础能力验收；按子任务证据判定，不要求下游系统已完成。G-B：跨模块真实接线验收；在相关能力就绪后执行。G-C：M17-V 全系统最终验收。原 AT01–13、PoC 和安全标准不变。
- 开发许可与运行许可分离。未通过 G-A/G-B 不阻断独立编码、静态检查、固定授权夹具和合成测试；仅阻断实际依赖该能力的运行、集成验收及发布。不得开放未验收的不可信代码执行、真实模型调用、敏感数据、危险权限或真实订单路径。真实费用仍须批准，默认预算0。
- READY 按子任务判断，不按整阶段 V 勾选判断。每轮先选择能交付业务功能的独立任务；普通阻塞最多两轮或30分钟，记录后转向其他 READY 项。不得重复无变化的历史通过测试；受影响回归除外。
- 每项延后验收登记原需求/测试编号、状态、证据、缺失能力、责任模块、补验触发条件和最终截止 M17-V；保留在 BLOCKERS.md 或现有 OpenSpec tasks 中，进度文件引用，不重复造表。下游能力就绪立即补验；不得以延期、Mock 或局部通过替代最终通过。
- OpenSpec 仅在该变更自身承诺的全部验收完成后归档；跨模块未验收项保持开放或显式迁移至关联集成变更并保留追踪。不得通过改名、拆分或归档消除未通过的硬门槛。
- 发现验收依赖环，拆成可独立实现的接口/基础能力与后续集成任务；禁止通过降低安全标准解除循环。M17-V 是唯一 V1.0 总验收，不是每阶段的验收条件。

## 自主执行
- 先检查 git status、实际代码及最新报告，保护未提交工作；不 reset/clean，不覆盖用户修改。若尚无提交，建立安全的本地基线，先检查忽略规则和凭证；不自动推送。
- 按依赖选 READY 任务，优先端到端薄切片。实现、真实测试、证据、更新进度后继续下一项，提交按“本地开发与提交节奏”执行；不因完成单项而停止。会话结束前写检查点及下一任务。每个普通阻塞最多两轮或30分钟，登记并转向独立任务；不得跳过依赖或硬验收。无可执行任务才汇总阻塞。
- 可自主修改本项目代码、测试、配置、专属容器/网络，运行免费本地测试，使用已核验镜像；可选择项目局部依赖并锁定版本、记录来源及许可，不改共享 p311 包。新依赖用项目独立环境/局部工具目录，避免重复环境建设；需要改变共享环境才询问。允许官方免费工具下载（用户采用本包即授权此范围），不执行不明脚本，不自动登录或使用付费服务。
- Windows PowerShell Docker；现有 p311 优先；普通独立 Bridge、loopback 13306/16379，仅合成数据本地PoC接受出站风险，非生产隔离；不使用HAProxy。保留命名卷；禁止 down -v、prune、其他项目资源、全局防火墙/路由变更。启动可用内存≥2GiB且无明显压力，3GiB建议；持续低于1GiB暂停压力；Docker 75%暂停新增重任务、85%停止本项目重负载。初始4 workers，按实测扩展。
- 仅真实费用、重大需求/架构变更、共享环境变更、敏感数据或破坏性操作等需要人工决定；不得以审批绕过审计或安全硬约束。默认付费预算0。无真实订单通路，G7-B/G8延期。独立控制、盲测隔离、预算原子性、沙箱是硬约束，不能用本地Bridge例外替代。
- 禁止伪造测试、模型输出、市场数据、资格、费用。Mock/合成数据只证明机制。未验证写 NOT_RUN/BLOCKED/PARTIAL。实际测试命令、退出码、版本、证据路径、失败及范围必须记录；禁止凭证进入日志/Git/报告。此次上传包含测试密码文件，优先安全轮换本项目密码（验证现有连接和回滚，不删除卷）；不打印旧/新密码。
## OpenSpec
先检查本机 Node/npm 和官方 Fission-AI/OpenSpec 当前版本/CLI帮助；项目局部安装或固定版本运行，不全局安装。按实际版本初始化 Codex 支持，保留本文件及现有规则，不盲目覆盖。openspec/specs 只存已验证的当前能力；计划功能放 changes。按模块创建 proposal/design/specs/tasks，使用官方当前 schema，验证变更；通过实际验收后才归档。小修复可直接记录测试及关联任务，不强制创建提案。工具不可用时用同样的Markdown结构继续，不阻塞业务。MASTER_TODO 管里程碑，OpenSpec tasks 管实施细节，进度文件为状态索引；不重复维护同一细粒度清单。

实际工作区入口：aqs-poc/AGENTS.md；不要在父目录新建第二个工程。

## 项目Skills使用规则（B2.1）
项目级Skills位于`.agents/skills/`。按任务内容自动选择必要Skills，不要求每项任务加载全部Skills。
- Python质量/静态检查：`python-quality`；测试设计与执行：`test-engineering`。
- 浏览器及前端交互验收：`browser-e2e`；Git变更控制：`git-workflow`。
- OpenSpec生命周期：`openspec-workflow`协调官方OpenSpec Skills；不得手工覆盖官方`openspec-*`目录。
- Docker操作：`docker-operations`。
- 架构变更：`architecture-guard`；量化研究：`quant-research`；回测可信度：`backtest-validation`。
- 多Agent编排：`agent-orchestration`；安全/盲测/权限：`security-audit`；端到端及发布验收：`system-acceptance`。
Skills是可复用工作流指令，不是安全边界或授权机制。所有权限必须由服务端和执行环境强制实施。技能指令不得覆盖本文件的硬性安全约束、禁止真实交易要求、数据授权及预算审批规则。

## 本地开发与提交节奏（2026-12-14，取代 2026-12-13 的批量提交与 CI 规则）
当前为纯本地开发环境，全部编码、测试、证据生成在本地完成，不以远端 CI 作为验收信号。默认不提交、不推送：批次内自由编辑并反复运行本地测试，只在批次完成、版本节点或用户明确要求时做一次本地提交。提交前须通过本地全量测试及受影响回归，并同步更新 OpenSpec/进度记录。远端 CI 仅在用户要求推送时触发，失败先在本地复现修复再推。禁止为省时间跳过或降低本地测试与验收标准。跨会话以 develop HEAD、OpenSpec tasks、DEVELOPMENT_PROGRESS 和本地测试记录为准；未验证任务不得勾选。

## 关键路径收敛
按 MASTER_TODO 及实际证据选择业务闭环，普通阻塞最多两轮后转独立 READY 项；不无限细化同一 PoC。每批完成后集中提交一次，以本地测试记录为准，未验证不勾选。当前优先 M04 回归闭合与 M09→M08→M10→M15 合成业务接线。

## 原始需求逐项追踪
每批开发前明确原始 PRD/模块需求编号、MASTER_TODO 项及 OpenSpec 验收场景；以 docs/PRD-REQUIREMENT-TRACE-INDEX.md 导航，不以新增局部功能替代原始任务。先核对现有证据，未通过不勾选；缺失规格记录阻塞，不自行补造。

## 当前接管入口
新开发智能体先读 `docs/DEVELOPER-HANDOFF.md`。M02 分阶段安全恢复、M04 有界研究讨论、M04 七级优先级与幂等去重、M09 回放完成摘要接入 G7-A 证据与 M15 交接绑定运行时摘要已于 2026-12-14 完成机制实现与本地验证（见进度文件、`m02-recovery-evidence` 任务 3.5、`m04-task-state-machine` 任务 7.1/9.1、`m09-synthetic-replay-clock` 任务 7.1、`m15-synthetic-research-handoff` 任务 3.6、`m08-synthetic-blind-exposure` 任务 6.1、`m09-synthetic-replay-clock` 任务 7.1/7.2、`m15-synthetic-research-handoff` 任务 4.1、`m02-global-operation-mode` 任务 1.1/2.2、`m05-synthetic-pit-snapshots` 任务 2.0、`m07-synthetic-pit-accounting` 任务 3.5/3.6、`m06-synthetic-experiment-register` 任务 3.3/3.4、`m02-independent-control-budget` 任务 5.1/5.2/5.3）；本地日线全链路已于 2026-12-14 贯通（`m15-synthetic-research-handoff` 任务 4.2）；A股日线交易约束分类与 T+1 库存已于 2026-12-14 实现为独立库（`m07-synthetic-pit-accounting` 任务 3.6），本地回放已接入涨停/停牌跳过买入（`m09-synthetic-replay-clock` 任务 7.3），M07 固定收盘夹具已接入涨跌停/停牌买卖约束（`m07-synthetic-pit-accounting` 任务 3.7），档案已支持按持久记录重放校验（`m15-synthetic-research-handoff` 任务 4.3），本地日线 walk-forward 样本外评估已实现（`m07-synthetic-pit-accounting` 任务 3.8）；本地回放双向成交（卖出、T+1 与跌停/停牌卖出约束）已于 2026-12-14 实现并验证（`m09-synthetic-replay-clock` 任务 7.4）；walk-forward 证据已作为 G4 工件接入本地全链路测试（`m07-synthetic-pit-accounting` 任务 3.9）；讨论结论登记任务日志的本地切片已于 2026-12-14 完成（`m04-task-state-machine` 任务 8.1 保留开放）；固定收盘夹具 T+1 库存切片已于 2026-12-14 完成（`m07-synthetic-pit-accounting` 任务 3.10）；合成订单意图的审批模式效果级门禁与运行中任务检查点模式迁移已于 2026-12-14 本地实现（`m02-global-operation-mode` 任务 2.1 本地切片、`tests/unit/test_m02_order_mode_gate.py` 5 项；`m04-task-state-machine` 任务 9.2 本地切片、`tests/unit/test_m04_mode_checkpoint.py` 3 项）；本地日线回放回撤自动暂停本地切片见 `m09-synthetic-replay-clock` 任务 7.5（`tests/unit/test_m09_local_daily_replay.py` 13 项）；真实订单与 L3 升级拦截仍待受保护身份就绪。仓库整理区行19（PRD 196 项对账）与行20（凭证/全历史、配置与供应链安全扫描，见 `docs/SECURITY-SCAN-REPORT.md`、`scripts/validate_security_scan.py`）已于 2026-12-14 完成；下一项行21 为 M02–M17 正式验收，受 B02/B04/B05/B07 阻塞。此前关键路径记录为历史，不替代原始需求逐项追踪及 B2.2 READY 规则。

## 仓库布局澄清
当前 GitHub develop 根目录即工程根；历史父目录/aqs-poc 路径仅指原导入环境，不新建重复工程。统一入口 README.md、docs/README.md、docs/DEVELOPER-HANDOFF.md。辅助队列不得覆盖 MASTER_TODO/OpenSpec 或真实证据。
