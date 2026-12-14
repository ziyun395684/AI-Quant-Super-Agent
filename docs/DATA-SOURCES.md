# 本地可用的日线数据（2026-12-14 用户告知）

用户于 2026-12-14 告知：`D:\操盘\_bt\data` 存放了 A 股日线数据，本项目在需要时可直接使用。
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

## 使用边界

- 授权范围：用户口令授权本项目**本地开发与合成验证**使用；真实研究准入、向外部发布或再分发仍需走 B05 正式数据授权（来源、许可、版本、PIT 口径），不得据此声称 B05 已解除。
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
