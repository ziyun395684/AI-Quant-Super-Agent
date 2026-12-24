"""Application boundary for safety-control operations requiring trusted identity."""

from __future__ import annotations

from collections.abc import Callable

from poc.security.authz import Action, AuthorizationDenied, Principal, ServerAuthorizer
from poc.security.control import (
    _APPLICATION_AUTHORITY,
    ControlSnapshot,
    InvalidRecovery,
    ModeSnapshot,
    OperationMode,
    SafetyControl,
)
from poc.security.recovery import RecoveryEvidenceProvider


class SafetyControlApplication:
    """Expose authenticated stop/recovery operations over the low-level store.

    Deployments must expose this application service, not the underlying
    ``SafetyControl`` mutators, and inject an authenticator backed by a protected
    identity source. This class is an application boundary, not an HTTP server.
    """

    def __init__(
        self,
        control: SafetyControl,
        authorizer: ServerAuthorizer,
        *,
        recovery_evidence: RecoveryEvidenceProvider | None = None,
    ) -> None:
        self._control = control
        self._authorizer = authorizer
        self._recovery_evidence = recovery_evidence

    def request_emergency_stop(
        self, credential: str | None, *, reason: str, precondition=None
    ) -> ControlSnapshot:
        """Return STOPPING on acceptance, not proof all services have stopped."""
        principal = self._authorizer.require(credential, Action.EMERGENCY_STOP)
        return self._control.stop(
            actor=principal.subject_id,
            reason=reason,
            _authority=_APPLICATION_AUTHORITY,
            precondition=precondition,
        )

    def recover_global_run(
        self, credential: str | None, *, reason: str, confirmed: bool
    ) -> ControlSnapshot:
        principal = self._authorizer.require(credential, Action.RECOVER_GLOBAL_RUN)
        if confirmed is not True:
            raise InvalidRecovery("explicit human confirmation is required")
        if self._recovery_evidence is None:
            raise InvalidRecovery("independent recovery evidence provider is unavailable")
        current = self._control.snapshot()
        if current.status == "RECOVERING":
            # Resume after an interrupted promotion: evidence is already bound to the round.
            recovering = self._control.begin_recovery(
                actor=principal.subject_id,
                reason=reason,
                human_confirmed=confirmed,
                proof=None,
                _authority=_APPLICATION_AUTHORITY,
            )
        elif current.status == "STOPPED":
            recovering = self._collect_and_begin(principal, credential, current, reason, confirmed)
        else:
            raise InvalidRecovery("all required services must confirm stop before recovery")
        # Local PoC host: release the trusted in-process services one at a time.
        # Real deployments have each service confirm its own release independently.
        for service_id in self._control.pending_release_services():
            self._control.confirm_released(
                service_id=service_id,
                fencing_token=recovering.fencing_token,
                _authority=_APPLICATION_AUTHORITY,
            )
        # Re-check the administrator and grant immediately before promoting to RUNNING.
        current = self._authorizer.require(credential, Action.RECOVER_GLOBAL_RUN)
        if current != principal:
            raise AuthorizationDenied("recovery authorization changed before promotion")
        return self._control.finalize_recovery(
            actor=principal.subject_id, reason=reason, _authority=_APPLICATION_AUTHORITY
        )

    def switch_global_mode(
        self,
        credential: str | None,
        *,
        mode: OperationMode,
        reason: str,
        confirmed: bool,
        scope: str = "global",
    ) -> ModeSnapshot:
        """Only the human administrator may move the global run mode."""
        principal = self._authorizer.require(credential, Action.CHANGE_GLOBAL_MODE)
        if confirmed is not True:
            raise InvalidRecovery("explicit human confirmation is required")
        return self._control.set_operation_mode(
            mode,
            actor=principal.subject_id,
            reason=reason,
            human_confirmed=confirmed,
            scope=scope,
            _authority=_APPLICATION_AUTHORITY,
        )

    def _collect_and_begin(
        self,
        principal: Principal,
        credential: str | None,
        stopped: ControlSnapshot,
        reason: str,
        confirmed: bool,
    ) -> ControlSnapshot:
        # External evidence collection must not hold the stop/transaction lock.
        try:
            proof = self._recovery_evidence(stopped.fencing_token)
        except OSError:
            raise InvalidRecovery("independent recovery evidence provider is unavailable") from None
        if proof is None:
            raise InvalidRecovery("independent recovery evidence is required")
        # Evidence can take time; re-check the same administrator and grant before writing.
        # This narrows the collection window, not the deployment's authorization/commit race.
        current = self._authorizer.require(credential, Action.RECOVER_GLOBAL_RUN)
        if current != principal:
            raise AuthorizationDenied("recovery authorization changed while collecting evidence")
        return self._control.begin_recovery(
            actor=principal.subject_id,
            reason=reason,
            human_confirmed=confirmed,
            proof=proof,
            _authority=_APPLICATION_AUTHORITY,
        )


class SingleServiceControlApplication(SafetyControlApplication):
    """A sole worker may acknowledge only its own stop under its exclusive lock."""

    def __init__(
        self,
        control: SafetyControl,
        authorizer: ServerAuthorizer,
        *,
        service_id: str,
        verify_idle: Callable[[], bool],
        recovery_evidence: RecoveryEvidenceProvider,
    ):
        if control._services != (service_id,):
            raise AuthorizationDenied("service manifest must name only this worker")
        super().__init__(control, authorizer, recovery_evidence=recovery_evidence)
        self._service_id = service_id
        self._verify_idle = verify_idle

    def confirm_single_service_stopped(
        self, credential: str, *, fencing_token: int
    ) -> ControlSnapshot:
        self._authorizer.require(credential, Action.EMERGENCY_STOP)
        if self._verify_idle() is not True:
            raise AuthorizationDenied("no exclusive idle worker attestation")
        return self._control.acknowledge_stopped(
            service_id=self._service_id,
            fencing_token=fencing_token,
            _authority=_APPLICATION_AUTHORITY,
        )
