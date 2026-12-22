"""Append-only registration of synthetic experiment intent and outcomes, not an executor."""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from hashlib import sha256
from pathlib import Path

from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.data.synthetic_snapshot_store import SyntheticSnapshotStore
from poc.research.trial_ledger import TrialLedger

__all__ = [
    "AttemptOutcome",
    "AttemptRecord",
    "CandidateManifest",
    "FrozenProtocol",
    "OutcomeKind",
    "RegistrationConflict",
    "StopReason",
    "SyntheticExperimentRegister",
    "TrialLedger",
]


class RegistrationConflict(ValueError):
    """An existing identifier cannot be reused for different content."""


def _identifier(value: str) -> None:
    if re.fullmatch(r"SYNTH-[A-Z0-9-]{1,48}", value) is None:
        raise ValueError("synthetic registration ID required")


def _digest(value: str) -> None:
    if re.fullmatch(r"[a-f0-9]{64}", value) is None:
        raise ValueError("SHA-256 content reference required")


def _timestamp(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("timezone-aware registration time required")
    return value.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class FrozenProtocol:
    protocol_id: str
    frozen_at: datetime
    hypothesis_ref: str
    evaluation_ref: str
    strategy_ref: str
    parameters_ref: str
    snapshot_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        _identifier(self.protocol_id)
        object.__setattr__(self, "frozen_at", _timestamp(self.frozen_at))
        snapshots = tuple(sorted(self.snapshot_ids))
        if not snapshots or len(snapshots) != len(set(snapshots)):
            raise ValueError("a nonempty set of distinct input snapshots is required")
        for ref in (
            self.hypothesis_ref,
            self.evaluation_ref,
            self.strategy_ref,
            self.parameters_ref,
            *snapshots,
        ):
            _digest(ref)
        object.__setattr__(self, "snapshot_ids", snapshots)

    def _manifest(self) -> str:
        return json.dumps(
            [
                self.hypothesis_ref,
                self.evaluation_ref,
                self.strategy_ref,
                self.parameters_ref,
                self.snapshot_ids,
            ],
            separators=(",", ":"),
        )


@dataclass(frozen=True, slots=True)
class CandidateManifest:
    candidate_id: str
    protocol_id: str
    strategy_id: str
    artifact_version: int
    hypothesis_ref: str
    search_scope_digest: str
    artifact_digest: str
    parameters_digest: str
    costs_ref: str
    costs_digest: str
    train_data_digest: str
    benchmark_ref: str
    engine_ref: str
    compiler_version: str
    tests_digest: str
    sealed_at: datetime

    def __post_init__(self) -> None:
        if re.fullmatch(r"CAND-[A-Z0-9-]{1,48}", self.candidate_id) is None:
            raise ValueError("candidate ID required")
        _identifier(self.protocol_id)
        if not isinstance(self.strategy_id, str) or not self.strategy_id.strip():
            raise ValueError("strategy ID required")
        if type(self.artifact_version) is not int or self.artifact_version <= 0:
            raise ValueError("positive artifact version required")
        for ref in (
            self.hypothesis_ref,
            self.search_scope_digest,
            self.artifact_digest,
            self.parameters_digest,
            self.costs_digest,
            self.train_data_digest,
            self.tests_digest,
        ):
            _digest(ref)
        for ref in (self.costs_ref, self.benchmark_ref, self.engine_ref, self.compiler_version):
            if not isinstance(ref, str) or not ref.strip() or len(ref) > 256:
                raise ValueError("candidate reference required")
        object.__setattr__(self, "sealed_at", _timestamp(self.sealed_at))

    def _manifest(self) -> str:
        return json.dumps(
            [
                self.strategy_id,
                self.artifact_version,
                self.hypothesis_ref,
                self.search_scope_digest,
                self.artifact_digest,
                self.parameters_digest,
                self.costs_ref,
                self.costs_digest,
                self.train_data_digest,
                self.benchmark_ref,
                self.engine_ref,
                self.compiler_version,
                self.tests_digest,
            ],
            separators=(",", ":"),
            ensure_ascii=True,
        )


class OutcomeKind(StrEnum):
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class StopReason(StrEnum):
    FIXTURE_ERROR = "FIXTURE_ERROR"
    RECONCILIATION_MISMATCH = "RECONCILIATION_MISMATCH"
    INVALID_INPUT = "INVALID_INPUT"
    RESOURCE_LIMIT = "RESOURCE_LIMIT"
    CANCEL_REQUESTED = "CANCEL_REQUESTED"


@dataclass(frozen=True, slots=True)
class AttemptOutcome:
    finished_at: datetime
    kind: OutcomeKind
    detail: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "finished_at", _timestamp(self.finished_at))
        kind = OutcomeKind(self.kind)
        object.__setattr__(self, "kind", kind)
        if kind is OutcomeKind.COMPLETED:
            _digest(self.detail)
        else:
            StopReason(self.detail)


