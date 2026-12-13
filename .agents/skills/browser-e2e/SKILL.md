---
name: browser-e2e
description: 当实现或验证React界面、页面交互、WebSocket状态、公共群聊、表单或浏览器端到端流程时使用。
---

# Browser E2E and frontend verification

## Purpose
Use the existing frontend stack and Playwright to prove that UI controls are connected to real application behavior. A visual match alone is not functional acceptance.

## Steps
1. Read `prototypes/`, `UI_UX_SPEC.md`, API contracts, and the relevant OpenSpec change. Treat the prototype as a visual/interaction reference; preserve confirmed behavior and responsive hierarchy.
2. Implement explicit loading, empty, error, stale, permission-denied, disconnected, and success states.
3. Bind charts, topology, task status, agent presence, approvals, and chat messages to backend/API/WebSocket data. Clearly label demo fixtures; never present fabricated data as live.
4. Use stable accessible selectors and Playwright tests. Cover navigation, core interactions, validation, permissions, reconnect, duplicate messages, and error handling.
5. Verify at the required desktop viewport sizes and at least one narrower viewport where layout should adapt.
6. Capture screenshots/traces on failure and attach them to the report. Avoid storing tokens, passwords, or private user data in traces.

## Acceptance
- No inert buttons or decorative controls masquerading as actions.
- Every state-changing action has a real API path and visible outcome/error.
- WebSocket reconnect does not duplicate messages or regress state.
- Keyboard/accessibility basics and responsive layout are checked.
- Playwright tests run against the actual app, not a static mock page, for claims of integration.

## Safety
Never expose blind-test data, secrets, internal stack traces, or unauthorized agent messages in the UI.
