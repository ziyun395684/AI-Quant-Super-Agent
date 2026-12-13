# Bound approval ledger

## ADDED Requirements

### Requirement: Approval binds an immutable request snapshot
The system SHALL bind each approval request to canonical content, target object, change version, explicit budget ceiling, and UTC expiry. A changed binding SHALL require a new request.

#### Scenario: Exact approval binding
- **WHEN** an authorized applicant creates an approval request with all required binding fields
- **THEN** the system stores a canonical digest and immutable binding snapshot

#### Scenario: Changed request cannot reuse approval
- **WHEN** execution is requested with a content, target, version, budget, or expiry value different from the approved snapshot
- **THEN** the system denies execution without changing execution state

### Requirement: Approval decision is authenticated and evidenced
The system SHALL authorize approval decisions server-side and SHALL require decision evidence for approval. Expired requests SHALL NOT be approved or executed.

#### Scenario: Unauthorized decision
- **WHEN** a non-approver attempts to decide a pending request
- **THEN** the system denies the decision and leaves the request unchanged

#### Scenario: Approval without evidence
- **WHEN** an authorized approver attempts approval without evidence
- **THEN** the system rejects the decision and leaves the request pending

### Requirement: Approval and execution states are separate
The system SHALL persist approval decision state independently from execution state. Approval alone SHALL NOT be reported as execution success.

#### Scenario: Approved but not executed
- **WHEN** an approval is granted
- **THEN** approval state is approved while execution state remains not-started

#### Scenario: Record execution result
- **WHEN** an authorized execution reporter starts and completes a matching, unexpired approval with an execution identifier and evidence
- **THEN** execution state records running and then succeeded or failed independently of approval state
