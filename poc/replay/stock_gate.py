"""Fence a local nonblind stock replay with the task host's actual control state."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import URL, create_engine, select
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.pool import NullPool

from poc.replay.simulated_order_gate import ApprovalGatedSimulatedOrderJournal
from poc.replay.simulated_order_journal import (
    _ORDER_METADATA,
    SimulatedOrderJournal,
    SimulatedOrderUnavailable,
    _OrderEffects,
)
from poc.security.control import (
    AuditIntegrityError,
    SafetyControl,
    SafetyControlUnavailable,
    audit_chain,
    control_audit,
    operation_mode,
)


def _check_mode(source: Connection) -> None:
    """Bind the mode projection to the audit chain verified by assert_allowed."""
    current = source.execute(
        select(operation_mode).where(operation_mode.c.singleton_id == "global")
    ).one_or_none()
    if current is None:
        raise SafetyControlUnavailable("missing replay operation mode")
    changes = (
        source.execute(
            select(control_audit.c.reason)
            .join(audit_chain, control_audit.c.audit_id == audit_chain.c.audit_id)
            .where(control_audit.c.operation == "MODE_CHANGE")
            .order_by(audit_chain.c.sequence)
        )
        .scalars()
        .all()
    )
    if (
        current.revision != len(changes)
        or (not changes and (current.mode, current.scope) != ("AUTONOMOUS", "global"))
        or (changes and not changes[-1].startswith(f"{current.mode} scope={current.scope}: "))
    ):
        raise AuditIntegrityError("operation mode does not match control history")
    # No individual human approvals are supplied by the offline fixture.
    ApprovalGatedSimulatedOrderJournal.requires_approval(current.mode, None)


class StockGate:
    """Serialize control changes against the complete atomic result write."""

    def __init__(
        self,
        source_engine: Engine,
        replay_database: Path,
        *,
        mission_check: Callable[[Connection], None] | None = None,
    ) -> None:
        self._mission_check = mission_check
        self._control = SafetyControl(source_engine, services=("scheduler",))
        self._journal = SimulatedOrderJournal(self._control)
        self._source = Path(source_engine.url.database or "").resolve()
        self._result = Path(replay_database).resolve()
        self._separate()
        self._engine = create_engine(
            URL.create("sqlite", database=str(self._result)),
            poolclass=NullPool,
        )

    def _separate(self) -> None:
        if not self._source.is_file() or (
            self._result.exists() and self._result.samefile(self._source)
        ):
            raise ValueError("existing task database and separate replay database required")

    def close(self) -> None:
        self._engine.dispose()

    def fence(self) -> int:
        self._separate()
        return self._control.snapshot().fencing_token

    @contextmanager
    def transaction(self, fencing_token: int) -> Iterator[_OrderEffects]:
        """Yield one result transaction. The caller must never commit it directly."""
        self._separate()
        with self._control.engine.connect() as source:
            driver = source.connection.driver_connection
            if driver.in_transaction:
                raise SimulatedOrderUnavailable("unexpected open authority transaction")
            source.begin()
            if driver.in_transaction:
                # A begin hook may have issued a deferred BEGIN. Replace this
                # empty transaction before reading anything, even in WAL mode.
                driver.rollback()
            source.exec_driver_sql("BEGIN IMMEDIATE")
            self._control.assert_allowed(source, fencing_token)
            _check_mode(source)
            # The mission pause path serializes on this same physical lock.
            if self._mission_check is not None:
                self._mission_check(source)
            # Always commit (or roll back) the result before releasing the source
            # lock. The authority is never initialized, mutated or resumed here.
            with self._engine.begin() as result:
                result.exec_driver_sql("PRAGMA foreign_keys=ON")
                result.exec_driver_sql("BEGIN IMMEDIATE")
                _ORDER_METADATA.create_all(result)
                tx = self._journal._effects(source, result, fencing_token)
                yield tx
                # Wall and dispatch deadlines can expire during an otherwise
                # authorized write. Raise inside the result transaction.
                if self._mission_check is not None:
                    self._mission_check(source)
                if not driver.in_transaction or not tx.conn.in_transaction:
                    raise SimulatedOrderUnavailable("stock replay transaction ended early")
