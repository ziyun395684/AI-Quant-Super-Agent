# M04 Ten-Agent Roster and Router — G-A Slice

## Scope
- Declares the ten PRD roles A00–A09 and a unique default owner for each typed work category.
- Enforces per-role tool allowlists.
- Only A06 is declared as the blind-data reader and research-approval role.
- No agent can change permissions.
- Routing is deterministic and returns an assignment record only.

## Limitations
- This is not a model invocation runtime, worker process, independent identity provider, or authorization boundary.
- It does not dispatch external tools, call paid APIs, or execute agent work.
- Formal M04-V / AT01 remains open.

## Tests
- `tests/unit/test_m04_agent_roster.py` covers roster completeness, all ten routes, allowlist enforcement, blind-data/approval restriction and permission immutability.
