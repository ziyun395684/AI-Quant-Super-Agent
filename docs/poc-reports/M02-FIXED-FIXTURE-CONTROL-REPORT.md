# M02 / POC-22 固定夹具与独立控制续跑证据

日期：2026-12-12（Asia/Shanghai）。范围：仅固定合成夹具、Windows 实际文件系统及独立本地测试进程，零外部费用，无不可信执行入口。

| 场景 | 结果 | 真实观测 |
|---|---|---|
| 固定夹具只读输入 | 宿主和固定容器 PASS | 宿主清单按长度和摘要校验，篡改拒收。实际 Docker 成功读取，追加数据和创建文件均被内核报为 `Read-only file system`。 |
| 输出隔离 | 宿主和固定容器 PASS | 独立暂存、更换根拒收。实际容器预启动检查仅含本任务两个挂载，运行时写本任务输出、看不到未挂载的兄弟合成文件，宿主兄弟哨兵保持不变。 |
| 数量和大小限制 | PASS（宿主） | 实际目录多文件、缺项、单件超限、批次跨 512 KiB、普通目录、硬链接和 Windows junction 拒绝；读取前文件增长通过实际限量读发现；枚举遇到首个额外项即停。不从并发恶意树读取。 |
| 独立停机与围栏 | PASS（本地固定子进程） | 控制器与固定 worker PID 不同，worker 不配合 STOP。持久推进围栏、实际 kill/join 并检查退出后才回执；发布端不能发送 STOP。停机、旧围栏（含恢复后）、重复和非法工件均无新发布。 |
| 控制服务失联／并发 | PASS（本地 IPC/SQLite） | 强制终止专属控制进程后，SQLite 状态仍为 RUNNING，但 IPC 断连且发布表无行；权威事务锁不可用时也不发布。并发 STOP/发布以同库事务内触发器顺序核对，只有先于 STOP 的发布可提交，STOP 后再次请求不写。 |
| 运行时联验 / M02-V / V1.0 | PARTIAL / 未通过 | 同一容器的 STOP 与 SQLite 写出口联验已实机通过；受保护控制服务失联联验仍未做。B07、真实独立恢复源、盲测/密钥隔离、费用及停止后全部新增模拟订单阻断等前置仍缺。V1 仍受 M16 和其他核心验收约束。 |

## 运行证据

环境：Windows、p311 Python 3.11.17、SQLite 3.53.4、pytest 8.3.3、SQLAlchemy 2.1.9；Ruff 0.17.7、项目本地 OpenSpec 2.4.0。使用原有 p311 并未装包；没有操作现有服务、数据库或 Docker 卷。

- 初跑 `conda run --no-capture-output -n p311 python -m pytest -q tests/unit/test_sandbox_artifacts.py tests/unit/test_sandbox_fixture_staging.py --basetemp=artifacts/m02-sandbox-fixture/tmp --junitxml=artifacts/m02-sandbox-fixture/staging.xml`：34 passed，exit 0。后续新增文件增长负例。
- 首次进程测试 `conda run --no-capture-output -n p311 python -m pytest -q tests/unit/test_m02_fixture_control_process.py tests/unit/test_sandbox_fixture_staging.py --basetemp=artifacts/m02-sandbox-fixture/tmp-control --junitxml=artifacts/m02-sandbox-fixture/control.xml`：exit 1，12 passed / 4 setup errors（控制进程初始化断管）。改用默认非 autocommit 配置并显式取得 SQLite `BEGIN IMMEDIATE`，避免过早结束子进程隐藏诊断；复跑同两份测试（`-s -q`、`tmp-control-final`/`control-final.xml`）16 passed，exit 0。随后把实际宿主收集的校验字节接到发布事务、增加坏工件负例和同事务先后记录。
- 最终 `conda run --no-capture-output -n p311 python -m pytest -q tests/unit --basetemp=artifacts/m02-sandbox-fixture/tmp-integrated --junitxml=artifacts/m02-sandbox-fixture/unit-integrated.xml`：105 passed（含 12 个宿主场景、5 个跨进程测试），exit 0；stdout：`artifacts/m02-sandbox-fixture/unit-integrated.log`，版本：`versions.log`。
- 固定挂载命令 `conda run --no-capture-output -n p311 python -m scripts.m02_sandbox_fixture_probe`：两次 exit 2（可用物理内存 467,072 / 1,471,856 KiB，要求 ≥2,097,152 KiB）。证据 `artifacts/m02-sandbox-fixture/docker-preflight-{1,2}.log`。这两轮门槛判定前置，未 build、create 或 start；没有降级，已有卷保持不动。另一次只读资源观察：MySQL 47.02%，Redis 2.21%，不构成启动许可。
- 该范围不重复之前已验收的 MySQL 行锁、Docker cgroup 或 M00/M01 场景；本轮没有重新执行 MySQL 集成或完整 V1 验收。进程验收脚本使用保留在混合工作树中的 `poc/security/control.py`，不把尚未提交的现有实现误报为分支基线。

