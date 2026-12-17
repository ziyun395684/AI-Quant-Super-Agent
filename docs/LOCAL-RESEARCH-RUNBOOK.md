# 本地研究端到端运行手册（一期 / 从零跑通）

本文给出一条**可复制、可核验**的本地研究闭环路径：从一份日线 CSV 开始，跑完数据质量评价、实验登记与回测、稳健性、样本外 walk-forward、参数搜索、蒙特卡洛重采样、回测与模拟盘并列对比，最后产出主报告、横向对比报告、失败归档报告与结果自动分析报告。

## 边界

本 runbook 仅覆盖本地合成与本地日线研究链路；不接真实订单、真实资金或真实费用，不构成 Mxx-V / AT01–13 正式验收，也不替代多 Agent 协作与控制台长驻服务的手工启动。

所有产物都写在你指定的本地目录，全程不联网、不 commit、不 push、不触发 CI。

## 1. 环境准备

- 工作目录：`D:\quantity\ownerquanty\AI-Quant-Super-Agent\aqs-poc`（下称仓库根）
- Python：项目使用 `C:\Users\hbq\.conda\envs\p311\python.exe`（下称 `<python>`；文档中命令统一写作 `python`，请替换为你本机的解释器）
- 无需安装额外依赖；所有读写都在仓库内与 `--out-dir` 指定的目录中
- 可选配置：`config/evaluation_defaults.json`（TBD-006/007/009/016 的默认值已写好，后期改配置即可，不用改代码）

## 2. 准备输入 CSV

腾讯日线导出格式，UTF-8，表头固定七列：

```csv
日期,股票代码,开盘,收盘,最高,最低,成交量
2021-01-04,600000,7.28,7.30,7.37,7.19,629069
2021-01-05,600000,7.32,7.72,7.72,7.16,538592
2021-01-06,600000,7.31,7.40,7.40,7.25,410000
2021-01-07,600000,7.40,7.20,7.41,7.18,390000
```

把文件放到任意本地路径，下文用 `<csv>` 指代它的绝对路径。至少 4 行数据才能让全套分析环节都产生有效证据。

## 3. 一条命令跑通（推荐）

```bash
python -X utf8 scripts/run_local_runbook.py --csv <csv> --out-dir artifacts/runbook
```

编排器按顺序执行 4 步、核验每步产物、写出运行清单报告 `runbook-report.md`，并打印确定性「运行清单摘要」。任一步失败立即停止、退出码 2，同时写出记录失败的清单报告。

先看命令、不执行：

```bash
python -X utf8 scripts/run_local_runbook.py --csv <csv> --out-dir artifacts/runbook --dry-run
```

只核验既有产物、不重跑：

```bash
python -X utf8 scripts/run_local_runbook.py --csv <csv> --out-dir artifacts/runbook --verify-only
```

## 4. 分步可复制命令

编排器就是把下面四条命令串起来，逐条手工执行效果等价（`--csv`、`--out-dir` 下的路径请替换为你的实际路径）。

### 4.1 research — 主研究链

```bash
python -X utf8 scripts/run_local_research.py --csv <csv> --database artifacts/runbook/research.sqlite3 --protocol-id SYNTH-RUNBOOK --attempt-id SYNTH-RUNBOOK-ATTEMPT-1 --report artifacts/runbook/research-report.md --quality --robustness --walk-forward --parameter-search --bootstrap --backtest-replay --replay-evaluation --analysis --replay-database artifacts/runbook/replay.sqlite3 --bootstrap-samples 20 --train-days 2 --test-days 2 --thresholds 1,5,20
```

一次调用完成：生效配置评价与数据质量报告节 → 实验登记/固定阈值收盘回测 → 阈值敏感性与费用压力 → 训练/测试窗口 walk-forward → 阈值参数搜索 → 日收益 bootstrap 重采样 → 回测与模拟盘并列对比 → 模拟盘自动评价报告 → 研究结果自动分析报告节 → 主报告。终端会打印 9 类确定性证据摘要。

预期产物：`research.sqlite3`（实验登记库）、`replay.sqlite3`（回放账本）、`research-report.md`（主报告）。

### 4.2 comparison — 协议横向对比

