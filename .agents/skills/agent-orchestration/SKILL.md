---
name: agent-orchestration
description: 当实现或修改A00-A09 Agent角色、任务状态机、事件唤醒、群聊协作、工具调用、暂停恢复或多Agent权限时使用。
---

# Multi-agent orchestration workflow

## Principles
Agents are bounded workers with explicit identity, capabilities, budgets, and state. A00 coordination does not grant access to independent audit secrets or deterministic safety controls.

## Steps
1. Read Agent role definitions, task state machine, event contracts, priority policy, and permission matrix.
2. Define each task's owner, inputs, expected artifacts, timeout, retry budget, cost budget, idempotency key, and completion predicate.
3. Prefer event-driven, on-demand wakeups. Avoid permanent polling loops and unbounded agent-to-agent discussion.
4. Use structured handoffs and immutable artifact references; chat is a collaboration surface, not the authoritative task ledger.
5. Enforce per-agent tool allowlists, data scopes, model tiers, and budget reservations before execution.
6. Persist state/checkpoints and use lease/fencing tokens so stale workers cannot commit after recovery or cancellation.
7. Bound retries, recursion, fan-out, concurrency, and token spend. Detect loops and repeated no-progress outputs.
8. Human pause/override/stop must be handled by the independent control path, not by asking an LLM to obey a prompt.
9. Keep audit Agent and blind execution identity independent from research Agents.
10. Test duplicate events, reordered events, worker crashes, partial outputs, cancellation races, and restart recovery.

## Acceptance
No unbounded loops; no duplicate side effects; task state survives restart; role permissions are enforced server-side; budget is reserved/settled atomically; audit boundary cannot be overridden by ordinary Agents.
