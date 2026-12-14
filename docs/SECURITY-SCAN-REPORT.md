# 凭证/全历史、配置与供应链安全扫描报告（MASTER_TODO 行20）

- 日期：2026-12-14（Asia/Shanghai）
- 范围：本地 `develop`（提交前 HEAD `4b1bb61`）及全部分支历史（`git rev-list --all --count` = 234 个提交，含 `archive/github-main`、`archive/local-master`、`archive/source-import`）；仓库配置、容器镜像固定方式、CI 工作流、依赖锁定与本地审计工具链。
- 性质：本地开发/工具链范围的静态扫描与配置核查；**不**替代 B02 的正式 SBOM/CVE/许可证审查与 M16 正式发布物验收（`m16-supply-chain-evidence` 1.3e、2.1 仍开放，B02 保持 OPEN）。

## 1. 凭证与全历史扫描

- 工具：`scripts/validate_security_scan.py`（离线、不打印命中值）。扫描 544 个跟踪文件及 234 个提交全部新增行，覆盖 11 类模式（私钥块、AWS/GitHub/OpenAI/Slack/Google 令牌、带凭证 URL、赋值型密码/密钥、Bearer 字面量、高熵密码赋值）。
- 命令与结果：`python -X utf8 scripts/validate_security_scan.py` → 退出 0：
  `PASS tracked=544 history_commits=234 patterns=11 placeholder_allow=3 rotated_history_allow=1 warnings=7`。
- 唯一非占位命中（历史，已处置）：`docs/poc-reports/S1-01-evidence/mysql-connectivity-check.py` 在 `archive/local-master` 基线提交 `d775b34` 中含硬编码测试库密码字面量（`assigned_password`）。该文件不在当前 `develop` HEAD，也不再被当前分支引用；按 M00/B03 记录，本项目 MySQL root/应用/受限测试凭证已于 2026-12-12 原子轮换并验证。处置：保留历史不改写（远端仓库已删除、本地归档分支保留审计轨迹），确认该字面量不进入当前工作树；后续如启用远端或扩大归档访问，继续将旧值视为失效凭证。
- 明确的占位/夹具允许项（3 处，不视为泄漏）：`.env.example`（`change-me-local-only`）、`infrastructure/compose.poc.yaml`（文件级 secrets 引用）、`infrastructure/release-candidates/mysql-without-shell/smoke.sh`（合成夹具）。
- 敏感文件边界：`.secrets/`（4 个文件，仅列名不读值）在 `.gitignore:51` 被忽略，`.env` 在 `.gitignore:48` 被忽略且本地不存在；`.tools/openspec/node_modules/`、`.tools/uv/`、`.venv/`、`artifacts/` 均被忽略。历史对象路径检查未发现任何 `.secrets/`、`.env`、`*.pem`、`*.p12`、`*.pfx`、`credentials.json` 曾进入 Git。

## 2. 配置扫描

- `infrastructure/compose.poc.yaml`：
  - MySQL/Redis 镜像均以 `@sha256:` 摘要固定；MySQL 端口 `127.0.0.1:13306`、Redis `127.0.0.1:16379` 仅绑定回环。
  - 凭证通过 `MYSQL_ROOT_PASSWORD_FILE` / `MYSQL_PASSWORD_FILE` 与 compose `secrets` 文件（`../.secrets/*`）注入，无明文密码环境变量；Redis 启动时从 secrets 文件生成临时 `requirepass` 配置于 `tmpfs`（`noexec,nosuid`）。
  - 已设 `mem_limit`、`cpus`、`pids_limit`、日志轮转（10m×3 / 5m×3）；命名卷保留。
- 镜像构建文件（`infrastructure/release-candidates/**`、`infrastructure/sandbox-probe/**`）：
  - 所有 `FROM` 基础镜像均以 `@sha256:` 固定（或 `FROM scratch`）；MySQL 候选镜像的 Oracle RPM 下载使用 `ADD --checksum=sha256:...` 固定校验和；`sandbox-probe` 最终阶段为 `FROM scratch` 并以 `USER 10001:10001` 运行。
