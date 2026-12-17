## Context

一期要求系统支持多 Agent 交流协作（M04/M14）。`docs/modules/chat.md` §11 定义十二类结构化消息，§13 定义历史检索条件与研究议题，§26 定义核心消息数据模型，§27 定义接口。受保护身份/强认证留二期，因此宿主在本机解析凭据后构造 `Sender` 传入；客户端不能自行声明发送者。

## Goals / Non-Goals

- 目标：持久化、可重启、可检索的公共群聊核心；服务端验证发送者；@提及解析与定向分发；结构化卡片最小字段校验；对象引用；研究议题；已读状态；与 Outbox 事件一致。
- 非目标：模型调用、自然语言到类型化指令（M14-01 其余部分）、审批与执行回执（M14 任务 2.1）、WebSocket 推送、前端窗口、权限体系（二期）。

## Decisions

- 单房间 `QUANT-PUBLIC`；消息序号在事务内取当前最大序号加一；本地 SQLite 单写者（ponytail: 并发扩展时改用数据库序列或行锁）。
- 十二类消息类型按 §11 命名（`text`、`opportunity_card`…`control_card`），非 `text` 必须带卡片并满足各类最小字段；`text` 不得携带卡片。
- 提及由正文正则（`@A01`、`@all`、`@所有`）与显式列表合并，`ALL` 展开为十名 Agent；未知目标拒绝；发送者自身不产生分发。
- 研究议题为公共消息的关联/过滤机制（`TOPIC-NNN`），不建立私人群聊；议题带消息计数与状态。
- 历史检索支持关键词（正文子串，大小写不敏感）、发送者、被提及 Agent、项目、策略版本、实验引用、消息类型、议题、执行状态、重要程度、时间窗口与分页；引用与关键词过滤在 Python 层完成（ponytail: 规模增大后改 FTS/索引）。
- 写消息与提及/引用/卡片/分发/Outbox 事件在同一事务；`chat.message.posted` 的聚合为 `chat-room:QUANT-PUBLIC`，版本单调递增。
- 已读状态记录每成员已读序号；定向分发记录被提及成员的待确认状态。
- 本地网关 `poc/chat/public_chat_service.py`：FastAPI 同步路由包装 `PublicChat`；HTTP 发送固定使用宿主加入的本地人类成员 `HUMAN-LOCAL`（`create_app` 可配置），请求模型 `extra="forbid"` 拒绝自报发送者；`/ws/events` 按 `aggregate_version` 增量读取 `aqs_outbox_events` 并推送，连接建立只发当前游标（ponytail: 轮询本地 outbox，跨进程可用；多客户端高频场景改为数据库通知）；历史消息由 HTTP 分页读取。

## Risks / Trade-offs

- 关键词与引用检索在本地规模下可接受；数十万消息量级需要专用检索索引（模块 chat §13 的 ChatSearchIndex）。
- 本地 SQLite 不提供多进程并发写保证；正式部署时迁移到 MySQL 并加并发控制。
