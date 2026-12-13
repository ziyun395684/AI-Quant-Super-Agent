---
name: test-engineering
description: 当创建或修改单元、集成、属性、故障注入测试，或评估测试覆盖范围时使用。
---

# Test engineering workflow

## Principles
Tests must prove behavior, not merely exercise code. Distinguish unit, integration, contract, property, recovery, security-negative, and end-to-end tests. Mocks and synthetic data prove mechanisms only; they do not prove real provider/data capability.

## Steps
1. Read the relevant OpenSpec change, acceptance criteria, existing fixtures, and test conventions.
2. Identify observable behavior, invariants, boundary cases, failure modes, and forbidden side effects before writing tests.
3. Keep unit tests deterministic; use fixed seeds and frozen clocks where relevant.
4. Integration tests must use the actual isolated service when claiming integration coverage. Skip with explicit `BLOCKED`/`NOT_RUN` when service prerequisites are absent; never convert connection failures into passes.
5. For concurrency, test race conditions, idempotency, transaction boundaries, retry behavior, and resource limits. Use bounded workers and bounded test data.
6. For property tests, state invariants and set reproducible seeds / bounded examples.
7. For fault injection, isolate disposable test resources and define rollback before destructive steps.
8. Produce JUnit or equivalent machine-readable output plus a concise evidence report.

## Required reporting
Report test ID, requirement link, exact command, exit code, environment, expected/actual result, evidence path, and status (`PASS`, `FAIL`, `BLOCKED`, `NOT_RUN`, `PARTIAL`).

## Forbidden
No fabricated test results, no test-only production bypass, no use of real credentials or real funds, no destructive operations against non-PoC resources.
