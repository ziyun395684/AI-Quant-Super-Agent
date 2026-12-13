# POC S0 实际执行日志

日期：2026-12-12（Asia/Shanghai）。退出码以各命令实测为准；`NOT_RUN` 表示未执行，不用计划值冒充结果。

| # | 实际命令/检查 | 退出码 | 证据/结果 |
|---:|---|---:|---|
| 1 | `Get-Content` 读取 AGENTS、README、DECISIONS、PRD、SAD、POC_PLAN、DEVELOPMENT_PLAN、ACCEPTANCE | 0 | 完成；未读取 archive 作为开发输入 |
| 2 | `git status --short --branch`（父目录） | 128 | `fatal: not a git repository`；父工作区不是 Git 仓库 |
| 3 | `Test-Path aqs-poc` 及目录清单 | 0 | 目标不存在；未见既有工程；确认后才创建 |
| 4 | Windows `docker version` | 0 | Client/Engine 29.6.2，Docker Desktop 4.85.0 |
| 5 | `docker compose version` | 0 | v5.3.1 |
| 6 | `docker context show` | 0 | `desktop-linux` |
| 7 | `docker info --format ...` | 0 | CPU=12, MemoryBytes=7990956032 |
| 8 | `docker ps -a` / `docker images` / `docker volume ls` / `docker system df` | 0 | 16容器、47镜像、26卷；未变更资源 |
| 9 | `wsl --status`; `wsl --list --verbose` | 0 | Ubuntu 26.04.1、WSL2；docker-desktop发行版存在 |
| 10 | WSL `uname -a; free -h; df -h; nproc; python3 --version; git --version` | 0 | 内核6.18.58.1；12 CPU；Python3.14.4；Git2.53.0；内存/磁盘见报告 |
| 11 | Windows `python --version`, `git --version`, `node --version`, `npm --version`, `uv --version` | uv检查非0（未找到）；其他均0 | Python3.12.6、Git2.55.0、Node22.23.1、npm10.9.8 |
| 12 | Windows `py -0p` / `where.exe uv` | 1/1 | 未发现 Windows Python launcher 管理的解释器及 Windows uv |
| 13 | WSL `~/.local/bin/uv --version`; `uv python list --only-installed` | 0 | uv0.13.12；uv管理的Python3.11.18已在本机，不需要下载 |
| 14 | WSL 临时文件读写检查：D: 项目 README 读、工程内临时探针写读删、`/tmp` 写读删 | 0 | 全部 PASS；精确探针已删除 |
| 15 | WSL `docker version` | 1 | Docker 命令提示该 WSL 发行版未启用 Docker Desktop 集成；未更改配置 |
| 16 | `git init`（新工程子目录） | 0 | 新建独立仓库 |
| 17 | WSL `uv lock --offline` | 0 | 生成锁文件；当前第三方依赖为零 |
| 18 | WSL `uv sync --locked --offline --python 3.11` | 0 | `.venv` 创建/锁定同步成功，无包下载 |
| 19 | WSL `uv python pin 3.11` | 0 | `.python-version` 固定为3.11 |
| 20 | 首次 Windows `python -m unittest discover -s tests -v` | 1 | 环境测试根路径索引错误；已修正，首次失败如实记录 |
| 21 | 修正后 Windows `python -m unittest discover -s tests -v` | 0 | 3 tests PASS，Python3.12.6 |
| 22 | WSL `.venv/bin/python -m unittest discover -s tests -v` | 0 | 3 tests PASS，Python3.11.18 |
| 23 | `uv lock --check --offline` | 0 | 锁文件一致 |
| 24 | `docker compose -p aqs-poc -f infrastructure/compose.poc.yaml config --quiet`（临时非秘密环境占位值） | 0 | 仅静态配置校验；没有 `up` |
| 25 | `netstat -ano -p tcp` | 0 | 输出无监听行；但 Docker 容器端口表确认3306冲突。其余端口全量可用性 NOT_RUN |

## 明确未执行（NOT_RUN）

- Docker Compose `up`、数据库连接、数据库/事件总线验证及所有 S1–S6 PoC。
- 第三方依赖安装、安全扫描、许可证核验、依赖在线解析。
- 模型/数据源网络与授权核验；付费调用、市场数据下载。
- 全部宿主机端口的可靠监听/占用矩阵；非 3306 端口须部署前重查。
- Windows CIM CPU型号/物理内存核查（环境 API 未返回有效值）。
- 真实密钥、真实交易、订单接口及旧项目数据库/卷访问。

完成以上S0工作后停止，等待人工及架构评审。

## 最终复核补记

| 检查 | 命令 | 退出码 | 结果 |
|---|---|---:|---|
| Windows复跑 | `python -m unittest discover -s tests -v`（Python3.12.6） | 0 | 3 tests PASS |
| Windows Compose再校验 | `docker compose -p aqs-poc -f infrastructure/compose.poc.yaml config --quiet` | 0 | 仅配置解析 |
| WSL复跑 | `.venv/bin/python -m unittest discover -s tests -v`（Python3.11.18） | 0 | 3 tests PASS |
| WSL锁一致性复核 | `~/.local/bin/uv lock --check --offline` | 0 | PASS |

一次受限沙箱内的最终 WSL 调用在 WSL 客户端访问前被拒绝（包装退出码 -1）；随后按授权以非沙箱只读方式重跑，以上报告的是实际命令退出码。

## 用户指定 Conda 环境复核

| 检查 | 命令 | 退出码 | 结果 |
|---|---|---:|---|
| Conda环境列表 | `conda env list` | 0 | 发现 base、p311（`C:\Users\hbq\.conda\envs\p311`）、p312 |
| P311版本 | `conda run --no-capture-output -n p311 python --version` | 0 | Python 3.11.17 |
| 项目测试 | `conda run --no-capture-output -n p311 python -m unittest discover -s tests -v` | 0 | 3 tests PASS |

P311 符合项目 `requires-python >=3.11,<3.13`，可直接运行当前 S0 scaffold。已将 README 的 Windows 运行方式明确为 Conda p311。没有安装/变更 Conda 包；原 WSL `.venv` 保留，仅供 WSL 使用，不应在 Windows 中使用。