- CI 工作流（`.github/workflows/ci.yml`、`dev-controller.yml`）：
  - 均声明 `permissions: contents: read`；未发现 `pull_request_target`、`secrets.*` 引用或事件字段直接插值到 shell 的写法。
  - 残余警告（7 处）：GitHub Actions 以 tag 固定而非 40 位 commit SHA（`actions/checkout@v4`、`setup-python@v5`、`setup-node@v4`、`upload-artifact@v4`）。当前为纯本地开发、不以远端 CI 作为验收信号；如启用远端 CI，执行器动作应改为 SHA 固定并复核。另 `ci.yml` 的 `pytest` 未钉版本，且其安装 `PyMySQL==1.2.4` 与 M00 记录的本地 p311 实际版本 2.2.8 存在环境版本差异，启用远端 CI 前应统一。
  - `dev-controller.yml` 定时运行规划器并上传 `.github/aqs-checkpoint.json` 工件（非凭证文件）；`.github/aqs-queue.json` 标注为 2026-12-13 历史计划、非当前验收。

## 3. 供应链扫描

- OpenSpec 本地工具链（B09 处置复核）：
  - `.tools/openspec/package.json` 固定 `@fission-ai/openspec@2.4.0`，`overrides.tar=8.1.8`；`package-lock.json` 的 `node_modules/tar` 版本为 `8.1.8`。
  - `npm ls --all --prefix .tools\openspec` 显示依赖树解析到 `@fission-ai/openspec@2.4.0`（含 tar override 生效）；`npm audit --json --prefix .tools\openspec` → `vulnerabilities: {}`，high 0 / total 0（prod 62、total 61 依赖）。
  - 结论：此前 3 项 high 告警在本项目本地工具依赖树范围已由 tar override 缓解，B09 维持 RESOLVED（项目本地工具范围）；不等于上游 CLI 声明修复，升级 CLI 时须重审 override 与兼容性。
- 前端依赖：`frontend/package.json` 直接依赖均为精确版本；`npm audit --json --prefix frontend` → `vulnerabilities: {}`，high 0 / total 0（total 53，prod 4、dev 50）。
- Python 依赖：`pyproject.toml` 固定 `PyMySQL==1.2.4`、`redis==6.4.0`、`SQLAlchemy==2.1.9`；`uv lock --check` → 退出 0（`Resolved 6 packages`），`uv.lock` 锁定 6 个包（含 `pymysql`、`redis`、`sqlalchemy`、`typing-extensions`、`async-timeout`）。
- 说明：`npm audit` 为联网查询（2026-12-14 执行时 registry 可用）；离线回归由 `scripts/validate_security_scan.py` 覆盖锁定版本与配置断言。

## 4. 残余风险与边界

1. GitHub Actions tag 固定（7 处）与 `ci.yml` 的 `pytest` 未钉版本：仅影响未来远端 CI，不阻断当前本地开发；启用远端 CI 前修正。
2. B02 完整 SBOM/CVE/许可证审查与正式发布物仍 OPEN；`m16-supply-chain-evidence` 1.3e（候选镜像生产适用性、剩余 5 High、许可证）与 2.1（正式复验）未完成，截止 M17-V。
3. 已轮换的历史测试凭证字面量仍保留在本地归档分支 `archive/local-master` 的 `d775b34`；当前工作树无命中，未改写历史。
4. 扫描只覆盖本地仓库跟踪内容与历史；不审计宿主环境、Docker daemon、本地未跟踪目录（如 `.secrets/` 内容）

## 5. 证据与复验

- 离线复验：`python -X utf8 scripts/validate_security_scan.py` → 退出 0, `PASS tracked=544 history_commits=234 ...`。
- 配置/规则测试：`pytest tests/unit/test_security_scan_rules.py -q --basetemp %TEMP%\aqs-pytest-secscan -p no:cacheprovider` → 3 passed / 10.54s。
- 全量回归：`pytest tests/unit -q --basetemp %TEMP%\aqs-pytest-full33 -p no:cacheprovider` → 654 passed / 66.93s（p311，提交前执行）。
- 记录：`MASTER_TODO.md` 行20 已勾选；`BLOCKERS.md` B03 补充历史字面量说明，B09 补充 2026-12-14 复核结果。
