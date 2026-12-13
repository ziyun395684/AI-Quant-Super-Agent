# M02：离线费用差异复核（2026-12-12）

**PASS：本地 SQLite 台账与合成归一化账单，只读复核。** AT09 仍 PARTIAL；M02-V 和 V1.0 未通过。没有发起调用、真实费用或结算，不新增 API、供应商、凭证或网络入口。

## 如何运行

从仓库根目录，使用可信的隔离台账副本和合成账单。不要直接指向运行中的业务数据库；不要提供真实账单或凭证。

```powershell
$py = "$HOME/.conda/envs/p311/python.exe"
& $py -m poc.budget.offline_cost_review --budget-db <隔离SQLite副本> --statement <合成JSON>
```

输入示例：`{"source":"synthetic","entries":[{"reservation_id":"00000000000000000000000000000001","actual_cents":0}]}`。输出到 stdout；退出 0 表示报告生成，不代表预留释放或账单可信。异常退出 2，无部分报告。`NO_STATEMENT_ENTRY` 不推断费用为零；零元账单对应开放预留仍为 `REVIEW_REQUIRED`。

## 证据

Windows PowerShell、p311 Python 3.11.17、SQLite 3.53.4、SQLAlchemy 2.1.9、pytest 8.3.3、Ruff 0.17.7、Node 22.23.1、npm 10.9.8、项目局部 OpenSpec 2.4.0。`$dir='artifacts/m02-offline-cost-review'`；`$stamp` 为每次运行的新时间戳。下列证据保留在本地，不暂存数据库和生成文件。

| 场景 / 需求 | 实际命令（在仓库根目录） | 观察及证据 |
|---|---|---|
| 首轮环境故障 | `& $py -m pytest tests/unit/test_offline_cost_review.py -q --junitxml="$dir/target.xml"` | exit 1；18 项在 `tmp_path` 设置阶段报 WinError 5，默认用户临时目录不可读。原 JUnit 保存为 `target-initial-winerror5.xml`。改用项目内新 `--basetemp`，不修改共享权限、测试条件或依赖。 |
| AT09 / RES-UI-46/47 只读专项 | `& $py -m pytest tests/unit/test_offline_cost_review.py -q --tb=short --basetemp="$dir/tmp-target-$stamp" --junitxml="$dir/target.xml"` | exit 0，18 passed。真实 SQLite + CLI 子进程验证精确差异，所选目录不新增文件、输入字节不变。异常包括重复、行数/字节超界、金额异常、非法状态、文件缺失和 schema 不匹配。 |
| 现有账本端到端烟测 | `Get-Content -Raw "$dir/ledger-smoke.py" \| & $py - \| Tee-Object -FilePath "$dir/ledger-smoke.log"` | exit 0。使用现有工作树 `poc/budget/ledger.py`（Git blob hash `58ef80c5bd855595efadc6d778645c164310cac8`），在新隔离 SQLite 建四级账户并将 200 分预留标为 UNKNOWN。CLI 复核 0 分合成账单得 `REVIEW_REQUIRED`；四级仍各预留 200 分、已花 0 分，SQLite 文件字节完全一致。脚本、JSON、运行日志和专用库见 `$dir/ledger-f32be774b13c46219da3cdcf32bfd237/` 及上述证据目录。 |
| 单元回归 | `& $py -m pytest tests/unit -q --tb=short --basetemp="$dir/tmp-unit-$stamp" --junitxml="$dir/unit.xml"` | exit 0，184 passed（实际混合工作树，含既有未提交组件）。 |
| 静态与规范 | `ruff check`、`ruff format --check`（新增的两个 `.py` 文件）；`.tools/openspec/node_modules/.bin/openspec.cmd validate m02-offline-cost-review --strict`；`git diff --check` | 均 exit 0。 |

未运行 MySQL 对账、授权账单源接线或任何真实费用确认。不归档 `m02-offline-cost-review`；真实账单来源和费用归因待验。独立保护部署仍按 B07 和 `m02-sandbox-artifact-boundary` 2.2c 跟踪；不可信执行入口保持关闭。
