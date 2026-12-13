# M06 本地合成预注册及实验台账（2026-12-12，Asia/Shanghai）

G-A 局部通过，AT02/M06-V 未关闭。专项接入实际 M05 合成快照库：内容 ID 校验、缺失及晚于预注册时点均拒绝。预注册、尝试及终态同 ID 仅允许等载荷重投。两连接同时冲突提交终态，一胜一拒绝；两份快照输入及失败、取消、未完成和合成完成记录均可重开追溯。

p311 Python 3.11.17、pytest 8.3.3、SQLite 3.53.4：`python -m pytest -q --tb=short tests/unit/test_m06_synthetic_experiment_register.py --basetemp=artifacts/m06-synthetic-experiment-register/pytest-b295b601-03cf-407b-b3b1-a1448afa42bf --junitxml=artifacts/m06-synthetic-experiment-register/verified.xml`，exit 0，6 passed。Ruff 0.17.7 `ruff check poc/research/synthetic_experiment_register.py tests/unit/test_m06_synthetic_experiment_register.py` 及 `ruff format --check` 同范围 exit 0。OpenSpec 2.4.0 `validate m06-synthetic-experiment-register --strict` exit 0。

不执行策略，不核实非数据工件，也不保证所有真实执行入口都必须登记。固定合成的完成终态不是有效业绩、外部工件真伪或研究资格。补验跟踪 `openspec/changes/m06-synthetic-experiment-register/tasks.md`。
