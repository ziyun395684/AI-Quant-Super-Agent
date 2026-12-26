## 1. G-A 合成数据

- [x] 1.1 规范批次及精确时点选择，覆盖迟发、修订、冲突重复与缺失隔离。
- [x] 1.2 完整输入的内容寻址快照，在本地 SQLite 重开后验证旧版本及损坏拒绝。合计 11 个专项通过，证据见 `docs/poc-reports/M05-SYNTHETIC-PIT-REPORT.md`。
- [x] 1.3 合成本地 G-A 八维质量评价与硬性否决：`poc/data/synthetic_quality.py` 对固定合成快照批次按完整性/准确性/一致性/时间准确性/时效性/唯一性/可追溯性/规则合规性加权评分（95/85 两档处置），重大缺陷（未来泄漏、未授权来源、篡改/摘要不符、规则/价格量/期货映射/盲测泄漏、未知时间戳）独立否决，低分与重大缺陷批次登记隔离，修复只接受更高报告版本重评且旧报告不可变。`tests/unit/test_m05_synthetic_quality.py` 7 项通过。边界：合成快照与调用方声明上下文，不接真实授权数据、D1–D7 正式准入或 M06/M07 下游联动。
- [x] 1.4 本地腾讯日线导出质量适配：`poc/data/local_daily.py` 新增 `evaluate_local_daily`，把用户提供的腾讯 A 股日线 CSV 冻结为 PIT 快照并调用八维质量引擎，来源标记 `TENCENT_DAILY_CSV`、血缘为文件 sha256、`formal_use_allowed` 恒为否；缺失交易日不填充，来源未授权硬性否决，缺省按各日线收盘计摄取时点。`tests/unit/test_m05_local_daily_ingestion.py` 新增 3 项（真实 `600000.csv` 冒烟、缺失交易日降完整性至 60 分档、未授权隔离），共 8 项通过。边界：用户授权仅覆盖本地开发验证（2026-12-14），正式数据授权/再分发与 D1–D7 准入仍留待后续（B05）。

## 2. 本地真实数据接入（本地机制）

- [x] T37 本机只读覆盖与拒绝护栏（2026-12-24）。文件身份、摘要与日期区间可核，区分候选与连续、疑似指数、复合和歧义文件。定向 12 项及关联回归 159 项通过。仅核验护栏，整卡 WAIT_EXT，2.1 与 B12 未解除。见[收据](../../../artifacts/v33/T37/local-261224-1411/result.json)。

- [x] T37 公开日报离线快照与增量更新，逐日核对上期所两份到期合约的本地字段、夜盘、费用、限价与保证金。覆盖和未接通来源见[本机范围](../../../docs/EXCHANGE-HISTORY.md)，不扩展正式准入。

- [x] 2.0 用户提供的本地日线 CSV 接入：`poc/data/local_daily.py` 的 `read_daily_csv`/`freeze_local_daily` 把导出 CSV 冻结为 `FrozenOHLCV` PIT 快照，日线在本交易日 15:00 收盘后才可用，价格须在最小变动价位上，OHLC/代码/成交量不合法整份拒绝。测试 `tests/unit/test_m05_local_daily_ingestion.py` 5 项（含对 `D:\操盘\_bt\data\600000.csv` 的真实文件端到端冒烟，文件缺失时跳过）。边界：数据来源/许可/PIT 日历与正式 DATA-01–09 验收仍属 B05，不在本项内。

- [x] 2.0a DAT-001–004 本地多数据源统一接入、主/备配置与交叉校验切片（2026-12-15，一期）：新增 `poc/data/local_data_sources.py`——规范化 JSON 配置 `aqs-local-data-sources-v1`（主数据源必填、备用列表有序、交叉校验列表可选；拒绝未知字段、不支持格式、重复 `source_id`、空/NUL 路径并给出确定性配置摘要），适配器注册表统一读取 `tencent_zh_csv`（复用 `read_daily_csv`）与 `standard_en_csv`（英文列名 + 文件名六位代码，容差处理浮点成交量导出尾差），`load_with_fallback` 按主源→备用顺序回退并记录每次失败原因，`cross_check_sources` 逐日逐字段比对主源与各交叉校验源（价格/成交量差异、两侧缺失、加载失败与重复 bar 均如实报告），提供确定性摘要/加载/校验渲染；新增 `scripts/run_local_data_sources.py`（`--validate`/`--load`/`--cross-check`/`--print-template` 恰选其一，错误或交叉校验不一致退出码 2）。测试 `tests/unit/test_m05_local_data_sources.py` 33 项（含对 `D:\操盘\_bt\data\raw_300534.csv` 的真实样例冒烟，文件缺失时跳过）。边界：仅本地 CSV 方言适配与配置/回退/比对机制，不含真实供应商采集、Bronze/Silver/Gold 分层、正式数据授权或 DAT-008 完整故障切换验收。

