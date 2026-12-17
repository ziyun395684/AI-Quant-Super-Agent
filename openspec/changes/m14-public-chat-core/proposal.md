## Why

CHAT-001/002/003/004/011/012 与 `docs/modules/chat.md` §11/§13/§26 要求唯一公共群聊具备持久化消息、@身份、十二类结构化卡片、对象引用、研究议题与历史检索；一期（个人使用）需要本地可运行的公共群聊核心来支撑多 Agent 交流协作。

## What Changes

- 新增 `poc/chat/public_chat.py`：单房间 `QUANT-PUBLIC`，宿主解析的 `Sender`、持久化消息（序号）、十二类结构化卡片与最小字段校验、对象引用、@指定与 @所有 提及解析、定向分发与已读状态、研究议题与计数、历史检索，以及 `chat.message.posted` Outbox 事件。
- 新增 `tests/unit/test_m14_public_chat.py`（8 项）验证机制、重启持久化与事件顺序。
- 新增 `poc/chat/public_chat_service.py` 与 `scripts/run_chat_service.py`：本地 FastAPI Chat Service 与 WS 事件网关（回环地址；服务端固定本地人类发送者；`/ws/events` 从 Outbox 增量推送），以及 `tests/unit/test_m14_public_chat_service.py`（6 项）。

## Capabilities

### New Capabilities
- `public-chat-core`: 唯一公共群聊的本地持久化核心机制。

### Modified Capabilities
- 无。

## Impact

仅本地 SQLite 机制与合成测试；不调用模型、不执行工具、不授予权限、不涉及真实身份源、真实部署或真实订单。发送者身份由宿主在受保护接口解析后以 `Sender` 传入，不信任客户端字段；认证与受保护身份属于二期。
