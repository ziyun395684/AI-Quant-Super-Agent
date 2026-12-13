# M05 合成时点与快照证据（2026-12-12，Asia/Shanghai）

G-A 局部通过，不关闭 M05-V 或 AT03。固定合成整数价格；三个 UTC 时间记录，非实时模拟。原始批次为内存不可变元组及 SHA-256，不是正式 Bronze 存储。仅快照 SQLite 持久化；重复保存不覆盖受损内容。

| 编号 | 已验证 | 范围 |
|---|---|---|
| POC-15 DATA-01/03 | 原始批次冻结、重复行保留于原始批次；查询去重、冲突拒绝、选用批次摘要 | 合成内存批次 |
| DATA-04/05、DATA-UI-43/44 | 缺失与隔离阻止冻结，不填充或回退；未来事件、迟发、修订边界、快照早读均拒绝 | 历史合成精确键 |
| DATA-08/10、DATA-UI-45 | 修订不改变既有快照、跨连接重开复现、内容损坏拒绝、保留已选批次引用 | SQLite 内容寻址；不代表正式实验端血缘 |

p311 Python 3.11.17、pytest 8.3.3、SQLite 3.53.4：从工程根运行 `python -m pytest -q --tb=short tests/unit/test_m05_synthetic_pit.py --basetemp=artifacts/m05-synthetic-pit-snapshots/pytest-<本轮生成UUID> --junitxml=artifacts/m05-synthetic-pit-snapshots/verified.xml`，exit 0、11 passed（首次同范围 `final.xml` 后按 Ruff UTC 建议修改并定向回归）。Ruff 0.17.7 初查指出 Python 3.11 UTC 别名用法，修正后 `ruff check poc/data tests/unit/test_m05_synthetic_pit.py` 与 `ruff format --check poc/data tests/unit/test_m05_synthetic_pit.py` 均 exit 0；OpenSpec 2.4.0 `validate m05-synthetic-pit-snapshots --strict` exit 0。

未验范围、补验责任和触发条件见 `openspec/changes/m05-synthetic-pit-snapshots/tasks.md`。未接真实源和未通过正式授权，不写生产数据，不接盲测存储，无交易或执行入口。