@dataclass(frozen=True, slots=True)
class AttemptRecord:
    attempt_id: str
    protocol: FrozenProtocol
    started_at: datetime
    outcome: AttemptOutcome | None


class SyntheticExperimentRegister:
    """Local SQLite ledger co-located with snapshots; no trust in external artifacts implied."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._snapshots = SyntheticSnapshotStore(path)
        with closing(self._connect()) as conn, conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS synthetic_protocols (
                    id TEXT PRIMARY KEY NOT NULL,
                    frozen_at TEXT NOT NULL,
                    manifest TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS synthetic_attempts (
                    id TEXT PRIMARY KEY NOT NULL,
                    protocol_id TEXT NOT NULL REFERENCES synthetic_protocols(id),
                    started_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS synthetic_attempt_protocol
                    ON synthetic_attempts (protocol_id, started_at, id);
                CREATE TABLE IF NOT EXISTS synthetic_attempt_outcomes (
                    attempt_id TEXT PRIMARY KEY NOT NULL REFERENCES synthetic_attempts(id),
                    finished_at TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    detail TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS synthetic_attempt_inputs (
                    attempt_id TEXT PRIMARY KEY NOT NULL REFERENCES synthetic_attempts(id),
                    digest TEXT NOT NULL,
                    payload BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS synthetic_attempt_results (
                    attempt_id TEXT PRIMARY KEY NOT NULL REFERENCES synthetic_attempt_outcomes(attempt_id),
                    digest TEXT NOT NULL,
                    payload BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS synthetic_failure_diagnostics (
                    attempt_id TEXT PRIMARY KEY NOT NULL REFERENCES synthetic_attempt_outcomes(attempt_id),
                    digest TEXT NOT NULL REFERENCES synthetic_experiment_evidence(digest)
                );
                CREATE TABLE IF NOT EXISTS synthetic_experiment_evidence (
                    digest TEXT PRIMARY KEY NOT NULL,
                    payload BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS synthetic_candidates (
                    id TEXT PRIMARY KEY NOT NULL,
                    protocol_id TEXT NOT NULL REFERENCES synthetic_protocols(id),
                    sealed_at TEXT NOT NULL,
                    manifest TEXT NOT NULL
                );
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._path)
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    @contextmanager
    def _transaction(self, connection: sqlite3.Connection | None):
        if connection is None:
            with closing(self._connect()) as conn, conn:
                yield conn
            return
        main = connection.execute(
            "SELECT file FROM pragma_database_list WHERE name='main'"
        ).fetchone()
        if (
            not connection.in_transaction
            or not main
            or not main[0]
            or not self._path.samefile(main[0])
        ):
            raise ValueError("experiment write requires the active register transaction")
        yield connection

    def freeze(self, protocol: FrozenProtocol, *, parameters: bytes | None = None) -> None:
        for snapshot_id in protocol.snapshot_ids:
            self._snapshots.get(snapshot_id).read(decision_time=protocol.frozen_at)
        self._freeze(protocol, parameters=parameters)

    def freeze_ohlcv(
        self,
        protocol: FrozenProtocol,
        *,
        parameters: bytes,
        store: FrozenOHLCVStore,
        connection: sqlite3.Connection,
    ) -> None:
        """Register verified OHLCV in the host's existing safety/journal transaction."""
        for snapshot_id in protocol.snapshot_ids:
            store.get(snapshot_id, decision_time=protocol.frozen_at)
        self._freeze(protocol, parameters=parameters, connection=connection)

    def _freeze(
        self,
        protocol: FrozenProtocol,
        *,
        parameters: bytes | None,
        connection: sqlite3.Connection | None = None,
    ) -> None:
        row = (protocol.frozen_at.isoformat(timespec="microseconds"), protocol._manifest())
        with self._transaction(connection) as conn:
            if parameters is not None:
                self._store_evidence(conn, protocol.parameters_ref, parameters)
            self._append(
                conn,
                "INSERT INTO synthetic_protocols (id, frozen_at, manifest) VALUES (?, ?, ?) "
                "ON CONFLICT (id) DO NOTHING",
                "SELECT frozen_at, manifest FROM synthetic_protocols WHERE id = ?",
                protocol.protocol_id,
                row,
            )

    def seal_candidate(self, candidate: CandidateManifest) -> bool:
        """Append an immutable candidate binding; identical re-seal is idempotent."""
        with self._transaction(None) as conn:
            protocol = self._protocol(conn, candidate.protocol_id)
            if candidate.sealed_at < protocol.frozen_at:
                raise ValueError("candidate precedes frozen protocol")
            return self._append(
                conn,
                "INSERT INTO synthetic_candidates (id, protocol_id, sealed_at, manifest) "
                "VALUES (?, ?, ?, ?) ON CONFLICT (id) DO NOTHING",
                "SELECT protocol_id, sealed_at, manifest FROM synthetic_candidates WHERE id = ?",
                candidate.candidate_id,
                (
                    candidate.protocol_id,
                    candidate.sealed_at.isoformat(timespec="microseconds"),
                    candidate._manifest(),
                ),
            )

    def load_candidate(self, candidate_id: str) -> CandidateManifest:
        if re.fullmatch(r"CAND-[A-Z0-9-]{1,48}", candidate_id) is None:
            raise ValueError("candidate ID required")
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT protocol_id, sealed_at, manifest FROM synthetic_candidates WHERE id = ?",
                (candidate_id,),
            ).fetchone()
        if row is None:
            raise KeyError(candidate_id)
        (
            strategy_id,
            artifact_version,
            hypothesis_ref,
            search_scope_digest,
            artifact_digest,
            parameters_digest,
            costs_ref,
            costs_digest,
            train_data_digest,
            benchmark_ref,
            engine_ref,
            compiler_version,
            tests_digest,
        ) = json.loads(row[2])
        return CandidateManifest(
            candidate_id,
            row[0],
            strategy_id,
            artifact_version,
            hypothesis_ref,
            search_scope_digest,
            artifact_digest,
            parameters_digest,
            costs_ref,
            costs_digest,
            train_data_digest,
            benchmark_ref,
            engine_ref,
            compiler_version,
            tests_digest,
            datetime.fromisoformat(row[1]),
        )

    def verify_candidate(self, candidate: CandidateManifest) -> None:
        stored = self.load_candidate(candidate.candidate_id)
        if stored != candidate:
            raise RegistrationConflict("existing candidate differs")

    def start(self, attempt_id: str, protocol_id: str, *, started_at: datetime) -> None:
        self.claim_start(attempt_id, protocol_id, started_at=started_at)

    def claim_start(
        self,
        attempt_id: str,
        protocol_id: str,
        *,
        started_at: datetime,
        inputs: bytes | None = None,
        connection: sqlite3.Connection | None = None,
    ) -> bool:
        """Allow execution only for the transaction that creates the attempt."""
        _identifier(attempt_id)
        _identifier(protocol_id)
        started = _timestamp(started_at)
        if inputs is not None and type(inputs) is not bytes:
            raise ValueError("attempt inputs must be bytes")
        with self._transaction(connection) as conn:
            protocol = self._protocol(conn, protocol_id)
            if started < protocol.frozen_at:
                raise ValueError("attempt precedes frozen protocol")
            inserted = self._append(
                conn,
                "INSERT INTO synthetic_attempts (id, protocol_id, started_at) VALUES (?, ?, ?) "
                "ON CONFLICT (id) DO NOTHING",
                "SELECT protocol_id, started_at FROM synthetic_attempts WHERE id = ?",
                attempt_id,
                (protocol_id, started.isoformat(timespec="microseconds")),
            )
            if inputs is not None:
                digest = sha256(inputs).hexdigest()
                existing = conn.execute(
                    "SELECT digest, payload FROM synthetic_attempt_inputs WHERE attempt_id = ?",
                    (attempt_id,),
                ).fetchone()
                if existing is None:
                    if not inserted:
                        raise ValueError("existing attempt has no frozen inputs")
                    self._append(
                        conn,
                        "INSERT INTO synthetic_attempt_inputs (attempt_id, digest, payload) "
                        "VALUES (?, ?, ?) ON CONFLICT (attempt_id) DO NOTHING",
                        "SELECT digest, payload FROM synthetic_attempt_inputs "
                        "WHERE attempt_id = ?",
                        attempt_id,
                        (digest, inputs),
                    )
                elif existing != (digest, inputs):
                    raise RegistrationConflict("existing attempt inputs differ")
            return inserted

    def finish(
        self,
        attempt_id: str,
        outcome: AttemptOutcome,
        *,
        evidence: bytes | None = None,
        diagnostic: bytes | None = None,
        result: bytes | None = None,
        connection: sqlite3.Connection | None = None,
    ) -> None:
        _identifier(attempt_id)
        if diagnostic is not None:
            if type(diagnostic) is not bytes:
                raise ValueError("failure diagnostic must be bytes")
            if outcome.kind is not OutcomeKind.FAILED:
                raise ValueError("diagnostic requires a failed outcome")
        if result is not None:
            if type(result) is not bytes:
                raise ValueError("attempt result must be bytes")
            if outcome.kind is not OutcomeKind.COMPLETED:
                raise ValueError("attempt result requires a completed outcome")
        with self._transaction(connection) as conn:
            row = conn.execute(
                "SELECT started_at FROM synthetic_attempts WHERE id = ?", (attempt_id,)
            ).fetchone()
            if row is None:
                raise KeyError(attempt_id)
            if outcome.finished_at < datetime.fromisoformat(row[0]):
                raise ValueError("outcome precedes attempt start")
            existing = conn.execute(
                "SELECT o.attempt_id, d.digest, r.digest FROM synthetic_attempt_outcomes o "
                "LEFT JOIN synthetic_failure_diagnostics d ON d.attempt_id = o.attempt_id "
                "LEFT JOIN synthetic_attempt_results r ON r.attempt_id = o.attempt_id "
                "WHERE o.attempt_id = ?",
                (attempt_id,),
            ).fetchone()
            diagnostic_digest = sha256(diagnostic).hexdigest() if diagnostic is not None else None
            result_digest = sha256(result).hexdigest() if result is not None else None
            if existing is not None and existing[1] != diagnostic_digest:
                raise RegistrationConflict("existing failure diagnostic differs")
            if existing is not None and existing[2] != result_digest:
                raise RegistrationConflict("existing attempt result differs")
            if evidence is not None:
                if outcome.kind is not OutcomeKind.COMPLETED:
                    raise ValueError("result evidence requires a completed outcome")
                self._store_evidence(conn, outcome.detail, evidence)
            self._append(
                conn,
                "INSERT INTO synthetic_attempt_outcomes (attempt_id, finished_at, kind, detail) "
                "VALUES (?, ?, ?, ?) ON CONFLICT (attempt_id) DO NOTHING",
                "SELECT finished_at, kind, detail FROM synthetic_attempt_outcomes "
                "WHERE attempt_id = ?",
                attempt_id,
                (
                    outcome.finished_at.isoformat(timespec="microseconds"),
                    outcome.kind.value,
                    outcome.detail,
                ),
            )

            if diagnostic is not None:
                self._store_evidence(conn, diagnostic_digest, diagnostic)
                self._append(
                    conn,
                    "INSERT INTO synthetic_failure_diagnostics (attempt_id, digest) VALUES (?, ?) "
                    "ON CONFLICT (attempt_id) DO NOTHING",
                    "SELECT digest FROM synthetic_failure_diagnostics WHERE attempt_id = ?",
                    attempt_id,
                    (diagnostic_digest,),
                )
            if result is not None:
                self._append(
                    conn,
                    "INSERT INTO synthetic_attempt_results (attempt_id, digest, payload) "
                    "VALUES (?, ?, ?) ON CONFLICT (attempt_id) DO NOTHING",
                    "SELECT digest, payload FROM synthetic_attempt_results WHERE attempt_id = ?",
                    attempt_id,
                    (result_digest, result),
                )

    def failure_diagnostic(self, attempt_id: str) -> bytes:
        _identifier(attempt_id)
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT d.digest FROM synthetic_failure_diagnostics d "
                "JOIN synthetic_attempt_outcomes o ON o.attempt_id = d.attempt_id "
                "WHERE d.attempt_id = ? AND o.kind = ?",
                (attempt_id, OutcomeKind.FAILED),
            ).fetchone()
        if row is None:
            raise KeyError(attempt_id)
        return self.evidence(row[0])

    def attempt_input(self, attempt_id: str) -> bytes:
        _identifier(attempt_id)
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT digest, payload FROM synthetic_attempt_inputs WHERE attempt_id = ?",
                (attempt_id,),
            ).fetchone()
        if row is None:
            raise KeyError(attempt_id)
        digest, payload = row
        _digest(digest)
        if type(payload) is not bytes or sha256(payload).hexdigest() != digest:
            raise ValueError("invalid synthetic attempt input")
        return payload

    def attempt_result(self, attempt_id: str) -> bytes:
        _identifier(attempt_id)
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT digest, payload FROM synthetic_attempt_results WHERE attempt_id = ?",
                (attempt_id,),
            ).fetchone()
        if row is None:
            raise KeyError(attempt_id)
        digest, payload = row
        _digest(digest)
        if type(payload) is not bytes or sha256(payload).hexdigest() != digest:
            raise ValueError("invalid synthetic attempt result")
        return payload

    def evidence(self, digest: str) -> bytes:
        _digest(digest)
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT payload FROM synthetic_experiment_evidence WHERE digest = ?", (digest,)
            ).fetchone()
        if row is None:
            raise KeyError(digest)
        self._verify_evidence(digest, row[0])
        return row[0]

    @staticmethod
    def _verify_evidence(digest: str, payload: bytes) -> None:
        if (
            type(payload) is not bytes
            or len(payload) > 2**20
            or sha256(payload).hexdigest() != digest
        ):
            raise ValueError("invalid synthetic experiment evidence")

    @classmethod
    def _store_evidence(cls, conn: sqlite3.Connection, digest: str, payload: bytes) -> None:
        cls._verify_evidence(digest, payload)
        cls._append(
            conn,
            "INSERT INTO synthetic_experiment_evidence (digest, payload) VALUES (?, ?) "
            "ON CONFLICT (digest) DO NOTHING",
            "SELECT payload FROM synthetic_experiment_evidence WHERE digest = ?",
            digest,
            (payload,),
        )

    def protocol(self, protocol_id: str) -> FrozenProtocol:
        _identifier(protocol_id)
        with closing(self._connect()) as conn:
            return self._protocol(conn, protocol_id)

    def protocol_ids(self) -> tuple[str, ...]:
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT id FROM synthetic_protocols ORDER BY id").fetchall()
        return tuple(row[0] for row in rows)

    def attempts(self, protocol_id: str) -> tuple[AttemptRecord, ...]:
        _identifier(protocol_id)
        with closing(self._connect()) as conn:
            protocol = self._protocol(conn, protocol_id)
            rows = conn.execute(
                "SELECT a.id, a.started_at, o.finished_at, o.kind, o.detail "
                "FROM synthetic_attempts a LEFT JOIN synthetic_attempt_outcomes o "
                "ON o.attempt_id = a.id WHERE a.protocol_id = ? ORDER BY a.started_at, a.id",
                (protocol_id,),
            ).fetchall()
        return tuple(
            AttemptRecord(
                attempt_id,
                protocol,
                datetime.fromisoformat(started),
                AttemptOutcome(datetime.fromisoformat(finished), OutcomeKind(kind), detail)
                if finished is not None
                else None,
            )
            for attempt_id, started, finished, kind, detail in rows
        )

    @staticmethod
    def _append(
        conn: sqlite3.Connection,
        insert: str,
        select: str,
        key: str,
        payload: tuple[str | bytes, ...],
    ) -> bool:
        inserted = conn.execute(insert, (key, *payload)).rowcount == 1
        if conn.execute(select, (key,)).fetchone() != payload:
            raise RegistrationConflict("existing registration differs")
        return inserted

    @staticmethod
    def _protocol(conn: sqlite3.Connection, protocol_id: str) -> FrozenProtocol:
        row = conn.execute(
            "SELECT frozen_at, manifest FROM synthetic_protocols WHERE id = ?", (protocol_id,)
        ).fetchone()
        if row is None:
            raise KeyError(protocol_id)
        hypothesis, evaluation, strategy, parameters, snapshots = json.loads(row[1])
        return FrozenProtocol(
            protocol_id,
            datetime.fromisoformat(row[0]),
            hypothesis,
            evaluation,
            strategy,
            parameters,
            tuple(snapshots),
        )