```bash
python -X utf8 scripts/run_local_research.py --database artifacts/runbook/research.sqlite3 --compare SYNTH-RUNBOOK --report artifacts/runbook/comparison.md
```

只读登记库，不产生新实验。预期产物：`comparison.md`。

### 4.3 failure-archive — 失败与取消尝试归档

```bash
python -X utf8 scripts/run_local_research.py --database artifacts/runbook/research.sqlite3 --failures "" --report artifacts/runbook/failures.md
```

预期产物：`failures.md`（无失败项时也会生成一份说明性报告）。

### 4.4 result-analysis — 研究结果自动分析

```bash
python -X utf8 scripts/run_local_research.py --database artifacts/runbook/research.sqlite3 --analyze SYNTH-RUNBOOK --report artifacts/runbook/analysis.md
```

只读登记库，按生效 TBD-006 占位门槛自动判定每个完成尝试是否通过（`PASS_PROVISIONAL` / `FAIL_PROVISIONAL`），并基于已记录权益点做确定性算术归因（总收益率、最大回撤、累计手续费拖累、费用前账面权益变动、交易事件、持仓占比），失败/取消/未结束尝试单列且不补写指标；不调用模型，不构成正式评价或研究级资格。可加 `--eval-config` 切换门槛。预期产物：`analysis.md`。

## 5. 产物清单与核验

| 产物 | 来源 | 含义 |
| --- | --- | --- |
| `research.sqlite3` | 4.1 | 冻结协议、尝试、结果与诊断 |
| `replay.sqlite3` | 4.1 | M09 模拟盘回放账本 |
| `research-report.md` | 4.1 | 主报告，含全部证据节、结果自动分析节与生效配置节 |
| `comparison.md` | 4.2 | 已登记完成尝试的横向对比 |
| `failures.md` | 4.3 | 失败/取消尝试归档 |
| `analysis.md` | 4.4 | 研究结果自动分析（占位门槛判定 + 归因摘要） |
| `runbook-report.md` | 编排器 | 步骤、命令、退出码、产物核验、运行清单摘要 |

核验方式：跑 `--verify-only`，或直接看 `runbook-report.md` 的「步骤结果」表；四步均「通过」即闭环成立。

## 6. 配置与常用变体

```bash
# 用自定义评价配置（缺字段回退内建默认，未知字段拒绝）
python -X utf8 scripts/run_local_runbook.py --csv <csv> --out-dir artifacts/runbook --eval-config config/evaluation_defaults.json

# 换协议/尝试标识（同一产物目录重跑时建议换新 ID 或新目录，避免登记库冲突）
python -X utf8 scripts/run_local_runbook.py --csv <csv> --out-dir artifacts/runbook-2 --protocol-id SYNTH-RUNBOOK-2 --attempt-id SYNTH-RUNBOOK-A2

# 调重采样样本数与 walk-forward 窗口
python -X utf8 scripts/run_local_runbook.py --csv <csv> --out-dir artifacts/runbook --bootstrap-samples 50 --train-days 3 --test-days 2

# 自定义运行清单报告位置
python -X utf8 scripts/run_local_runbook.py --csv <csv> --out-dir artifacts/runbook --report artifacts/runbook/custom-runbook.md

# 单独追加交易成本压力测试报告节（费用倍数，含零费用反事实；runbook 主链未默认启用）
python -X utf8 scripts/run_local_research.py --csv <csv> --database artifacts/research.sqlite3 --protocol-id SYNTH-CS --attempt-id SYNTH-CS-A1 --fee-per-change 5 --cost-stress --cost-multipliers 0,1,2,3,5,10 --report artifacts/reports/cost-stress.md
```

`config/evaluation_defaults.json` 覆盖 TBD-006 策略评价门槛、TBD-007 八维权重、TBD-009 数据质量准入/探索阈值、TBD-016 综合评分归一化边界；主链也可直接用 `--eval-config` 传给 `run_local_research.py`。默认值均为**非最终占位**，正式口径仍待人工决策。

