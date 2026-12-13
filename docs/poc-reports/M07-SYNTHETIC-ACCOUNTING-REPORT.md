# M07 固定合成逐步会计基准（2026-12-12，Asia/Shanghai）

G-A 局部通过。通过 M05 合成快照库逐步读取，禁止过早、过晚、重复事件及迟到信号倒填。手算轨迹用合成价格 `[110, 115, 96, 90, 120]`，从 1000 单位开始，每次交易费 2：权益 `[1000, 998, 979, 971, 971]`，总费 4、总收益 `-29/1000`、最大回撤 `29/1000`。另验证不交易、无隐式末仓清算、峰值回撤及禁止负现金。

p311 Python 3.11.17、pytest 8.3.3、SQLite 3.53.4：`python -m pytest -q --tb=short tests/unit/test_m07_synthetic_close_accounting.py --basetemp=artifacts/m07-synthetic-pit-accounting/pytest-52578bc0-cc71-440a-8c18-8c851f01076b --junitxml=artifacts/m07-synthetic-pit-accounting/verified.xml` exit 0、7 passed。Ruff 0.17.7 对 `poc/backtest/synthetic_close_accounting.py tests/unit/test_m07_synthetic_close_accounting.py` 检查及格式验证 exit 0。OpenSpec 2.4.0 `validate m07-synthetic-pit-accounting --strict` exit 0。

下一合成观察的收盘值是固定代理，不是实际撮合。无双引擎、市场规则、真实业绩证据或正式 M06 登记/执行接线，AT04/M07-V 及依赖的补验仍开放。
