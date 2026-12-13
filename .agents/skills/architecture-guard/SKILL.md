---
name: architecture-guard
description: 当新增模块、修改跨模块调用、改变数据流、事件、权限边界、部署结构或架构决策时使用。
---

# Architecture guard

## Mission
Prevent implementation drift from the approved PRD/SAD and B2 decisions. This skill is a reviewer/workflow, not authority to invent or silently amend product decisions.

## Required checks
1. Identify the affected module, its owner, public interfaces, persistence ownership, emitted/consumed events, and security boundary.
2. Read the current authoritative design documents and `TECHNICAL_DECISIONS.md`; resolve precedence from the repository's documented decision rules.
3. Enforce modular-monolith boundaries: modules communicate through declared application interfaces/events, not arbitrary cross-module table writes or imports.
4. Keep independent deterministic safety/control and audit execution boundaries separate from ordinary Agent orchestration.
5. Preserve MySQL as authoritative transactional state where selected; Redis is delivery/cache infrastructure, not source of truth. Treat Milvus/Neo4j as optional projections until accepted by PoC.
6. Preserve the no-real-trading architecture rule. No broker live-order gateway, live credentials, or production order route may be added.
7. Record material architecture changes as ADR/OpenSpec changes with migration, rollback, data compatibility, resource, and test impact.
8. If a source requirement is missing or conflicting, register a blocker and propose options; do not silently decide.

## Review checklist
- Dependency direction and module ownership
- API/event contracts and schema versioning
- Transaction boundaries and idempotency
- Failure isolation and recovery
- Resource cost on the known 16GB-class Windows/WSL2 host
- Security principals, data exposure and audit trail
- Testability and operational observability

## Acceptance
No unapproved architecture drift; important decisions are recorded; modules remain independently testable; prohibited trading capability remains absent.

## B2.2 gate scheduling
Distinguish G-A module-local evidence, G-B cross-module integration and G-C final M17-V release. Do not demand downstream runtime evidence before independent implementation. Keep missing evidence PARTIAL/BLOCKED/NOT_RUN and map it to the original requirement, owner, trigger and final gate. Never enable unverified dangerous execution or relax acceptance. Continue independent coding and fixed authorized fixture tests; do not rerun unchanged passing tests unless regression is relevant.
Check the dependency graph for cycles between implementation and acceptance. Split interface development from integration and runtime permission; preserve all security boundaries.