## 7. 故障排查

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `runbook 预检失败：CSV not found` | 路径不存在或不是文件 | 核对 `--csv` 绝对路径 |
| `runbook 预检失败：CSV is empty` | 空文件 | 换成有效日线导出 |
| `评价配置错误` / 退出码 2 | 配置有未知字段、权重和≠100、阈值越界 | 修 `eval-config` 指向的 JSON |
| `runbook 未完成：存在失败步骤或产物缺失` | 某步退出码非零或产物未写出 | 查 `runbook-report.md` 的失败行与终端 stderr |
| 重跑同一目录报登记库冲突 | 同协议/尝试已冻结 | 换 `--protocol-id`/`--attempt-id` 或换新 `--out-dir` |
| 证据节数值异常 | CSV 行数不足或窗口设置过大 | 至少 4 行数据；调小 `--train-days`/`--test-days` |

## 8. 多 Agent 协作与控制台（手工章节）

以下为长驻服务或交互式流程，不纳入自动编排（编排器只跑可一次性完成、可确定性核验的研究链）。所有命令均在仓库根执行，数据库路径按各自 `--help` 指定：

- `scripts/run_local_plan.py`：研究计划/任务自动生成（`--database`、`--topic`、`--memory-database` 等）
- `scripts/run_local_topic.py`：人工指定研究课题与假设登记、重复性检查与计划联动（`--database`、`--topic`、`--symbol`、`--hypothesis`、`--check-only`、`--list`、`--plan-database`）
- `scripts/run_local_strategy.py`：本地策略代码版本、可复用组件与研究迭代登记（`--database` 加 `--print-template`/`--register-version`/`--show-history`/`--register-component`/`--list-components`/`--record-iteration` 恰选其一，配 `--strategy-id`、`--code-file`、`--parent-version`、`--message`、`--name`、`--description`、`--from-version`、`--to-version`、`--hypothesis-id`、`--note`）
- `scripts/run_local_data_sources.py`：本地多数据源配置校验、主源/备用回退加载与交叉校验（`--config` 加 `--validate`/`--load`/`--cross-check` 恰选其一，或 `--print-template` 输出示例配置）
- `scripts/run_local_strategy_dossier.py`：从本地策略注册中心生成策略研究档案（`--database`、`--strategy-id`、`--version`，可选 `--output` 写出 Markdown；含策略说明书、参数及运行配置、原样完整源代码、风险及适用条件说明书，未找到版本或记录损坏退出码 2）
- `scripts/run_local_strategy_forge.py`：确定性策略逻辑设计、代码生成、自检与机械修复（`--mode`、`--threshold-ticks`、`--fee-per-change`、`--initial-cash`、`--max-drawdown-pct`，可选 `--candidate-code-file`、`--output`、`--report`、`--database`+`--strategy-id` 登记；自检未通过退出码 2）
- `scripts/run_local_incremental.py`：本地日线 CSV 增量摄取到冻结 PIT 快照库（`--csv`、`--database`、`--source-id`、`--as-of`；重复摄取幂等，已摄取交易日被改写按修订冲突整批拒绝并退出码 2）
- `scripts/run_local_rollover.py`：本地双合约日线换月机制演示（`--old-csv`、`--new-csv`、`--decision-day`、`--units`、`--fee-per-leg`，可选 `--output`；决策日收盘观察、下一共同交易日收盘执行，拒绝时退出码 2）
- `scripts/run_local_futures_import.py`：本地通达信期货日线（`--source-dir`，默认 `D:\tongdaxin\vipdoc\ds\lday`）只读清单与 CSV 导出（`--list`、`--export-main` 全部主力连续 `L9`、`--export-all` 或 `--contracts 29#AL9,30#RBL9` 恰选其一；`--out-dir` 默认 `artifacts/tdx-futures`，可选 `--verbose`；跳过非期货前缀 `42` 与异常文件并在输出列明，存在异常时退出码 2）
- `scripts/run_local_hypothesis.py`：本地研究假设候选生成（`--csv`、`--template momentum|reversion|range_breakout`、`--lookback-days`、`--horizon-days`、`--threshold-ticks`，可选 `--output`；默认 `--engine template` 纯模板填充；`--engine llm` 配合 `--model-config-database`、`--model-secrets-dir`、可选 `--agent-id A02`/`--actor` 由该角色模型生成陈述，严格 JSON 校验，非法输出或调用失败确定性回退模板并记录原因；输出 `CAND-` 候选，须人工确认后另行登记）
- `scripts/run_local_discussion.py`：本地多 Agent 讨论单轮演示（`--database`、`--topic`、`--goal`、`--end-condition`、`--participants A02,A06`、`--max-rounds`、`--model-config-database`、`--model-secrets-dir`，可选可重复 `--evidence-ref`；每个参与角色用自身模型配置生成 `{"claim":...}` 发言写入既有讨论库，开场前预检全部角色，错误退出码 2）
- `scripts/run_local_reproducibility.py`：本地复现说明（可重复 `--data`、可选可重复 `--dependency`、可选 `--output`；记录文件 SHA-256/字节数与当前 Python/系统/架构环境，不安装依赖、不核验授权）
- 本地控制台模型配置页：`python scripts/run_dashboard_service.py --port 8766` 后打开 `http://127.0.0.1:8766/#models`，按 A00–A09 角色配置提供方/Base URL/模型/参数与 API 密钥（密钥经 Windows 当前用户 DPAPI 加密保存在 `artifacts/model-secrets/`，页面只显示掩码），可保存并“测试连接”；错误或未配置密钥时给出明确提示。配置启用后，A02 假设生成（`run_local_hypothesis.py --engine llm`）与讨论参与角色发言（`run_local_discussion.py`）会按各自角色配置调用模型；模型输出均经严格 JSON 校验，失败时假设生成确定性回退模板、讨论发言直接拒绝，调用审计不记录密钥或正文；左侧导航“调用记录”页（`http://127.0.0.1:8766/#model-audits`）只读分页展示配置更新、连通测试与模型调用结果（每页 10 条，显示当前页/总页数与总条数，可上一页/下一页；角色、动作、提供方/模型、HTTP 状态、耗时、Token 用量与失败原因码），模型配置页本身只保留角色配置卡片。角色卡片默认收起，仅显示状态徽标与当前配置摘要（提供方 · 模型 · Base URL），点击“配置”展开表单/保存/测试按钮与元信息（展开占满整行），点击“收起”恢复摘要。
- `scripts/run_local_memory.py`：本地研究记忆登记与查询（`--register`/`--query` 两个子路径）
- `scripts/run_chat_service.py`：多 Agent 群聊服务（`--database`、`--tasks-database`、`--research-database`、`--port`、`--host`，`--host` 默认 `127.0.0.1`，`0.0.0.0` 仅容器内配合回环端口映射时显式使用；另可选 `--model-config-database`、`--model-secrets-dir`、`--tdx-futures-dir`、`--stock-csv-dir`、`--research-out-dir` 启用 A00 自然语言规划与本地研究执行）
- `scripts/run_dashboard_service.py`：控制台与十个只读中心（`--database`、`--chat-database`、`--tasks-database`、`--dist`、`--port`、`--host`，`--host` 默认 `127.0.0.1`；可选 `--tdx-futures-dir`、`--stock-csv-dir`、`--research-out-dir`）
- 群聊自然语言研究用法（配置 `tasks-database` 与各角色模型后）：人类在公共群聊发送如 `帮我研究一下螺纹钢主力` 或 `研究一下 600000`，确定性管理指令未命中时后台调用 A00 角色模型输出严格 JSON `{"action":"research","market":"futures|stock","instrument":"..."}`，只读解析本地通达信主连 `*L9.day` 或股票 CSV 后创建普通 M04 任务，由本地 Worker 用最近 250 根日线调用本地研究工具（合成 PIT 快照/实验登记/固定阈值夹具）并写出 Markdown 报告，群聊收到 A00 确认与 `SYSTEM` 终态回执（摘要、报告路径、证据摘要）；闲聊/`{"action":"none"}` 不建任务，歧义品种（如 `股指`）由 A00 列出候选澄清，模型失败或非法输出只发失败卡片不建任务；调用记录页（`#model-audits`）出现 A00 `invoked` 审计。确定性管理指令（如 `创建任务 TASK-9 优先级 P2`）优先且不调用模型。研究请求仅基于本地数据窗口，不做换月复权/保证金/交易动作，不构成投资建议。

