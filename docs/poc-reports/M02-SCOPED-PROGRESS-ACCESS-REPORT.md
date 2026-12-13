# M02 精确资源授权 — 限定实测（2026-12-12）

M02-01 / safety §9.1。只读合成项目进度：已角色门控的身份仍需命中主体、凭证引用、项目的有效授权。查询与授权同一条 SQLite SELECT。仅读取两个普通进度计数字段，无 HTTP 接口、无真实项目或盲测数据。

- 正例：实际 SQLite 读回两个计数；含空格及 `#` 的专用库路径仍可只读打开。
- 负例：不存在、跨项目、其他主体、旧/新凭证引用不匹配、没有资源授权的管理员、未知/空凭证及非合成键均不返回数据；无授权项目与不存在采用同一个错误。
- 时序：有效读取后同一个 reader 立即观察到过期；并发测试把角色解析阻塞在资源读取前，此时提交撤销，随后读请求拒绝。没有宣称撤销能追回已读快照，也未复验跨服务主体变更的原子性。
- 失效：SQLite 独占锁、缺失文件或授权表，以及合成身份源故障均默认拒绝，无缓存；缺失 DB 未被创建。

Windows；Python 3.11.17、SQLite 3.53.4、pytest 8.3.3；未安装新依赖或启停容器。在根目录执行：

```powershell
$ev = 'artifacts/m02-scoped-progress-access'
& "$HOME/.conda/envs/p311/python.exe" -m pytest -q tests/unit/test_synthetic_progress.py tests/unit/test_m02_progress_role_integration.py --basetemp="$ev/tmp-targeted" --junitxml="$ev/targeted.xml"
& "$HOME/.conda/envs/p311/python.exe" -m pytest -q tests/unit --basetemp="$ev/tmp-full" --junitxml="$ev/unit-full.xml"
```

专项 17 passed（1.34 秒）、全单元 166 passed（16.60 秒），exit 0；相应日志 `targeted.log`、`unit-full.log` 和 XML 在上述目录。角色联测复用混合工作树现有未跟踪 `authz.py`，其测试不并入本地独立提交。Ruff 0.17.7 初查 BLE001：仅在注入的身份解析器边界有意捕获异常并脱敏拒绝，用限定注释注明后 check/format 均 exit 0；OpenSpec 2.4.0 strict 验证 exit 0。

B07 仍 OPEN：受保护身份源、签发/撤销/轮换与强认证、资源授权审计、真实业务读模型与部署联验未完成。没有连接现有数据库，也未开放不可信执行入口；不改变 AT11/12 或 M02-V/V1.0 状态。
