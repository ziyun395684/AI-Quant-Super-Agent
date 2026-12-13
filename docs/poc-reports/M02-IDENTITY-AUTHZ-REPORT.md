# M02 服务端身份授权切片报告

日期：2026-12-12（Asia/Shanghai）

## 结论

本轮追加交付了`SafetyControlApplication`应用服务边界：STOP与恢复先经过可信认证器及角色授权，持久审计actor由服务端Principal派生，避免调用端自报actor/role。它不是HTTP服务器，也不实现凭证数据库/签发、真实身份源、MFA、资源级授权或部署层禁止直连低层mutator；故还不能宣称生产/HTTP调用已认证或M02/V1验收通过。

权威矩阵来源为父目录`docs/modules/safety.md`第9节：人工最高管理者、Super Agent总指挥、专业Agent；独立安全约束横向生效。全局预算提高、模式更改、授权审批和恢复仅人工允许；总指挥可触发保护性紧停但不可恢复；专业Agent仅获得申请类权限，未实现资源授权的任务暂停不授予。真实订单、盲测原始数据读取、删除原始审计证据和解除审计否决对所有主体无条件拒绝。

## 实现及测试

- 实现：`poc/security/authz.py`、`poc/security/application.py`；测试：`tests/unit/test_authz.py`、`tests/unit/test_safety_control_authz.py`。
- 测试环境：项目既有`p311`，Python 3.11.17、pytest 8.3.3；无新增依赖。
- 命令：最终全单元回归：`conda run --no-capture-output -n p311 python -m pytest tests/unit -q` → exit 0，27 passed。新增应用层负测验证总指挥STOP可行、总指挥恢复拒绝、无效凭证无状态副作用、恢复需显式确认、actor取自认证Principal。

- Ruff：0.17.7；`uv.exe tool run --from ruff==0.17.7 ruff check poc/security/authz.py poc/security/application.py tests/unit/test_authz.py tests/unit/test_safety_control_authz.py` → exit 0；`uv.exe tool run --from ruff==0.17.7 ruff format --check poc/security/authz.py poc/security/application.py tests/unit/test_authz.py tests/unit/test_safety_control_authz.py` → exit 0。
- OpenSpec：`npx --yes --package @fission-ai/openspec@2.4.0 openspec --version` → 2.4.0；`npx --yes --package @fission-ai/openspec@2.4.0 openspec validate m02-control-plane-identity --strict --no-interactive` → exit 0。change计划工件齐全，应用服务范围内任务1.1–1.4已验证；产品级身份源/HTTP部署接入不包含在本切片验收中，本报告不代表M02-V。

## 限制与风险

- 当前认证器只是可信宿主扩展点。真实HTTP/API接线前必须由受保护身份源实现凭证验证/撤销，且禁止从请求payload构造Principal；未提供抗重放、凭证轮换、MFA、速率限制、会话生命周期保障。
- 角色矩阵的任务资源范围尚未落地；本模块未赋予专业Agent全局紧停或任务暂停权。角色判断不能替代项目/任务级资源授权。
- `SafetyControlApplication`接入了控制核心，但部署必须只向调用端暴露该应用服务并禁止直连底层actor字符串mutator；此部署约束和HTTP入口尚未实现。现阶段不得将低层actor字段视为可信身份。
- 主机初始可用内存约1.34GiB，低于AGENTS重型任务2GiB门槛；未运行新的MySQL集成、未触碰容器/数据库/数据卷。审计链MySQL验证仍NOT_RUN。
- 工作树保留所有既有及本轮未提交文件；未reset/clean/提交/推送。

## 下一步

1. 按依赖完善M02控制服务/API身份接线及资源级策略；待主机可用内存≥2GiB再重跑MySQL审计链集成。
2. 由产品/安全决策确认人类强认证、身份生命周期/撤销、受保护身份源和本地接管模型。
3. 完成审批证据绑定、紧停/恢复端到端、独立安全服务、盲测/沙箱隔离后，执行AT09/11/12系统级验收；之前M02-V及V1.0均保持未通过。