- [x] 2.0b DAT-005/DAT-006 本地市场字段与代码映射、本地日线增量更新切片（2026-12-15，一期）：新增 `poc/data/local_market_mapping.py`——中英文表头别名映射（`map_field_names` 大小写不敏感、未知列忽略、歧义/缺字段拒绝）、行项目化（`project_row`）、A 股代码规范化（`normalize_symbol` 输出 `EXCHANGE.CODE`，裸 6 位按首位推断 SH/SZ/BJ，覆盖 B 股 200/900 与北交所 920）、合成标的转换（`to_synthetic_instrument` → `SYN_<code>`）与本地 `universe.csv` 读取（`load_universe`）；新增 `poc/data/local_incremental.py`——`local_ingest_days` 记录已摄取日摘要与快照 ID，未摄取日冻结为 `FrozenOHLCV` 并写入 `FrozenOHLCVStore`，相同日同摘要幂等跳过（含更晚截止），相同日不同摘要按修订冲突整批拒绝且不写入，重复 bar/截止前不可用/偏离价位/坏 CSV 均拒绝，按标的维护水位（`watermark_before`/`watermark_after`）并按 `source_id` 隔离；新增 `scripts/run_local_incremental.py`（`--csv`/`--database`/`--source-id`/`--as-of`，错误退出码 2）。测试 `tests/unit/test_m05_local_market_mapping.py` 与 `tests/unit/test_m05_local_incremental.py` 共 40 项（含对 `D://操盘//_bt//data//universe.csv` 的真实样例冒烟，文件缺失时跳过）。边界：仅本地字段/代码映射与基于本地 CSV 导出的增量摄取机制，无真实供应商自动采集、交易日历/退市/历史成分映射与正式 DAT-005/DAT-006 验收。

- [x] 2.0c V3.2 R2-02 / P2-03.3：LAB 主备、质量摘要、知悉时点修订、非盲隔离和仅引用盲窗绑定均通过；见 [R2 执行记录](../../../DEVELOPMENT_PROGRESS.md)。实际盲域和正式授权不在本项。

- [x] 2.0d V3.3 T10 从授权历史构建可追溯研究池（2026-12-21，DEV）：新增 `poc/data/universe_snapshot.py`——`aqs-universe-snapshot-v1` 从临时中文列 CSV 与冻结日历构建时点研究池，保留原始代码/市场前缀/时区/成分资格/来源/修订与 Bronze/Silver/Gold 引用；按日与标的流式分片、稳定归并去重，停牌/退市/未来加入/缺失显式分类，主备回退与源冲突隔离，原始分母 = 保留 + 显式排除。扩展 `research_windows.validate_scan_sessions` 与 `UniverseSnapshot.scan_view`，扫描只暴露 3–24 个有序时点、1–16 个唯一合规标的的有界切片且不读 OOS/盲窗；16/24 LAB 上限保留。33 标的、305 合成交易日夹具覆盖同日修订、重复、停牌、退市、未来加入、坏源与对照冲突；分片重排不改变摘要，追加未来数据不改变早期候选/PIT 摘要。`tests/unit/test_r1_lab_stock_scan.py -k v33_t10` 2 passed，受影响回归 148 passed，Ruff 与 OpenSpec strict 通过。边界：仅本地合成 CSV 与冻结日历机制，不接真实数据授权、正式日历/历史成分、盲测或 OOS 权限；T16 真实路径仍关闭。

## 2. 未完成验收（截止 M17-V）

- [ ] 2.1 AT03 / POC-15 DATA-01–09 正式授权及质量：NOT_RUN，仅本地合成收盘点、合成八维质量引擎（任务 1.3）及本地腾讯日线导出质量适配（任务 1.4，用户授权仅限本地开发验证）。责任 M05+M02；B05 的数据授权、可信源注册及授权策略、标准化、真实交易日历/历史成分退市、实际期货合约与连续合约区分、正式分层及七项准入就绪后补验，候选列式工具需另行核验。
- [ ] 2.2 AT03 / POC-15 DATA-05/08/10、DATA-UI-46/47：NOT_RUN，无真实执行器或跨模块影响传播。责任 M05+M06/M07；在受保护快照/实验血缘接线、按步 PIT 与下游证据失效就绪后补验版本复现及违规查询。盲测另由 M08 独立存储和身份联验。
