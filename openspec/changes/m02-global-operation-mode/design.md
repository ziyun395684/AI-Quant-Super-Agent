# 设计：全局运行模式权威

## 约束与信任边界

模式记录与审计链在权威 SQL 数据库中事务化持久化。模式切换的调用方身份来自服务端凭据映射（`ServerAuthorizer`），请求自带的角色/模式声明一律不采信。本设计不构成受保护身份源或 HTTP 边界，部署方必须注入可信认证并只暴露应用服务层。

## 数据模型

- 新增 `safety_operation_mode` 单行表：`singleton_id`、`mode`（AUTONOMOUS/GUIDED/APPROVAL）、`scope`（生效范围，1–128 字符）、`revision`（每次真实变更 +1）、`updated_at`。
- 初始化保证默认行存在（AUTONOMOUS/global/revision 0），已存在的行绝不覆盖。
- 模式与停止/恢复状态共用同一 fencing token 参与审计，但模式变更不推进 token。

## 审计与尾部校验

- `set_operation_mode` 在同一事务内锁状态行、比较当前模式；模式与范围相同则幂等返回，不写审计。
- 真实变更追加 `MODE_CHANGE` 审计记录，原因格式为 `<MODE> scope=<scope>: <reason>`，与结束时间戳一起进入哈希链。
- `_chain_valid` 的尾部期望值跳过 `MODE_CHANGE` 记录，使停止/恢复轮次语义保持不变；哈希链本身仍逐条校验，篡改 `MODE_CHANGE` 行会破坏链并使初始化 fail-closed。

## 权限

- 应用层 `switch_global_mode` 要求 `Action.CHANGE_GLOBAL_MODE`（仅人工管理员）且 `confirmed is True`；总指挥/专业 Agent 得到 `AuthorizationDenied`。
- 存储层再次要求 `human_confirmed is True`，防止绕过应用层直接调用。

## 未覆盖

效果级拦截（哪些副作用在人工指导/人工审批模式下需要额外审批）、运行中任务在线程安全检查点迁移，交由拥有相应副作用的模块与 M04 任务 9.2 在受保护身份就绪后实现。