- 内存恢复后运行相同命令：Docker 29.6.2，第一次 exit 1（`local` 日志驱动 `max-file=1` 与默认压缩冲突，运行前失败，见 `docker-restored-preflight.log`）。明确 `compress=false` 并保留原始启动和诊断错误后复跑 exit 0（`docker-mount-final.log`）；两次预检空闲 2,418,904 / 2,416,752 KiB，MySQL/Redis 均小于门槛。容器 `19ff2e9f00457b6d67c21f93144fdb1f12ca0d2ccaf733276a02ae0099fa6fd0` 保留，输出摘要 `dd322e01cad2c1cb5f4e92c9b059d8052bf5a4f4d622aeeb2099ca8a0b39a9e9`。未挂载凭证/真实项目数据；未改既有卷或服务。
- 随后实现 `conda run --no-capture-output -n p311 python -m scripts.m02_sandbox_fixture_stop_probe`，仅固定 `hold` 夹具，准备核验实际容器在 STOPPING 时仍未回执、强制退出后才确认以及合法旧工件不写发布表。两次 exit 2（2,083,944 / 1,816,048 KiB），日志 `docker-stop.log`、`docker-stop-retry.log`，未启动该夹具；这一条仍 NOT_RUN，不能沿用独立进程或挂载实测判为 PASS。

## 恢复执行点

达到资源门槛后，优先运行固定 Docker STOP 探针，随后联验受保护的独立控制服务和发布端；不重复已通过的固定挂载、M00/M01 和资源探针。开发、发布门禁及 B07 不得因本地场景通过而降低。AT09、AT11、AT12 保持 PARTIAL；依赖 M02 的后续阶段不得视为已解锁。

## STOP 回执误判防护及续跑（2026-12-12）

