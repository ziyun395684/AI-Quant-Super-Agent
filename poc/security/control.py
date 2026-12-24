"""Deterministic, persistent safety gate primitives.

This module is a local PoC implementation, not an authentication boundary. Callers
must authorize control operations and keep ``assert_allowed`` plus every protected
side effect inside the same authoritative database transaction.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import uuid4

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Integer,
    MetaData,
    String,
    Table,
    insert,
    inspect,
    select,
    update,
)
from sqlalchemy.dialects.mysql import VARCHAR
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import SQLAlchemyError

from poc.security.recovery import (
    InvalidRecoveryEvidence,
    RecoveryEvidence,
    verify_recovery_evidence,
)

metadata = MetaData()
control_state = Table(
    "safety_control_state",
    metadata,
    Column("singleton_id", String(16), primary_key=True),
    Column("status", String(16), nullable=False),
    Column("fencing_token", BigInteger, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Column("actor", String(128), nullable=False),
    Column("reason", String(512), nullable=False),
)
control_audit = Table(
    "safety_control_audit",
    metadata,
    Column("audit_id", String(32), primary_key=True),
    Column("operation", String(16), nullable=False),
    Column("fencing_token", BigInteger, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("actor", String(128), nullable=False),
    Column("reason", String(512), nullable=False),
)
audit_chain = Table(
    "safety_control_audit_chain",
    metadata,
    Column("sequence", Integer, primary_key=True, autoincrement=True),
    Column("audit_id", String(32), nullable=False, unique=True),
    Column("previous_hash", String(64), nullable=False),
    Column("entry_hash", String(64), nullable=False),
)
_service_id_type = String(128).with_variant(
    VARCHAR(128, charset="ascii", collation="ascii_bin"), "mysql"
)
required_services = Table(
    "safety_required_service",
    metadata,
    Column("service_id", _service_id_type, primary_key=True),
)
service_stop_ack = Table(
    "safety_service_stop_ack",
    metadata,
    Column("fencing_token", BigInteger, primary_key=True),
    Column("service_id", _service_id_type, primary_key=True),
    Column("status", String(16), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)
service_release_ack = Table(
    "safety_service_release_ack",
    metadata,
    Column("fencing_token", BigInteger, primary_key=True),
    Column("service_id", _service_id_type, primary_key=True),
    Column("status", String(16), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)
operation_mode = Table(
    "safety_operation_mode",
    metadata,
    Column("singleton_id", String(16), primary_key=True),
    Column("mode", String(16), nullable=False),
    Column("scope", String(128), nullable=False),
    Column("revision", BigInteger, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)
_AUDIT_GENESIS = "0" * 64
_SERVICE_ID = re.compile(r"[a-z][a-z0-9_-]{0,127}", re.ASCII)
# Audited records that never advance the stop/resume fence; tail checks skip them.
_NON_TRANSITION_AUDIT = frozenset({"MODE_CHANGE"})
_DEFAULT_MODE = "AUTONOMOUS"
_DEFAULT_SCOPE = "global"
_MAX_FENCE = 2**63 - 1
_STOP_COMPLETE_REASON = "all required services confirmed stopped"
_STOP_TIME_PREFIX = _STOP_COMPLETE_REASON + " at "

Status = Literal["STOPPING", "STOPPED", "RECOVERING", "RUNNING"]
OperationMode = Literal["AUTONOMOUS", "GUIDED", "APPROVAL"]
_MODES = frozenset(("AUTONOMOUS", "GUIDED", "APPROVAL"))


def _utc_now() -> datetime:
    return datetime.now(UTC)


class SafetyControlError(RuntimeError):
    """Base class for deterministic safety-gate failures."""


class SafetyControlUnavailable(SafetyControlError):
    """The authoritative control record is missing or cannot be read."""


class OperationBlocked(SafetyControlError):
    """A side effect was attempted while stopped or with a stale fence."""


class InvalidRecovery(SafetyControlError):
    """Recovery was not explicit or the state was not eligible for recovery."""


class InvalidStopAcknowledgement(SafetyControlError):
    """A stop acknowledgement is unknown, stale, or incompatible with state."""


class AuditIntegrityError(SafetyControlError):
    """The append-only audit hash chain is missing or inconsistent."""


@dataclass(frozen=True)
class ControlSnapshot:
    status: Status
    fencing_token: int
    updated_at: datetime
    actor: str
    reason: str


@dataclass(frozen=True)
class ModeSnapshot:
    """Authoritative global run mode and the scope it was granted for."""

    mode: OperationMode
    scope: str
    revision: int
    updated_at: datetime


_APPLICATION_AUTHORITY = object()


class SafetyControl:
    """Persistent stop/resume gate using the caller's authoritative SQL database.

    Pristine stores start STOPPING. Legacy stores require explicit migration.
    Low-level mutators are closed by default: use ``SafetyControlApplication``
    (the authenticated application boundary) or construct an isolated local
    fixture with ``local_fixture=True``. Reads and ``assert_allowed`` stay open.
    """

    _SINGLETON_ID = "global"

    def __init__(
        self, engine: Engine, *, services: Iterable[str], local_fixture: bool = False
    ) -> None:
        if isinstance(services, (str, bytes)):
            raise TypeError("provide a collection of required service IDs")
        items = tuple(services)
        if not items or not all(self._is_service_id(item) for item in items):
            raise ValueError("provide non-empty canonical lowercase ASCII service IDs")
        if len(items) != len(set(items)):
            raise ValueError("required service IDs must be unique")
        self.engine = engine
        self._services = tuple(sorted(items))
        self._local_fixture = local_fixture is True

    def _require_writer(self, authority: object | None) -> None:
        if self._local_fixture or authority is _APPLICATION_AUTHORITY:
            return
        raise SafetyControlUnavailable(
            "low-level safety control mutators are closed; use SafetyControlApplication "
            "or an explicit local fixture"
        )

    @staticmethod
    def _is_service_id(value: object) -> bool:
        return isinstance(value, str) and _SERVICE_ID.fullmatch(value) is not None

    @staticmethod
    def _is_fence(value: object) -> bool:
        return type(value) is int and 0 <= value <= _MAX_FENCE

    @classmethod
    def _lock_state(cls, conn: Connection) -> ControlSnapshot | None:
        # SQLAlchemy can report an active transaction even when the DBAPI is in
        # AUTOCOMMIT. In that case a MySQL row lock would not protect the effect.
        try:
            autocommit = conn.dialect.detect_autocommit_setting(conn.connection.dbapi_connection)
        except NotImplementedError as exc:
            raise SafetyControlUnavailable("cannot establish authority transaction mode") from exc
        if autocommit:
            raise SafetyControlUnavailable("authority requires non-autocommit transactions")
        row = conn.execute(
            select(control_state)
            .where(control_state.c.singleton_id == cls._SINGLETON_ID)
            .with_for_update()
        ).first()
        if row is None:
            return None
        state = cls._snapshot(row)
        if state.status not in ("STOPPING", "STOPPED", "RECOVERING", "RUNNING") or not (
            cls._is_fence(state.fencing_token)
        ):
            raise SafetyControlUnavailable("invalid authoritative control state")
        return state

    @classmethod
    def _require_state(cls, conn: Connection) -> ControlSnapshot:
        state = cls._lock_state(conn)
        if state is None:
            raise SafetyControlUnavailable("safety control is not initialized")
        return state

    @staticmethod
    def _read_manifest(conn: Connection) -> tuple[str, ...]:
        values = conn.execute(select(required_services.c.service_id).with_for_update()).scalars()
        # Compare exact Python strings, not the database's collation or sort order.
        return tuple(sorted(values))

    def _require_manifest(self, conn: Connection) -> None:
        if self._read_manifest(conn) != self._services:
            raise SafetyControlUnavailable("required services do not match persistent manifest")

    def _pending(self, conn: Connection, token: int) -> tuple[str, ...]:
        rows = conn.execute(
            select(service_stop_ack.c.service_id, service_stop_ack.c.status)
            .where(service_stop_ack.c.fencing_token == token)
            .with_for_update()
        ).all()
        if {service_id for service_id, _ in rows} != set(self._services) or any(
            status not in ("PENDING", "STOPPED") for _, status in rows
        ):
            raise SafetyControlUnavailable("stop round does not match the required services")
        return tuple(sorted(service_id for service_id, status in rows if status == "PENDING"))

    def _released(self, conn: Connection, token: int) -> tuple[str, ...]:
        rows = conn.execute(
            select(service_release_ack.c.service_id, service_release_ack.c.status)
            .where(service_release_ack.c.fencing_token == token)
            .with_for_update()
        ).all()
        if {service_id for service_id, _ in rows} != set(self._services) or any(
            status not in ("PENDING", "RELEASED") for _, status in rows
        ):
            raise SafetyControlUnavailable("recovery round does not match the required services")
        return tuple(sorted(service_id for service_id, status in rows if status == "PENDING"))

    def _require_run_evidence(self, conn: Connection, token: int) -> None:
        if token < 1 or self._pending(conn, token - 1):
            raise SafetyControlUnavailable("running fence lacks a completed preceding stop round")
        if not self._chain_valid(conn, expected_tail=(("RECOVER",), token)):
            raise AuditIntegrityError("running fence lacks valid recovery audit evidence")

    @classmethod
    def _state_audit_valid(cls, conn: Connection, state: ControlSnapshot) -> bool:
        operations = {
            "STOPPING": ("STOP_REQUEST", "STOP_ACK"),
            "STOPPED": ("STOP_COMPLETE",),
            "RECOVERING": ("RECOVERY_CHECK", "RECOVER_RELEASE"),
            "RUNNING": ("RECOVER",),
        }
        return cls._chain_valid(conn, expected_tail=(operations[state.status], state.fencing_token))

    def initialize(self, *, migrate_legacy: bool = False) -> None:
        """Bootstrap a pristine schema or explicitly fence a verified legacy state.

        Never rebuild a damaged managed manifest or infer confirmations from legacy
        state. On MySQL, provision schema before starting concurrent workers.
        """
        inspector = inspect(self.engine)
        audit_chain_existed = inspector.has_table(audit_chain.name)
        if not audit_chain_existed and inspector.has_table(control_state.name):
            with self.engine.connect() as conn:
                if self._lock_state(conn) is not None and migrate_legacy is not True:
                    raise SafetyControlUnavailable(
                        "missing audit table; review explicit fenced migration"
                    )
        metadata.create_all(self.engine)
        with self.engine.begin() as conn:
            self._ensure_operation_mode(conn)
            state = self._lock_state(conn)
            configured = self._read_manifest(conn)
            if configured:
                self._require_manifest(conn)
                if state is None:
                    raise SafetyControlUnavailable("manifest exists without a control state")
                if state.status == "RUNNING":
                    self._require_run_evidence(conn, state.fencing_token)
                elif state.status == "RECOVERING":
                    self._released(conn, state.fencing_token)
                    if not self._state_audit_valid(conn, state):
                        raise AuditIntegrityError(
                            "recovering phase audit evidence disappeared or is invalid"
                        )
                else:
                    pending = self._pending(conn, state.fencing_token)
                    if bool(pending) != (state.status == "STOPPING"):
                        raise SafetyControlUnavailable(
                            "stop status disagrees with its confirmations"
                        )
                    if not self._state_audit_valid(conn, state):
                        raise AuditIntegrityError("audit chain records disappeared or are invalid")
                return

            history = (
                conn.execute(select(control_audit.c.operation).with_for_update()).scalars().all()
            )
            has_receipts = (
                conn.execute(
                    select(service_stop_ack.c.service_id).limit(1).with_for_update()
                ).first()
                is not None
            )
            if has_receipts or any(op not in ("STOP", "RECOVER") for op in history):
                raise SafetyControlUnavailable("required-service manifest is missing")
            if state is None:
                if history or not self._chain_valid(conn):
                    raise AuditIntegrityError("audit exists without a control state")
                token, reason = 0, "fail-closed initialization"
            else:
                if migrate_legacy is not True or state.status not in ("STOPPED", "RUNNING"):
                    raise SafetyControlUnavailable(
                        "legacy control requires explicit fenced migration"
                    )
                self._bootstrap_audit_chain(conn, allow_legacy_bootstrap=not audit_chain_existed)
                if not self._chain_valid(conn):
                    raise AuditIntegrityError("legacy audit integrity check failed")
                token, reason = (
                    min(state.fencing_token + 1, _MAX_FENCE),
                    (f"fail-closed migration from legacy {state.status}"),
                )

            conn.execute(
                insert(required_services), [{"service_id": item} for item in self._services]
            )
            self._start_stop_round(
                conn,
                token=token,
                actor="system",
                reason=reason,
                new_state=state is None,
                enroll_services=token < _MAX_FENCE,
            )

    @staticmethod
    def _audit_payload(row: object) -> bytes:
        mapping = row._mapping if hasattr(row, "_mapping") else row
        created_at = mapping["created_at"]
        if created_at.tzinfo is not None:
            created_at = created_at.astimezone(UTC).replace(tzinfo=None)
        record = {
            "audit_id": mapping["audit_id"],
            "operation": mapping["operation"],
            "fencing_token": mapping["fencing_token"],
            "created_at": created_at.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            "actor": mapping["actor"],
            "reason": mapping["reason"],
        }
        return json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")

    @classmethod
    def _entry_hash(cls, previous_hash: str, row: object) -> str:
        return hashlib.sha256(
            previous_hash.encode("ascii") + b"\n" + cls._audit_payload(row)
        ).hexdigest()

    @classmethod
    def _chain_valid(
        cls,
        conn: Connection,
        *,
        expected_tail: tuple[tuple[str, ...], int] | None = None,
    ) -> bool:
        chain_rows = (
            conn.execute(select(audit_chain).order_by(audit_chain.c.sequence).with_for_update())
            .mappings()
            .all()
        )
        audit_rows = conn.execute(select(control_audit).with_for_update()).mappings().all()
        if len(chain_rows) != len(audit_rows):
            return False
        by_id = {row["audit_id"]: row for row in audit_rows}
        previous_hash = _AUDIT_GENESIS
        for chain_row in chain_rows:
            audit_row = by_id.get(chain_row["audit_id"])
            if audit_row is None or chain_row["previous_hash"] != previous_hash:
                return False
            expected = cls._entry_hash(previous_hash, audit_row)
            if chain_row["entry_hash"] != expected:
                return False
            previous_hash = expected
        if expected_tail is not None:
            operations, token = expected_tail
            tail = next(
                (
                    by_id[chain_row["audit_id"]]
                    for chain_row in reversed(chain_rows)
                    if by_id[chain_row["audit_id"]]["operation"] not in _NON_TRANSITION_AUDIT
                ),
                None,
            )
            return (
                tail is not None
                and tail["operation"] in operations
                and tail["fencing_token"] == token
            )
        return True

    def _bootstrap_audit_chain(self, conn: Connection, *, allow_legacy_bootstrap: bool) -> None:
        """Hash legacy audit rows only when the chain table is first introduced."""
        has_chain = conn.execute(select(audit_chain.c.sequence).limit(1).with_for_update()).first()
        if has_chain is not None:
            return
        rows = (
            conn.execute(
                select(control_audit)
                .order_by(control_audit.c.created_at, control_audit.c.audit_id)
                .with_for_update()
            )
            .mappings()
            .all()
        )
        if rows and not allow_legacy_bootstrap:
            raise AuditIntegrityError("audit chain records disappeared after initialization")
        previous_hash = _AUDIT_GENESIS
        for row in rows:
            entry_hash = self._entry_hash(previous_hash, row)
            conn.execute(
                insert(audit_chain).values(
                    audit_id=row["audit_id"], previous_hash=previous_hash, entry_hash=entry_hash
                )
            )
            previous_hash = entry_hash

    def verify_audit_chain(self) -> bool:
        """Verify audit linkage and the tail required by the current control state."""
        with self.engine.connect() as conn:
            try:
                state = self._require_state(conn)
                return self._state_audit_valid(conn, state)
            except SQLAlchemyError as exc:
                raise SafetyControlUnavailable("authoritative audit chain cannot be read") from exc

    def _append_audit(
        self,
        conn: Connection,
        *,
        operation: str,
        fencing_token: int,
        actor: str,
        reason: str,
        created_at: datetime,
        link: bool = True,
    ) -> None:
        previous = (
            conn.execute(
                select(audit_chain.c.entry_hash)
                .order_by(audit_chain.c.sequence.desc())
                .limit(1)
                .with_for_update()
            ).first()
            if link
            else None
        )
        previous_hash = previous[0] if previous is not None else _AUDIT_GENESIS
        # MySQL DATETIME has second precision unless fractional precision is declared.
        # Canonicalize before hashing and writing to keep read-after-write hashes stable.
        created_at = created_at.astimezone(UTC).replace(microsecond=0, tzinfo=None)
        record = {
            "audit_id": uuid4().hex,
            "operation": operation,
            "fencing_token": fencing_token,
            "created_at": created_at,
            "actor": actor,
            "reason": reason,
        }
        conn.execute(insert(control_audit).values(**record))
        if not link:
            # Record the emergency action without legitimizing missing or damaged history.
            return
        entry_hash = self._entry_hash(previous_hash, record)
        conn.execute(
            insert(audit_chain).values(
                audit_id=record["audit_id"], previous_hash=previous_hash, entry_hash=entry_hash
            )
        )

    @staticmethod
    def _validate_actor_reason(actor: str, reason: str) -> None:
        if not isinstance(actor, str) or not actor.strip() or len(actor) > 128:
            raise ValueError("actor must be a non-empty string of at most 128 characters")
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 512:
            raise ValueError("reason must be a non-empty string of at most 512 characters")

    @staticmethod
    def _snapshot(row: object) -> ControlSnapshot:
        mapping = row._mapping  # SQLAlchemy Row
        return ControlSnapshot(
            status=mapping["status"],
            fencing_token=mapping["fencing_token"],
            updated_at=mapping["updated_at"],
            actor=mapping["actor"],
            reason=mapping["reason"],
        )

    def snapshot(self) -> ControlSnapshot:
        """Read a consistent snapshot; never report an unproven STOPPED/RUNNING."""
        with self.engine.connect() as conn:
            state = self._require_state(conn)
            if state.status != "STOPPING":
                self._require_manifest(conn)
                if state.status == "RUNNING":
                    self._require_run_evidence(conn, state.fencing_token)
                elif state.status == "RECOVERING":
                    self._released(conn, state.fencing_token)
                elif self._pending(conn, state.fencing_token):
                    raise SafetyControlUnavailable("stopped state lacks required confirmations")
            return state

    def _ensure_operation_mode(self, conn: Connection) -> None:
        """Bootstrap the default mode once; never overwrite an operator's choice."""
        row = conn.execute(
            select(operation_mode.c.mode)
            .where(operation_mode.c.singleton_id == self._SINGLETON_ID)
            .with_for_update()
        ).first()
        if row is None:
            conn.execute(
                insert(operation_mode).values(
                    singleton_id=self._SINGLETON_ID,
                    mode=_DEFAULT_MODE,
                    scope=_DEFAULT_SCOPE,
                    revision=0,
                    updated_at=_utc_now(),
                )
            )

    @staticmethod
    def _mode_snapshot(row: object) -> ModeSnapshot:
        mapping = row._mapping  # SQLAlchemy Row
        return ModeSnapshot(
            mode=mapping["mode"],
            scope=mapping["scope"],
            revision=mapping["revision"],
            updated_at=mapping["updated_at"],
        )

    def operation_mode(self) -> ModeSnapshot:
        """Read the durable global run mode; unset stores report the default."""
        with self.engine.connect() as conn:
            row = conn.execute(
                select(operation_mode).where(operation_mode.c.singleton_id == self._SINGLETON_ID)
            ).first()
            if row is None:
                raise SafetyControlUnavailable("safety control is not initialized")
            return self._mode_snapshot(row)

    def set_operation_mode(
        self,
        mode: OperationMode,
        *,
        actor: str,
        reason: str,
        human_confirmed: bool = False,
        scope: str = _DEFAULT_SCOPE,
        now: datetime | None = None,
        _authority: object | None = None,
    ) -> ModeSnapshot:
        """Change the global run mode; requires a human administrator confirmation.

        The mode is recorded with its granted scope and an audited reason. Effect-level
        enforcement (orders, paid spend, L3 upgrades) is wired by the modules that own
        those effects, not by this store.
        """
        self._require_writer(_authority)
        if type(mode) is not str or mode not in _MODES:
            raise ValueError("invalid operation mode")
        self._validate_actor_reason(actor, reason)
        if not isinstance(scope, str) or not scope.strip() or len(scope) > 128:
            raise ValueError("scope must be a non-empty string of at most 128 characters")
        if human_confirmed is not True:
            raise OperationBlocked("changing the global operation mode requires human confirmation")
        combined = f"{mode} scope={scope.strip()}: {reason.strip()}"
        if len(combined) > 512:
            raise ValueError("mode change reason must fit 512 characters with the mode prefix")
        timestamp = now or _utc_now()
        with self.engine.begin() as conn:
            self._ensure_operation_mode(conn)
            state = self._require_state(conn)
            row = conn.execute(
                select(operation_mode)
                .where(operation_mode.c.singleton_id == self._SINGLETON_ID)
                .with_for_update()
            ).first()
            if row is None:
                raise SafetyControlUnavailable("safety control is not initialized")
            current = self._mode_snapshot(row)
            if current.mode == mode and current.scope == scope.strip():
                return current
            revision = current.revision + 1
            conn.execute(
                update(operation_mode)
                .where(operation_mode.c.singleton_id == self._SINGLETON_ID)
                .values(
                    mode=mode,
                    scope=scope.strip(),
                    revision=revision,
                    updated_at=timestamp,
                )
            )
            self._append_audit(
                conn,
                operation="MODE_CHANGE",
                fencing_token=state.fencing_token,
                actor=actor,
                reason=combined,
                created_at=timestamp,
            )
            return ModeSnapshot(
                mode=mode,
                scope=scope.strip(),
                revision=revision,
                updated_at=timestamp,
            )

    def _start_stop_round(
        self,
        conn: Connection,
        *,
        token: int,
        actor: str,
        reason: str,
        new_state: bool = False,
        enroll_services: bool = True,
        link_audit: bool = True,
    ) -> ControlSnapshot:
        now = _utc_now()
        values = {
            "status": "STOPPING",
            "fencing_token": token,
            "updated_at": now,
            "actor": actor,
            "reason": reason,
        }
        if new_state:
            conn.execute(insert(control_state).values(singleton_id=self._SINGLETON_ID, **values))
        else:
            conn.execute(
                update(control_state)
                .where(control_state.c.singleton_id == self._SINGLETON_ID)
                .values(**values)
            )
        if enroll_services:
            conn.execute(
                insert(service_stop_ack),
                [
                    {
                        "fencing_token": token,
                        "service_id": item,
                        "status": "PENDING",
                        "updated_at": now,
                    }
                    for item in self._services
                ],
            )
        self._append_audit(
            conn,
            operation="STOP_REQUEST",
            fencing_token=token,
            actor=actor,
            reason=reason,
            created_at=now,
            link=link_audit,
        )
        return self._require_state(conn)

    def stop(
        self, *, actor: str, reason: str, _authority: object | None = None, precondition=None
    ) -> ControlSnapshot:
        """Persist STOPPING even if the caller cannot prove the service manifest."""
        self._require_writer(_authority)
        self._validate_actor_reason(actor, reason)
        with self.engine.begin() as conn:
            if precondition is not None:
                # SQLite must serialize an interactive version check with the stop fence.
                if conn.dialect.name == "sqlite":
                    conn.exec_driver_sql("BEGIN IMMEDIATE")
                precondition(conn)
            state = self._require_state(conn)
            token = min(state.fencing_token + 1, _MAX_FENCE)
            # At fence exhaustion STOP still closes the gate; this round cannot be
            # acknowledged or recovered. Never reuse an existing receipt set.
            enroll = token < _MAX_FENCE and self._read_manifest(conn) == self._services
            return self._start_stop_round(
                conn,
                token=token,
                actor=actor.strip(),
                reason=reason.strip(),
                enroll_services=enroll,
                link_audit=self._state_audit_valid(conn, state),
            )

    def pending_stop_services(self) -> tuple[str, ...]:
        """Read pending services for the current stopped/stopping round, if any."""
        with self.engine.connect() as conn:
            state = self._require_state(conn)
            self._require_manifest(conn)
            if state.status == "RUNNING":
                self._require_run_evidence(conn, state.fencing_token)
                return ()
            if state.status == "RECOVERING":
                self._released(conn, state.fencing_token)
                return ()
            return self._pending(conn, state.fencing_token)

    def acknowledge_stopped(
        self, *, service_id: str, fencing_token: int, _authority: object | None = None
    ) -> ControlSnapshot:
        """Accept a receipt only from trusted in-process callers; not a public API."""
        self._require_writer(_authority)
        if not self._is_service_id(service_id) or service_id not in self._services:
            raise InvalidStopAcknowledgement("unknown required service")
        if not self._is_fence(fencing_token) or fencing_token == _MAX_FENCE:
            raise InvalidStopAcknowledgement("invalid stop fencing token")
        with self.engine.begin() as conn:
            state = self._require_state(conn)
            self._require_manifest(conn)
            if state.status == "RUNNING" or state.fencing_token != fencing_token:
                raise InvalidStopAcknowledgement("no matching current stop round")
            pending = self._pending(conn, fencing_token)
            if bool(pending) != (state.status == "STOPPING"):
                raise SafetyControlUnavailable("stop status disagrees with its confirmations")
            if not self._state_audit_valid(conn, state):
                raise AuditIntegrityError("audit chain must be valid before acknowledging stop")
            if service_id not in pending:
                return state

            now = _utc_now()
            conn.execute(
                update(service_stop_ack)
                .where(
                    service_stop_ack.c.fencing_token == fencing_token,
                    service_stop_ack.c.service_id == service_id,
                )
                .values(status="STOPPED", updated_at=now)
            )
            self._append_audit(
                conn,
                operation="STOP_ACK",
                fencing_token=fencing_token,
                actor=service_id,
                reason="required service confirmed stopped",
                created_at=now,
            )
            if len(pending) == 1:
                conn.execute(
                    update(control_state)
                    .where(control_state.c.singleton_id == self._SINGLETON_ID)
                    .values(status="STOPPED", updated_at=now)
                )
                self._append_audit(
                    conn,
                    operation="STOP_COMPLETE",
                    fencing_token=fencing_token,
                    actor=service_id,
                    reason=_STOP_TIME_PREFIX + now.isoformat(timespec="microseconds"),
                    created_at=now,
                )
            return self._require_state(conn)

    def recover(
        self,
        *,
        actor: str,
        reason: str,
        human_confirmed: bool = False,
        _authority: object | None = None,
    ) -> ControlSnapshot:
        """Trusted local PoC primitive, deliberately not an application entry point."""
        self._require_writer(_authority)
        return self._recover(
            actor=actor,
            reason=reason,
            human_confirmed=human_confirmed,
            proof=None,
            _authority=_authority,
        )

    def recover_with_evidence(
        self,
        *,
        actor: str,
        reason: str,
        human_confirmed: bool,
        proof: RecoveryEvidence,
        _authority: object | None = None,
    ) -> ControlSnapshot:
        """Trusted application path; verify its host's proof under the state lock."""
        self._require_writer(_authority)
        if not isinstance(proof, RecoveryEvidence):
            raise InvalidRecovery("independent recovery evidence is required")
        return self._recover(
            actor=actor,
            reason=reason,
            human_confirmed=human_confirmed,
            proof=proof,
            _authority=_authority,
        )

    def _recover(
        self,
        *,
        actor: str,
        reason: str,
        human_confirmed: bool,
        proof: RecoveryEvidence | None,
        _authority: object | None,
    ) -> ControlSnapshot:
        # Every phase commits on its own, so a crash can never leave an unproven
        # RUNNING state: the durable outcome is STOPPED or RECOVERING, both closed.
        state = self.begin_recovery(
            actor=actor,
            reason=reason,
            human_confirmed=human_confirmed,
            proof=proof,
            _authority=_authority,
        )
        for service_id in self.pending_release_services():
            self.confirm_released(
                service_id=service_id, fencing_token=state.fencing_token, _authority=_authority
            )
        return self.finalize_recovery(actor=actor, reason=reason, _authority=_authority)

    def begin_recovery(
        self,
        *,
        actor: str,
        reason: str,
        human_confirmed: bool,
        proof: RecoveryEvidence | None,
        _authority: object | None = None,
    ) -> ControlSnapshot:
        """Persist the RECOVERING phase; RUNNING still requires explicit releases."""
        self._require_writer(_authority)
        self._validate_actor_reason(actor, reason)
        if human_confirmed is not True:
            raise InvalidRecovery("explicit human confirmation is required")
        with self.engine.begin() as conn:
            state = self._require_state(conn)
            self._require_manifest(conn)
            if state.status == "RECOVERING":
                # Idempotent restart/resume: the durable phase carries the evidence.
                self._released(conn, state.fencing_token)
                if not self._state_audit_valid(conn, state):
                    raise AuditIntegrityError("recovering phase lacks valid audit evidence")
                return state
            if state.status != "STOPPED" or self._pending(conn, state.fencing_token):
                raise InvalidRecovery("all required services must confirm stop before recovery")
            if state.fencing_token >= _MAX_FENCE - 1:
                raise InvalidRecovery("control fence is exhausted")
            if not self._chain_valid(conn, expected_tail=(("STOP_COMPLETE",), state.fencing_token)):
                raise AuditIntegrityError("audit chain must prove stop completion before recovery")
            token = state.fencing_token + 1
            now = _utc_now()
            digest: str | None = None
            if proof is not None:
                try:
                    digest = verify_recovery_evidence(
                        proof,
                        expected_fence=state.fencing_token,
                        stopped_at=self._stop_completion_time(conn, state),
                        now=now,
                    )
                except InvalidRecoveryEvidence as exc:
                    raise InvalidRecovery(str(exc)) from exc
            # A stop can commit during verification on SQLite, whose SELECT
            # does not acquire a row lock. Never promote a superseded fence.
            changed = conn.execute(
                update(control_state)
                .where(
                    control_state.c.singleton_id == self._SINGLETON_ID,
                    control_state.c.status == "STOPPED",
                    control_state.c.fencing_token == state.fencing_token,
                )
                .values(
                    status="RECOVERING",
                    fencing_token=token,
                    updated_at=now,
                    actor=actor.strip(),
                    reason=reason.strip(),
                )
            )
            if changed.rowcount != 1:
                raise InvalidRecovery("a newer stop superseded the recovery proof")
            conn.execute(
                insert(service_release_ack),
                [
                    {
                        "fencing_token": token,
                        "service_id": item,
                        "status": "PENDING",
                        "updated_at": now,
                    }
                    for item in self._services
                ],
            )
            # The hash-chained reason binds this round to its exact evidence digest.
            self._append_audit(
                conn,
                operation="RECOVERY_CHECK",
                fencing_token=token,
                actor=actor.strip(),
                reason=(
                    f"independent evidence sha256:{digest}"
                    if digest is not None
                    else "no independent evidence: trusted local fixture"
                ),
                created_at=now,
            )
            return self._require_state(conn)

    def pending_release_services(self) -> tuple[str, ...]:
        """Read services still withheld while RECOVERING."""
        with self.engine.connect() as conn:
            state = self._require_state(conn)
            self._require_manifest(conn)
            if state.status != "RECOVERING":
                raise InvalidRecovery("no recovery in progress")
            return self._released(conn, state.fencing_token)

    def confirm_released(
        self, *, service_id: str, fencing_token: int, _authority: object | None = None
    ) -> ControlSnapshot:
        """Accept a release only from trusted in-process callers; not a public API."""
        self._require_writer(_authority)
        if not self._is_service_id(service_id) or service_id not in self._services:
            raise InvalidRecovery("unknown required service")
        if not self._is_fence(fencing_token):
            raise InvalidRecovery("invalid recovery fencing token")
        with self.engine.begin() as conn:
            state = self._require_state(conn)
            self._require_manifest(conn)
            if state.status != "RECOVERING" or state.fencing_token != fencing_token:
                raise InvalidRecovery("no matching current recovery round")
            if not self._state_audit_valid(conn, state):
                raise AuditIntegrityError("audit chain must be valid before releasing a service")
            pending = self._released(conn, fencing_token)
            if service_id not in pending:
                return state
            now = _utc_now()
            conn.execute(
                update(service_release_ack)
                .where(
                    service_release_ack.c.fencing_token == fencing_token,
                    service_release_ack.c.service_id == service_id,
                )
                .values(status="RELEASED", updated_at=now)
            )
            self._append_audit(
                conn,
                operation="RECOVER_RELEASE",
                fencing_token=fencing_token,
                actor=service_id,
                reason="required service confirmed release",
                created_at=now,
            )
            return self._require_state(conn)

    def finalize_recovery(
        self, *, actor: str, reason: str, _authority: object | None = None
    ) -> ControlSnapshot:
        """Promote RECOVERING to RUNNING only after every service released."""
        self._require_writer(_authority)
        self._validate_actor_reason(actor, reason)
        with self.engine.begin() as conn:
            state = self._require_state(conn)
            self._require_manifest(conn)
            if state.status == "RUNNING":
                raise InvalidRecovery("control is already running")
            if state.status != "RECOVERING":
                raise InvalidRecovery("no recovery in progress")
            if self._released(conn, state.fencing_token):
                raise InvalidRecovery("every required service must confirm release before running")
            if not self._state_audit_valid(conn, state):
                raise AuditIntegrityError("recovering phase lacks valid audit evidence")
            now = _utc_now()
            changed = conn.execute(
                update(control_state)
                .where(
                    control_state.c.singleton_id == self._SINGLETON_ID,
                    control_state.c.status == "RECOVERING",
                    control_state.c.fencing_token == state.fencing_token,
                )
                .values(
                    status="RUNNING",
                    fencing_token=state.fencing_token,
                    updated_at=now,
                    actor=actor.strip(),
                    reason=reason.strip(),
                )
            )
            if changed.rowcount != 1:
                raise InvalidRecovery("a newer stop superseded the recovery release")
            self._append_audit(
                conn,
                operation="RECOVER",
                fencing_token=state.fencing_token,
                actor=actor.strip(),
                reason=reason.strip(),
                created_at=now,
            )
            return self._require_state(conn)

    def abort_recovery(
        self, *, actor: str, reason: str, _authority: object | None = None
    ) -> ControlSnapshot:
        """Re-enter STOPPING: a failed recovery demands fresh confirmations."""
        self._require_writer(_authority)
        self._validate_actor_reason(actor, reason)
        with self.engine.connect() as conn:
            state = self._require_state(conn)
        if state.status != "RECOVERING":
            raise InvalidRecovery("no recovery in progress")
        return self.stop(
            actor=actor,
            reason=f"recovery aborted: {reason.strip()[:400]}",
            _authority=_authority,
        )

    @staticmethod
    def _stop_completion_time(conn: Connection, state: ControlSnapshot) -> datetime:
        # The caller has locked the control state and verified the current chain tail.
        reason = conn.execute(
            select(control_audit.c.reason)
            .join(audit_chain, audit_chain.c.audit_id == control_audit.c.audit_id)
            .order_by(audit_chain.c.sequence.desc())
            .limit(1)
            .with_for_update()
        ).scalar_one()
        if reason == _STOP_COMPLETE_REASON:
            stored_time = (
                state.updated_at.replace(tzinfo=UTC)
                if state.updated_at.tzinfo is None
                else state.updated_at
            )
            # Legacy MySQL rows have whole-second precision. The next second is
            # a conservative upper bound even if fractional seconds were truncated.
            if conn.dialect.name == "mysql":
                try:
                    return stored_time + timedelta(seconds=1)
                except OverflowError as exc:
                    raise InvalidRecovery("legacy stop completion time out of range") from exc
            return stored_time
        if not reason.startswith(_STOP_TIME_PREFIX):
            raise InvalidRecovery("precise stop completion time is missing")
        value = reason.removeprefix(_STOP_TIME_PREFIX)
        try:
            stopped_at = datetime.fromisoformat(value)
        except ValueError as exc:
            raise InvalidRecovery("invalid stop completion time") from exc
        if stopped_at.tzinfo is not UTC or stopped_at.isoformat(timespec="microseconds") != value:
            raise InvalidRecovery("invalid stop completion time")
        return stopped_at

    def assert_allowed(self, conn: Connection, fencing_token: int) -> None:
        """Lock authority in the effect transaction (trusted, non-autocommit engine)."""
        if conn.engine is not self.engine or not conn.in_transaction():
            raise SafetyControlError("safety check requires an active transaction on its authority")
        if not self._is_fence(fencing_token):
            raise OperationBlocked("invalid fencing token")
        try:
            state = self._require_state(conn)
            if state.status != "RUNNING" or fencing_token != state.fencing_token:
                raise OperationBlocked("control is stopped or fencing token is stale")
            self._require_manifest(conn)
            self._require_run_evidence(conn, state.fencing_token)
        except SQLAlchemyError as exc:
            raise SafetyControlUnavailable("authoritative safety control cannot be read") from exc
