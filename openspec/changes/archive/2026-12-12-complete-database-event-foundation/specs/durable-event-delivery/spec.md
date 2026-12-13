# Capability: durable-event-delivery

## Purpose

提供MySQL权威事件记录与Redis Streams至少一次投递能力，通过事务Inbox和聚合版本检查保障本地业务副作用幂等，并支持从权威记录恢复传输流。

## ADDED Requirements
### Requirement: Transactional authority
The system SHALL persist each domain event in the same MySQL transaction as its business-state mutation. Redis SHALL NOT be treated as the authoritative event ledger.

#### Scenario: Business transaction rollback
- GIVEN a business mutation and an Outbox event are staged in one transaction
- WHEN the transaction rolls back
- THEN neither the business mutation nor the Outbox event is visible

### Requirement: At-least-once relay
The relay SHALL retain an event until delivery is durably recorded in MySQL and SHALL permit safe redelivery after a crash.

#### Scenario: Crash after stream append
- GIVEN a stream append succeeded but the relay did not record publication
- WHEN the lease expires and another relay retries
- THEN delivery may repeat but the consumer SHALL apply the business side effect at most once

### Requirement: Durable idempotent consumption
The system SHALL persist consumer/event identity in the same transaction as its side effect and SHALL reject aggregate-version gaps from normal acknowledgement.

#### Scenario: Duplicate delivery
- GIVEN a consumer previously committed an event
- WHEN the same event is delivered again
- THEN the handler SHALL NOT apply the side effect again

### Requirement: Rebuild from authority
The system SHALL be able to reconstruct Redis stream contents from retained MySQL events after Redis data loss.

#### Scenario: Redis stream loss
- GIVEN authoritative Outbox events remain in MySQL and the stream is missing
- WHEN rebuild runs
- THEN the stream can be repopulated and duplicate side effects remain prevented

### Requirement: Secure local Redis configuration
The local Redis service SHALL require a protected secret, use AOF and `noeviction`, bind only to loopback, and retain its project-specific named volume.

#### Scenario: Redis starts only with protected local settings
- GIVEN the project-specific secret file is present
- WHEN the Redis Compose service starts
- THEN the listener SHALL be loopback-only, authentication SHALL be required, AOF SHALL be enabled, and the eviction policy SHALL be `noeviction`