- 探针现在要求同一完整容器 ID：发出显式 SIGKILL 前容器仍运行；`kill` 回传同一 ID、`wait` 返回 137，且 `inspect` 确认进程 PID 为 0、无 OOM、无错误、不在重启/暂停后，才收集工件及提交停机回执。增加临启动前的资源检查。此检查只在固定探针使用，不是认证的运行时回执协议。
- Python 3.11.17 / SQLite 3.53.4 / SQLAlchemy 2.1.9 / pytest 8.3.3。`& "$HOME/.conda/envs/p311/python.exe" -m pytest -q tests/unit --basetemp=artifacts/m02-sandbox-fixture/tmp-unit-stop-receipt-final --junitxml=artifacts/m02-sandbox-fixture/unit-stop-receipt-final.xml`：135 passed，exit 0；日志 `unit-stop-receipt-final.log`。新增 24 项回执字段单测与 6 项探针流程测试；流程模拟 Docker 回复但写入真实 SQLite，在 5 类失败（SIGKILL 超时、错 ID 回复、wait 退出码不符、OOM、错 ID 检查）下均保留 STOPPING/PENDING、未收集工件且发布表 0 行；正常对照确认后才收集，旧工件仍不发布。
- 初次专项 exit 1（24 passed、5 setup errors；Windows 默认 pytest 临时目录无权读取），改用项目内新 `--basetemp` 后专项 exit 0（29 passed，`stop-receipt-guard-v2.{log,xml}`），随后新增 wait 负例，以上述 135 条最终回归为准。最初 `python -m ruff` 找不到模块，改用项目 `.tools/uv/cache` 已有 Ruff 0.17.7 可执行文件；4 个改动文件 lint/format 检查整理后通过；未安装或修改 p311。`python scripts/validate_skills.py`：12/12，exit 0。
- 只读实机交叉验证：从项目根将 `PYTHONPATH` 设为项目根后，以 p311 `python artifacts/m02-sandbox-fixture/inspect-retained-stop-evidence.py` 读取两只既有 SEC-07/09 项目容器的 ID 和 State，exit 0。两只 Docker 29.6.2 容器都实际报告 exit 137/PID 0；回执谓词只接受已记录的宿主 SIGKILL 对照，拒绝 OOM 对照（`inspect-retained-stop-evidence.log`）。这里只读取既有状态，不重复运行资源测试，不等同同一工件容器的 STOP 联验。
- 同一夹具联验：p311 `python -m scripts.m02_sandbox_fixture_stop_probe`，exit 2，日志 `docker-stop-verified-receipt.log`。通过 build/create 前的门槛（2,233,120 / 2,212,540 / 2,120,816 KiB；项目容器内存低于 75%），创建 `c2640b4065b90bbd9b186b79eda7299200a723fd46f53fbef8ac1c0f03b2fa7b` 并核对精确挂载配置；临启动复查已跌至 2,014,156 KiB，低于 2 GiB，**未调用 start**。保留 Created 容器；没有停止现有服务、清理数据库、删除卷。随后只读观察 1,935,024 KiB，不循环启动。2.2b 实际终止与发布仍 NOT_RUN，B07/AT09/11/12 未关闭。

## 同一容器 STOP / 写出口实机通过（2026-12-12）

- 实际命令：`& "$HOME/.conda/envs/p311/python.exe" -m scripts.m02_sandbox_fixture_stop_probe`；exit 0，`artifacts/m02-sandbox-fixture/docker-stop-resume-20261212-183556.log`。Docker client/server 29.6.2；四次预检均高于 2,097,152 KiB（最末 2,735,972 KiB），MySQL 47.01–47.06%、Redis 2.06–2.29%。未放宽门槛。
- 固定合成容器 `aqs-poc-artifact-fixture-983d5cf37f06`、完整 ID `fc108dbe0fdff69399492568ceec9cc8ce907145a7eb289078a818bc59d1565e`，固定本地镜像 `sha256:8f5c3766a2dfb702b3ab1f83afedac182956e73b0499b45d7f363e006238f108`。实际读取授权输入，改写和新建均由内核拒绝；实际输出可通过字节校验，未挂载的兄弟哨兵未改变。
- SQLite 权威进入 STOPPING（围栏 2）时该容器仍运行且待确认。宿主明确发出 SIGKILL；`wait` 与完整 ID inspect 一致，578 ms 后确认不运行、退出 137、`OOMKilled=false`。随后才登记 STOPPED，审计链验证通过。有效工件在 STOPPING、STOPPED 和恢复后的旧围栏下均被拒绝，各阶段实际查询发布表均为零行。
- 这次通过 `m02-sandbox-artifact-boundary` 2.2b。控制进程断连默认拒绝已在前述本地 IPC 独立验证，**受保护部署**失联及并发事务复验（2.2c）仍未做。仅用隔离合成 SQLite，容器保留；现有数据库、本地容器和卷未清理，无不可信执行入口。历史门禁失败保留为历史证据，不覆盖成通过。
