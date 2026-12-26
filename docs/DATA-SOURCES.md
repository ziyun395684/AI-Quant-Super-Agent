# 本地可用的日线数据（2026-12-14 用户告知）

2026-12-26 补充 [T37 交易所公开日报、可重放来源及适用范围](EXCHANGE-HISTORY.md)。原通达信 v1 的两个整数列名未经全市场确权。上期所 RB2701、RB2705 在已核日期的顺序经官方逐日核实为持仓量、成交量。未经核对的 v1 字段和既有导出不得作为可成交量或换月依据。

用户于 2026-12-14 告知：`D:\操盘\_bt\data` 存放了 A 股日线数据，本项目在需要时可直接使用；用户于 2026-12-14 晚进一步确认该数据来自**腾讯证券日线接口**，本地开发先用这份数据，后续整系统完成后再按需补充数据源。
该目录在仓库之外，**不复制进 Git、不提交、不打包**；本文件只记录位置、格式与限制。

## 目录结构与规模

| 路径 | 内容 | 规模 |
|---|---|---|
| `D:\操盘\_bt\data\daily\` | `<code>.pkl` 单只股票日线，列 `date, open, close, high, low, volume, turnover, amount` | 5,928 个文件，约 1.2 GB |
| `D:\操盘\_bt\data\daily_hfq\` | 同上结构，后复权版本 | 668 个文件，约 238 MB |
| `D:\操盘\_bt\data\raw\` | 空目录 | 0 |
| `D:\操盘\_bt\data\*.csv` | 37 个根级 CSV，见下 | 约 1.4 MB |

根级 CSV：

- `600000.csv` 等 31 个：中文列名 `日期,股票代码,开盘,收盘,最高,最低,成交量,成交额,振幅,涨跌幅,涨跌额,换手率`；单文件约 1,000–1,700 行。抽查 `600000.csv` 为 1,199 行、2021-01-04 至 2025-12-12（同一文件覆盖全市场？实际只含自身代码）。
- `coverage.csv`：5,928 行 `code,last,first,n`，最早 1990-12-19、最新 2026-12-14，可按此判断可用区间。
- `universe.csv`：5,953 行 `code,name,status`（如 `1,平安银行,上市`）；代码为去掉市场前缀的数字串，使用时需补 `SZ`/`SH`/`BJ` 前缀。
- `fetch_failed.csv`：30 行 `code,reason`，均为北交所 900xxx（腾讯接口无数据）。
- `calib_q.csv`：`code,date,peak,bottom,q`，为策略/校准用中间结果，不是原始行情。
- `raw_300534.csv`：1,669 行英文列 `date,open,close,high,low,volume,turnover,amount,vwap`，单只样例。

## 读取限制

- `daily/`、`daily_hfq/` 的 pkl 由较新版 pandas 写出（含 `StringDtype` 内部状态）。当前 p311（numpy 1.26.4 / pandas 2.3.3）报 `ModuleNotFoundError: numpy._core.numeric`，p312（numpy 2.5.4 / pandas 2.3.3）报 `NotImplementedError: StringDtype(...)`，两者都无法直接反序列化。
- 需要时用写入侧相同版本的 pandas，或改读根级 CSV、或让用户重新导出为 parquet/CSV；不为了读这份数据去改动共享 p311 环境。
- CSV 是 UTF-8 带中文表头，`pandas.read_csv` 默认即可；日期列为字符串，需显式解析。

## 代码内读取

```python
from datetime import datetime
from zoneinfo import ZoneInfo
from poc.data.local_daily import freeze_local_daily

