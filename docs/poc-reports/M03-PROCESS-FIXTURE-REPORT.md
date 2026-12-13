# M03 固定子进程 Mock 证据

2026-12-12（Asia/Shanghai），POC-09 第一阶段及 M03-02 的自建适配器子项 PASS。固定 `respond` 验证结构化输出和合成用量结算，`hold` 用于实测截止与取消。启动前取消验证零次进程创建和零合成费用，启动后取消及超时均观察到非零退出和子进程回收，仅有第一候选的认领，无结算及备用调用。选择标准输出作为本地进程边界，命令参数只含固定用例，不提供端口、URL、提示词、供应商凭证或真实费用入口。所用预算是测试替身，正式四级账本与真实调用另验。

Windows p311 Python 3.11.17、pytest 8.3.3。`python -m pytest -q tests/unit/test_m03_process_fixture.py tests/unit/test_m03_offline_gateway.py --junitxml=artifacts/m03-process-fixture/affected.xml` 退出 0，24 passed。Ruff 0.17.7 对 `poc/model_gateway` 及 `tests/unit/test_m03_process_fixture.py` 执行 `check` 和 `format --check`，均退出 0。

自建进程夹具仅用标准库。LiteLLM 1.113.3 的 PyPI 元数据标注 MIT、Python `>=3.10,<3.16`，发布了 Windows x64 wheel。其上游 SDK 依赖包括 HTTP 客户端及供应商 SDK。公开 Router 文档支持重试及跨部署回退，候选运行对照须验证这些机制服从 AQS 逐次认领及超时禁止回退合同。截至 2026-12-12，候选运行对照 NOT_RUN；后续补验见本报告 2026-12-13 小节。 [PyPI 发布](https://pypi.org/project/litellm/1.113.3/) · [上游项目依赖](https://github.com/BerriAI/litellm/blob/main/pyproject.toml) · [Router 重试与回退](https://docs.litellm.ai/docs/router/learn/reliability)


## 2026-12-13 LiteLLM 固定候选隔离对照（M03-02 / POC-09 阶段一）

- **范围与状态：PASS（仅候选适配能力机制）**。固定 LiteLLM 1.113.3，与自建 `ProcessFixture` 的 `respond` 语义对照：结构化结果 `label=review`、`summary=Fixed Mock output` 与合成用量 input=2/output=1 一致。OpenAI-compatible 固定 loopback Mock 成功请求 1 次；再以固定 HTTP 500 验证 SDK 抛出 `InternalServerError` 且只发起 1 次请求（`num_retries=0`），未配置 Router 或 fallback。无真实 provider/API、真实凭证、数据或费用。
- **隔离限制**：临时 Python 3.12 venv，工作目录为 `%TEMP%`，子进程只继承显式白名单环境；`LITELLM_MODE=PRODUCTION`，不读取 DEV 模式 `.env`；HTTP 代理环境未继承。测试进程 monkeypatch socket `connect/connect_ex`，拒绝非 loopback 并记录尝试，观察到 0 次。该进程级防护不是 OS 安全沙箱，不能替代部署出站策略。
- **来源与依赖**：PyPI Windows wheel `litellm-1.113.3-cp310-abi3-win_amd64.whl` SHA-256=`8b979c682d0c37c182319098cb56d1107061b05d87ab877be74d225dbc92975f`，与下载元数据摘要一致。Wheel 有 4,664 项、一个 Rust `.pyd`、无 `.pth` 文件；源码 `_process_defaults.py` 在 DEV 模式读取 dotenv，故探针显式设置 PRODUCTION。Wheel 自带 LICENSE 声明 MIT 核心许可但对 enterprise 目录另行 carve-out；**本次不作完整法律许可判定，也不选择其作为生产依赖**。
- **依赖锁**：`uv pip compile` 为 Windows / Python 3.12 解析 61 个精确版本，生成 SHA-256 哈希锁 `poc/model_gateway/candidate/litellm-requirements.lock`（锁文件 SHA-256 `77a33df9b521b250138f58120d4e41d9e567029af3533e6c8f3969ece03d458f`）。在临时 venv 使用 `pip install --require-hashes --only-binary=:all:` 成功；不安装到项目或共享 Python。对 61 个锁定分发包执行 OSV querybatch，0 个匹配（2026-12-13 快照，非未来保证）。执行前静态确认 site-packages 无 `.pth` 或 `sitecustomize.py` / `usercustomize.py` 启动钩子。
- **复现命令与结果**：`uv pip compile %TEMP%/aqs-m03-litellm-review/requirements.in --python 3.12 --generate-hashes --output-file %TEMP%/aqs-m03-litellm-review/requirements.lock` exit 0；临时 venv 哈希校验安装 exit 0；`scripts/m03_litellm_candidate_probe.py`（通过白名单环境启动）exit 0，JSON 结果见 `artifacts/m03-litellm-candidate/stdout.json`，stderr 与退出码同目录。Ruff 0.17.7 `check` 和 `format --check`、`python -m py_compile` 均 exit 0。探针首轮有一个仅测试代码的异常类型断言错误，改为捕获 OpenAI `APIStatusError` 后通过；初始诊断保留于忽略目录 `artifacts/m03-litellm-candidate/initial-harness-error.log`。
- **结论**：LiteLLM 可在明确禁重试、无 Router/fallback 的本地适配器调用中提供兼容协议及用量字段，但这不证明每次调用均被 M02 持久预算原子认领。真实权限、预算、撤销、审计、账单、熔断、崩溃恢复与数据外发均继续由本 OpenSpec 2.2–2.3 延后到相应能力 ready 后补验；真实费用保持 0。
