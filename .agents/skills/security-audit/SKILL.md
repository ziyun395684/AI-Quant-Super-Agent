---
name: security-audit
description: 当涉及盲测、审计否决、权限、沙箱、密钥、提示词注入、数据外发、人工审批或安全恢复时使用。
---

# Independent security and audit workflow

## Non-negotiable boundaries
- Ordinary research Agents cannot read raw blind-test data, alter audit results, or override an audit veto.
- Only the isolated deterministic execution service may access raw blind data using scoped credentials.
- No real-money order route or broker live-trading credentials in V1.
- The local PoC's ordinary Bridge egress exception applies only to synthetic-data development infrastructure; it does not weaken production sandbox, blind-data, or safety boundaries.

## Steps
1. Identify assets, principals, trust boundaries, data classification, and allowed flows.
2. Threat-model prompt injection, malicious strategy code, dependency compromise, secret exfiltration, privilege escalation, replay, and audit tampering.
3. Verify server-side authorization on every operation; UI hiding is not access control.
4. Run untrusted code in a restricted sandbox with least privilege, bounded CPU/memory/PIDs/time, no Docker socket, and controlled inputs/outputs.
5. Keep secrets out of prompts, logs, Git, artifacts, and browser traces. Use scoped secret injection and rotation procedures.
6. Blind-data access must be brokered by an independent service; disclose only approved aggregate outcomes and controlled failure categories.
7. Bind approvals to exact action, actor, artifact hash, parameters, risk class, expiry, and verified execution result.
8. Test deny paths: unauthorized read/write, cross-project access, secret access, outbound attempts, audit-veto override, stale approval, replay, and emergency stop.
9. Record evidence and unresolved risk; never claim a security property based only on configuration inspection.

## Acceptance
Negative tests demonstrate denied access; audit evidence is tamper-evident; blind data remains isolated; kill switch works independently; recovery is explicit and logged. Any critical bypass blocks acceptance.
