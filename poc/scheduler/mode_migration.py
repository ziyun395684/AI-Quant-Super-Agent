"""Migrate running tasks to the authoritative operation mode at safety checkpoints."""

from __future__ import annotations

from poc.scheduler.task_journal import Action, Command, SyntheticTaskJournal
from poc.scheduler.task_state import LeaseRef, Task
from poc.security.control import OperationBlocked, SafetyControl


class ModeCheckpointGate:
    """A task adopts the current mode revision only when it writes a safe checkpoint.

    Emergency stop blocks checkpoints immediately, without waiting for ordinary
    migration; already-running steps are otherwise not interrupted mid-step.
    """

    def __init__(self, journal: SyntheticTaskJournal, control: SafetyControl) -> None:
        self._journal = journal
        self._control = control

    def checkpoint(
        self, task_id: str, *, lease: LeaseRef, digest: str, revision: int, now: int
    ) -> Task:
        if self._control.snapshot().status != "RUNNING":
            raise OperationBlocked("global safety control is not running")
        mode = self._control.operation_mode()
        return self._journal.transition(
            task_id,
            Command(
                Action.CHECKPOINT,
                revision=revision,
                now=now,
                lease=lease,
                digest=digest,
                mode_revision=mode.revision,
            ),
        )