snapshots = freeze_local_daily(
    Path(r"D:\操盘\_bt\data\600000.csv"),
    as_of=datetime(2026, 12, 14, 18, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
)
```

`freeze_local_daily` 把每根日线冻结成 `FrozenOHLCV` PIT 快照（标的记为 `SYN_<代码>`，日线在本交易日 15:00 收盘后才可用）；
`read_daily_csv` 只做解析与校验。实现见 `poc/data/local_daily.py`，测试见 `tests/unit/test_m05_local_daily_ingestion.py`。

## 多数据源配置（本地）

`poc/data/local_data_sources.py` 提供本地多数据源统一接入、主/备配置与交叉校验，命令行入口为 `scripts/run_local_data_sources.py`（配置为 JSON 文件，格式标识 `aqs-local-data-sources-v1`）：

```bash
# 1. 生成示例配置（按实际本地路径修改）
<python> scripts/run_local_data_sources.py --print-template > config/data_sources.json

# 2. 校验配置（主数据源必填，备用/交叉校验可选，重复 source_id 与未知字段拒绝）
<python> scripts/run_local_data_sources.py --config config/data_sources.json --validate

# 3. 主数据源加载，失败时按 backups 顺序回退并列出失败原因
<python> scripts/run_local_data_sources.py --config config/data_sources.json --load

# 4. 与交叉校验源逐日逐字段比对（不一致或加载失败退出码 2）
<python> scripts/run_local_data_sources.py --config config/data_sources.json --cross-check
```

- `tencent_zh_csv`：中文表头导出（同 `read_daily_csv`，代码列在 CSV 内，成交量按导出手数原值记录）。
- `standard_en_csv`：英文列名 `date,open,close,high,low,volume`（如 `raw_300534.csv`），六位代码取自文件名结尾；成交量须为非负整数（容差 1e-6 处理浮点导出尾差），按源文件数值原样记入 `volume_lots`，不做量纲换算；交叉校验只在同量纲数据源间进行。
- 每条源记录包含 `source_id`、`provider`、`format`、`path`；`--load` 输出加载源、角色（`primary`/`backup`）、日线数量与文件 SHA-256 摘要；`--cross-check` 输出比对根数、一致根数、字段差异、校验源缺失与主源缺失明细。
- 仅限本地 CSV 方言与本地配置，不代表正式数据授权、再分发许可、真实供应商采集或 DAT-008 正式故障切换验收。

## 回测夹具直连

```python
from poc.backtest.local_daily_close import run_local_close_backtest
from poc.backtest.synthetic_close_accounting import FixedThreshold

result = run_local_close_backtest(
    Path(r"D:\操盘\_bt\data\600000.csv"),
    store_path=Path("build/snapshots.sqlite"),
    config=FixedThreshold(initial_cash=1_000_000, threshold_ticks=800, fee_per_change=1),
)
```

把日线切成逐日 PIT 快照后交给 M07 固定收盘夹具；成交只发生在下一收盘，价格按 0.01 元整数刻度记账。

## 本地字段/代码映射与增量摄取（DAT-005/DAT-006 本地切片）

- 字段映射：`poc/data/local_market_mapping.py` 的 `map_field_names` 把中文腾讯表头或英文表头映射到统一规范字段（`date`/`code`/`open`/`close`/`high`/`low`/`volume`，可选 `amount`/`turnover`/`pct_change`/`change`/`amplitude`），未知列忽略，缺必填字段或同一字段出现多列时拒绝；`project_row` 按映射从一行提取规范字段。
- 代码映射：`normalize_symbol` 接受 `SH600000`、`SH.600000`、`600000.SH` 与裸 6 位代码（按首位推断：6→SH、0/2/3→SZ、4/8/92→BJ、90→SH）；`to_synthetic_instrument` 转为本地快照使用的 `SYN_<code>`；`load_universe` 读取 `universe.csv`（`code,name,status`）并按规范代码索引。
- 增量摄取：`poc/data/local_incremental.py` 在同一 SQLite 中维护 `local_ingest_days`（`source_id`/`instrument`/`day`/`bar_digest`/`snapshot_id`），仅把未摄取交易日冻结为 `FrozenOHLCV` 写入 `FrozenOHLCVStore`；已摄取日同摘要跳过（幂等），摘要不同视为修订冲突并整批拒绝、不写入任何部分数据；截止时点前未可用的日线直接拒绝。
- 命令：`python scripts/run_local_incremental.py --csv <日线CSV> --database <快照库.sqlite3> --as-of 2021-01-06 [--source-id TENCENT_DAILY_CSV]`（`--as-of` 支持 `YYYY-MM-DD` 取当日 15:00 上海时间或 ISO datetime）。
- 边界：仅为本地映射与基于本地导出的增量机制；不含真实供应商自动采集与调度，正式数据授权/再分发仍待 B05。
## 使用边界

- 授权范围：用户口令授权本项目**本地开发与合成验证**使用；真实研究准入、向外部发布或再分发仍需走 B05 正式数据授权（来源、许可、版本、PIT 口径），不得据此声称 B05 已解除。2026-12-14 晚用户确认数据来源为腾讯证券日线，并以「先用这个数据，后续整系统完成后再补充数据源」明确本地开发阶段不再因数据源缺失而阻塞；补充数据源与正式许可留待后续。
- 本地质量评价：`evaluate_local_daily`（`poc/data/local_daily.py`）将 CSV 冻结为 PIT 快照并生成八维质量报告（来源 `TENCENT_DAILY_CSV`、血缘为文件 sha256、`formal_use_allowed` 恒为否）；真实 `600000.csv` 冒烟测试通过。
- 数据只能作为真实行情输入到本地流程；不得把真实行情结果伪造成合成证据，也不得替换 PoC 的授权夹具与盲测隔离要求。
- PIT 用时以 `coverage.csv` 的 `first/last` 与 `universe.csv` 的上市状态自行构造可用性，不能用未来数据回填。

## 回放直连（M09）

```python
from poc.replay.local_daily_replay import run_local_replay
digest = run_local_replay(
    Path(r"D:\操盘\_bt\data\600000.csv"),
    database=Path("replay.sqlite"),
    run_id="SYNTH-LOCAL-RUN",
    account_id="SYNTH-LOCAL-ACCOUNT",
    threshold_ticks=700,   # 元 × 100
)
```

摘要绑定冻结计划、逐 tick 回执与账户账本，可直接作为 M10 的 G7-A 工件。仅合成撮合与固定账本，不代表真实成交。

## 通达信扩展市场期货日线（2026-12-16 用户本地下载）

用户于 2026-12-16 晚在通达信客户端“盘后数据下载 → 扩展市场行情日线”勾选“下载所有国内期货日线数据”（区间 2009-12-01 起），数据落盘在本机 `D:\tongdaxin\vipdoc\ds\lday`（仓库外，不复制进 Git、不提交）。

- 规模（2026-12-16 实测）：1,149 个 `.day` 文件，约 23 MB。市场前缀：`28` 郑商所、`29` 大商所、`30` 上期所、`47` 中金所、`66` 广期所；`42`（`T001`–`T036`、`IMCI`）为非期货扩展品种，已排除。主力连续（`<品种>L9.day`）共 87 个，其中 86 个可用；`29#BBL9.day`（胶合板主连）第 647 条开高低收不一致，解析器拒绝，不修补。可用文件共 593,365 条日线，覆盖 2009-12-01 至 2026-12-16。
- 文件格式：每条记录 32 字节 `<I4f2iI`：日期（uint32，`YYYYMMDD`）、开/高/低/收（float32）、成交量（int32，手）、持仓量（int32）、末 4 字节（较新记录为疑似结算价 float32，旧记录为 0，导出时留空）。与股票 `.day`（价格按 ×100 整数存）不同，解析后规范为两位小数；成交量/持仓量不做单位换算。
- 解析与导出：`poc/data/tdx_futures_daily.py`（`parse_tdx_futures_day` / `scan_tdx_futures_dir` / `write_tdx_futures_csv`，只读、校验日期严格递增与 OHLC 区间、字段非法即拒绝）；命令行 `scripts/run_local_futures_import.py`：
  ```bash
  <python> -X utf8 scripts/run_local_futures_import.py --list
  <python> -X utf8 scripts/run_local_futures_import.py --export-main --out-dir artifacts/tdx-futures
  <python> -X utf8 scripts/run_local_futures_import.py --contracts 29#AL9,30#RBL9 --out-dir artifacts/tdx-futures
  ```
  `--export-main` 于 2026-12-16 实跑导出 86 个 CSV、201,433 条到 `artifacts/tdx-futures`（被 `.gitignore` 的 `/artifacts/**` 忽略），文件名为 `<market>_<symbol>.csv`，UTF-8 中文表头（日期、合约代码、交易所、开盘、最高、最低、收盘、成交量、持仓量、结算价）；异常文件跳过并在输出中列明，存在异常时退出码 2。
- 边界与已知限制：`L9` 主力连续是换月拼接序列，跳空未复权，且不含合约乘数、最小变动价位、保证金与夜盘归属；末字段疑似结算价在个别品种存在滞后/旧值（如 `29#AL9.day` 2026-12-15 与 16 日相同），使用前需与交易所结算价核对。尚未接入 M05 PIT 快照、回测或控制台数据中心，`local_rollover` 仍只演示双合约合成换月。