先分别确认各自 `--help`，再按需启动；这些服务属于一期「多 Agent 交流协作」主线，与本文研究链并行而非前置依赖。

### 8.1 Docker 本机运行（可选，仅个人本机）

需要 Docker Desktop；镜像定义在 `infrastructure/app/`，编排在 `infrastructure/compose.app.yaml`。定位是**本机个人使用**的封装，不是正式发布物，也不替代 M16/M17 二期验收。

- 构建并启动（固定发布到 `127.0.0.1:8770`，端口冲突时可先设 `AQS_CONSOLE_PORT=8780`）：

  ```bash
  docker compose -p aqs-app -f infrastructure/compose.app.yaml up -d --build
  ```

- 打开 `http://127.0.0.1:8770/#models` 配置角色模型，`http://127.0.0.1:8770/#model-audits` 查看调用记录；控制台已内置群聊路由，无需另起 `run_chat_service.py`。在公共群聊窗口发送 `帮我研究一下螺纹钢主力` 或 `研究一下 600000` 即可触发 A00 规划、本地研究任务执行与回执（详见第 8 节说明）。
- 本地数据挂载：Compose 默认把宿主 `D:/tongdaxin/vipdoc/ds/lday` 只读挂到容器 `/data/tdx-futures/lday`（通达信期货主连日线），把 `D:/操盘/_bt/data` 只读挂到 `/data/stocks`（股票日线 CSV）；路径不同可用环境变量 `AQS_TDX_FUTURES_DIR`、`AQS_STOCK_CSV_DIR` 覆盖。研究登记写入卷内 `/data/research.sqlite3`，报告写到 `/data/chat-research/`。若宿主目录不存在或为空，自然语言解析会明确提示未挂载/目录缺失且不创建任务。
- 数据都放在命名卷 `aqs-local-console-data` 的 `/data` 下（`research.sqlite3`、`public-chat.sqlite3`、`tasks.sqlite3`、`model-config.sqlite3`、`model-secrets/`、`chat-research/`）；根文件系统只读，容器以 UID/GID `10001` 运行，丢弃全部 capabilities，启用 `no-new-privileges`，内存 512m、CPU 1.0、PID 上限 128，日志轮转 10m × 3。
- 查看状态/日志、停止与删除容器（不删数据卷）：

  ```bash
  docker compose -p aqs-app -f infrastructure/compose.app.yaml ps
  docker compose -p aqs-app -f infrastructure/compose.app.yaml logs -f console
  docker compose -p aqs-app -f infrastructure/compose.app.yaml down
  ```

