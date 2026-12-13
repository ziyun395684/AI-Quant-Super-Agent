# M02 / POC-22 任务工件边界（2026-12-12，Asia/Shanghai）

**可信宿主的合成字节契约 PASS；任务级宿主挂载及停机后的发布封锁 NOT_RUN。** 本机制源于 POC-22 §17.1 与 safety §17，无启动容器、文件读写、公开接口或导出副作用。

- `poc/security/sandbox_artifacts.py` 按可信清单校验任务、单次执行 ID 与围栏；输入要求精确的逻辑槽、长度和 SHA-256，输出要求精确的槽集合、单槽、单工件和整批上限。成功返回确定排序的不可变字节与摘要，不返回部分结果，也不回显负路径工件内容。限制为合成机制常量，不是生产候选阈值。
- 正向校验检查快照与调用方字典解耦；反向覆盖跨任务／执行／围栏、路径形状、输入篡改、缺少或多出槽位、重复声明、无效和可变数据、单槽和整批超限。
- `conda run --no-capture-output -n p311 python -m pytest tests/unit/test_sandbox_artifacts.py -q` → exit 0，23 passed。`conda run --no-capture-output -n p311 python -m pytest tests/unit -q --junitxml=artifacts/m02-sandbox-artifact-boundary/unit.xml` → exit 0，88 passed。Python 3.11.17、pytest 8.3.3；证据 `artifacts/m02-sandbox-artifact-boundary/unit.log` 和 `unit.xml`。
- 项目局部 Ruff 0.17.7 对 `poc/security/sandbox_artifacts.py`、`tests/unit/test_sandbox_artifacts.py` 执行 `check`、`format --check` → exit 0。OpenSpec 2.4.0 `openspec validate m02-sandbox-artifact-boundary --strict` → exit 0，不归档。

## 尚未覆盖

调用者传入的围栏匹配不代表当前允许执行；本模块不签发权限、不验证受保护身份、不绕开独立服务，也不发布工件。下一步只用受信固定夹具，验证真实只读输入、独立输出、拒绝链接与限量读；随后验证独立 STOP／失联与发布竞争，实际停止且写出口被封锁后才发回执。尚未运行不可信代码或接入订单／市场数据。M02-01、AT12 继续 PARTIAL；M02-V 和 V1.0 未通过。
