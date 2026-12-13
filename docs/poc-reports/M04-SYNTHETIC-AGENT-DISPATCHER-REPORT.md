# M04 Synthetic Agent Dispatcher — G-A Slice

## Scope
- Connects the A00–A09 deterministic role router to the durable task journal.
- Claims task leases under the unique default agent identity.
- Supports lease heartbeat, checkpoint, success and failure transitions through the existing revision/fencing rules.
- Rejects role tool requests outside the allowlist before task claim.
- A dispatch receipt cannot be used for another task or after its lease has changed/expired.

## Limitations
- Local synthetic task journal only; no LLM/model invocation, autonomous worker, tool execution or production authentication.
- Work type must be re-supplied when recovering a task; persistent task-to-work-type metadata is a follow-up.
- M04-V / AT01 remain open.

## Tests
- `tests/unit/test_m04_agent_dispatcher.py` covers route/claim, lifecycle, stale lease, allowlist and task identity.