- 备份数据卷（备份包含密钥文件，按敏感数据保管）：

  ```bash
  docker run --rm -v aqs-local-console-data:/data -v "${PWD}:/backup" alpine:3.20 tar czf /backup/aqs-console-data.tar.gz -C /data .
  ```

- 在容器内跑研究 CLI（示例：假设生成，把本地行情目录只读挂载到 `/mnt/data`）：

  ```bash
  docker compose -p aqs-app -f infrastructure/compose.app.yaml run --rm \
    -v "D:/操盘/_bt/data:/mnt/data:ro" console \
    python -X utf8 scripts/run_local_hypothesis.py --engine llm \
    --csv /mnt/data/600000.csv --template momentum \
    --model-config-database /data/model-config.sqlite3 \
    --model-secrets-dir /data/model-secrets --agent-id A02
  ```

- 安全边界：控制台没有登录认证（B07 属二期），端口映射必须保持 `127.0.0.1`，不要改为 `0.0.0.0` 或对外暴露；容器内没有 Windows DPAPI，密钥存储自动回退为受限文件 `0600`（`file-permissions-0600` 标记），弱于 Windows 本机 DPAPI，不能替代正式 KMS；API 密钥只在页面录入，不写入镜像、Compose 或环境变量。

## 9. 本地验证命令

```bash
<python> -m pytest tests/unit -q --basetemp <临时目录> -p no:cacheprovider
.tools\uv\bin\uvx.exe ruff format --check scripts/run_local_runbook.py
.tools\uv\bin\uvx.exe ruff check scripts/run_local_runbook.py
.tools\openspec\node_modules\.bin\openspec.cmd validate m10-synthetic-research-evidence --strict
```

## 10. 口径说明

本手册解决的是「一个人从空目录照着命令能不能把闭环跑通」，属于一期口径 A 的收尾证据；它不宣称任何正式验收、真实数据授权、真实模型、实盘资格或企业级治理能力，这些统一留二期。
