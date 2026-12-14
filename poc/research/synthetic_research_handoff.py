"""Join fixed research fixture records without issuing research qualifications."""

import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from hashlib import sha256

from poc.replay.synthetic_replay_clock import SyntheticReplayClock
from poc.replay.synthetic_runtime import SyntheticReplayRuntime
from poc.research.synthetic_admission import Gate, GateEvidence, check_research_evidence
from poc.research.synthetic_experiment_register import (
    AttemptRecord,
    FrozenProtocol,
    OutcomeKind,
    SyntheticExperimentRegister,
)
from poc.scheduler.task_journal import Action, Command, SyntheticTaskJournal
from poc.scheduler.task_state import LeaseRef, Task, TaskState
from poc.security.synthetic_audit_submission import SubmissionArtifacts, SyntheticAuditSubmissions


class HandoffRejected(ValueError):
    """Persisted records do not support moving the fixture to the next stage."""


def protocol_artifact(protocol: FrozenProtocol) -> bytes:
    """Bytes used by both the submitter and checker to identify the frozen protocol."""
    record = asdict(protocol)
    record["frozen_at"] = protocol.frozen_at.isoformat(timespec="microseconds")
    return json.dumps(record, sort_keys=True, separators=(",", ":")).encode("ascii")


@dataclass(frozen=True, slots=True)
class HandoffReceipt:
    result_digest: str
    submission_digest: str
    replay_digest: str
    prerequisites_digest: str


class SyntheticResearchHandoff:
    def __init__(
        self,
        tasks: SyntheticTaskJournal,
        attempts: SyntheticExperimentRegister,
        audit: SyntheticAuditSubmissions,
        replay: SyntheticReplayClock,
        *,
        runtime: SyntheticReplayRuntime | None = None,
        replay_account: str | None = None,
    ) -> None:
        if (runtime is None) != (replay_account is None):
            raise ValueError("replay runtime and account must be provided together")
        self._tasks = tasks
        self._attempts = attempts
        self._audit = audit
        self._replay = replay
        self._runtime = runtime
        self._replay_account = replay_account

    def _attempt(self, task_id: str, protocol_id: str) -> AttemptRecord:
        if type(task_id) is not str or re.fullmatch(r"SYNTH-[A-Z0-9-]{1,48}", task_id) is None:
            raise ValueError("synthetic task and attempt identifier required")
        for record in self._attempts.attempts(protocol_id):
            if record.attempt_id == task_id:
                return record
        raise HandoffRejected("matching research attempt is missing")

    def record_outcome(
        self, task_id: str, protocol_id: str, *, lease: LeaseRef, revision: int, now: int
    ) -> Task:
        """Finalize one leased task from its durable terminal attempt, never from caller output."""
        outcome = self._attempt(task_id, protocol_id).outcome
        if outcome is None or outcome.kind is OutcomeKind.CANCELLED:
            raise HandoffRejected("attempt has no forwardable outcome")
        if self._tasks.load(task_id).max_attempts != 1:
            raise HandoffRejected("fixed fixture requires a single-attempt task")
        if outcome.kind is OutcomeKind.COMPLETED:
            self._attempts.evidence(outcome.detail)
            command = Command(Action.SUCCEED, revision, now, lease=lease, digest=outcome.detail)
        else:
            command = Command(Action.FAIL, revision, now, lease=lease)
        return self._tasks.transition(task_id, command)

    def recover_outcome(
        self, task_id: str, protocol_id: str, *, lease: LeaseRef, revision: int, now: int
    ) -> Task:
        """Reconcile a committed experiment after a lost task completion response.

        A terminal task is returned only if its durable outcome agrees; this
        method never reruns an experiment or overwrites a terminal task.
        """
        attempt = self._attempt(task_id, protocol_id)
        outcome = attempt.outcome
        task = self._tasks.load(task_id)
        if outcome is None or outcome.kind is OutcomeKind.CANCELLED:
            raise HandoffRejected("attempt has no recoverable outcome")
        if task.max_attempts != 1:
            raise HandoffRejected("fixed fixture requires a single-attempt task")
        if lease.task_id != task_id or lease.generation != task.attempts:
            raise HandoffRejected("recovery lease identity mismatch")
        if outcome.kind is OutcomeKind.COMPLETED:
            self._attempts.evidence(outcome.detail)
            if task.state is TaskState.SUCCEEDED and task.result == outcome.detail:
                return task
        elif task.state is TaskState.FAILED and task.result is None:
            return task
        if task.state is not TaskState.RUNNING:
            raise HandoffRejected("terminal task and experiment outcome disagree")
        return self.record_outcome(task_id, protocol_id, lease=lease, revision=revision, now=now)

    def check_candidate(
        self,
        *,
        task_id: str,
        protocol_id: str,
        submission_id: str,
        candidate_id: str,
        artifacts: SubmissionArtifacts,
        replay_id: str,
        evidence: tuple[GateEvidence, ...],
        now: datetime,
    ) -> HandoffReceipt:
        attempt = self._attempt(task_id, protocol_id)
        task = self._tasks.load(task_id)
        outcome = attempt.outcome
        if (
            outcome is None
            or outcome.kind is not OutcomeKind.COMPLETED
            or task.state is not TaskState.SUCCEEDED
            or task.result != outcome.detail
        ):
            raise HandoffRejected("completed experiment and successful task must agree")
        self._attempts.evidence(outcome.detail)
        protocol = attempt.protocol
        parameters = self._attempts.evidence(protocol.parameters_ref)
        if (
            artifacts.parameters != parameters
            or sha256(artifacts.code).hexdigest() != protocol.strategy_ref
            or artifacts.protocol != protocol_artifact(protocol)
        ):
            raise HandoffRejected("audit artifacts differ from the frozen research protocol")
        submission = self._audit.verify(submission_id, candidate_id, artifacts)
        ordered_snapshots = tuple(step["snapshot_id"] for step in json.loads(parameters)["steps"])
        if tuple(sorted(ordered_snapshots)) != protocol.snapshot_ids:
            raise HandoffRejected("frozen experiment snapshot references differ")
        if self._runtime is None:
            replay = self._replay.completed_plan_digest(replay_id, ordered_snapshots)
        else:
            # Runtime digest also binds the account ledger, so a completed clock is not enough.
            replay = self._runtime.completion_digest(replay_id, account_id=self._replay_account)

        bound = check_research_evidence(submission, evidence, now=now)
        gate_artifacts = {record.gate: record.artifact for record in evidence}
        if gate_artifacts[Gate.G3] != outcome.detail:
            raise HandoffRejected("G3 evidence refers to a different experiment result")
        if gate_artifacts[Gate.G7_A] != replay:
            raise HandoffRejected("G7-A evidence refers to different replay evidence")
        return HandoffReceipt(outcome.detail, submission, replay, bound)
