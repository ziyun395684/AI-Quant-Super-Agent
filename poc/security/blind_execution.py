"""One-shot synthetic blind execution ledger and controlled result boundary.

The ledger is host-side control data. The blind worker receives only a frozen
candidate and a read-only blind-set reference; it never receives this database.
"""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from itertools import pairwise
from pathlib import Path

from poc.security.synthetic_blind_exposure import (
    ExposureKind,
    SyntheticBlindExposure,
    SyntheticBlindWindow,
)

_ID = re.compile(r"SYNTH-[A-Z0-9-]{1,48}")
_HEX = re.compile(r"[0-9a-f]{64}")
_AUTH = re.compile(r"[0-9a-f]{32}")
_SYMBOL = re.compile(r"[A-Z0-9_]{1,20}")

FAILURE_CATEGORIES = (
    "CODE_REJECTED",
    "EVAL_REJECTED",
    "DATA_REJECTED",
    "OUTPUT_REJECTED",
    "EXECUTION_FAILED",
    "RESOURCE_LIMIT",
    "TIMEOUT",
)
RESULT_STATUSES = ("COMPLETED", "NOT_EVALUATED")
RESULT_OUTCOMES = ("SUPPORTED_ON_FIXTURE", "FALSIFIED_ON_FIXTURE")
RESULT_KEYS = frozenset(
    {"schema", "attempt_id", "status", "outcome", "failure_category", "evidence_digest"}
)
RUN_KEYS = frozenset(
    {
        "schema",
        "attempt_id",
        "authorization_id",
        "blind_set_id",
        "protocol_id",
        "candidate_id",
        "submission_digest",
        "blind_set_sha256",
        "code_sha256",
        "parameters_sha256",
    }
)
BLIND_SET_KEYS = frozenset({"schema", "blind_set_id", "protocol_id", "symbol", "sessions", "refs"})


class BlindExecutionRejected(ValueError):
    """The blind set, window, authorization, or attempt is already consumed."""


class BlindResultRejected(ValueError):
    """The worker result is not in the controlled disclosure schema."""


def _require_id(value: object, label: str) -> None:
    if type(value) is not str or _ID.fullmatch(value) is None:
        raise ValueError(f"invalid synthetic {label} identifier")


def _require_hex(value: object) -> None:
    if type(value) is not str or _HEX.fullmatch(value) is None:
        raise ValueError("expected a SHA-256 content ID")


def blind_scope_digest(
    window: SyntheticBlindWindow,
    *,
    symbol: str,
    sessions: tuple[datetime, ...],
    refs: tuple[str, ...],
) -> str:
    """Hash the blind data scope, independent of lineage or protocol labels."""
    if type(window) is not SyntheticBlindWindow:
        raise ValueError("typed synthetic window required")
    if type(symbol) is not str or _SYMBOL.fullmatch(symbol) is None:
        raise ValueError("invalid synthetic symbol")
    if not 3 <= len(sessions) <= 60 or len(refs) != len(sessions):
        raise ValueError("invalid blind session scope")
    if any(type(item) is not datetime or item.utcoffset() is None for item in sessions):
        raise ValueError("timezone-aware sessions required")
    if any(a >= b for a, b in pairwise(sessions)):
        raise ValueError("strictly increasing sessions required")
    if any(type(ref) is not str or _HEX.fullmatch(ref) is None for ref in refs):
        raise ValueError("invalid blind snapshot reference")
    payload = {
        "schema": 1,
        "series_id": window.series_id,
        "start": window.start.isoformat(),
        "stop": window.stop.isoformat(),
        "symbol": symbol,
        "sessions": [item.astimezone(UTC).isoformat() for item in sessions],
        "refs": list(refs),
    }
    return sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class BlindSet:
    blind_set_id: str
    lineage_id: str
    protocol_id: str
    window: SyntheticBlindWindow
    sha256: str
    symbol: str
    sessions: tuple[datetime, ...]
    refs: tuple[str, ...]

    def __post_init__(self):
        for value, label in (
            (self.blind_set_id, "blind set"),
            (self.lineage_id, "lineage"),
            (self.protocol_id, "protocol"),
        ):
            _require_id(value, label)
        if type(self.window) is not SyntheticBlindWindow:
            raise ValueError("typed synthetic window required")
        _require_hex(self.sha256)
        if type(self.symbol) is not str or _SYMBOL.fullmatch(self.symbol) is None:
            raise ValueError("invalid synthetic symbol")
        sessions = tuple(self.sessions)
        refs = tuple(self.refs)
        if not 3 <= len(sessions) <= 60 or len(refs) != len(sessions):
            raise ValueError("invalid blind session scope")
        if any(type(item) is not datetime or item.utcoffset() is None for item in sessions):
            raise ValueError("timezone-aware sessions required")
        if any(a >= b for a, b in pairwise(sessions)):
            raise ValueError("strictly increasing sessions required")
        if any(type(ref) is not str or _HEX.fullmatch(ref) is None for ref in refs):
            raise ValueError("invalid blind snapshot reference")
        object.__setattr__(self, "sessions", tuple(item.astimezone(UTC) for item in sessions))
        object.__setattr__(self, "refs", refs)

    @property
    def scope_digest(self) -> str:
        return blind_scope_digest(
            self.window, symbol=self.symbol, sessions=self.sessions, refs=self.refs
        )


@dataclass(frozen=True, slots=True)
class BlindAuthorization:
    attempt_id: str
    authorization_id: str
    blind_set_id: str
    lineage_id: str
    protocol_id: str
    candidate_id: str
    submission_digest: str
    blind_set_sha256: str
    scope_digest: str
    window: SyntheticBlindWindow

    def __post_init__(self) -> None:
        for value, label in (
            (self.attempt_id, "attempt"),
            (self.blind_set_id, "blind set"),
            (self.lineage_id, "lineage"),
            (self.protocol_id, "protocol"),
            (self.candidate_id, "candidate"),
        ):
            _require_id(value, label)
        if type(self.authorization_id) is not str or _AUTH.fullmatch(self.authorization_id) is None:
            raise ValueError("invalid blind authorization")
        for value in (self.submission_digest, self.blind_set_sha256, self.scope_digest):
            _require_hex(value)
        if type(self.window) is not SyntheticBlindWindow:
            raise ValueError("typed synthetic window required")


def write_blind_set(
    database: Path,
    *,
    blind_set_id: str,
    protocol_id: str,
    symbol: str,
    sessions: tuple[datetime, ...],
    refs: tuple[str, ...],
) -> None:
    """Write the read-only blind data manifest consumed by the fixed worker."""
    _require_id(blind_set_id, "blind set")
    _require_id(protocol_id, "protocol")
    if type(symbol) is not str or _SYMBOL.fullmatch(symbol) is None:
        raise ValueError("invalid synthetic symbol")
    if not 3 <= len(sessions) <= 60 or len(refs) != len(sessions):
        raise ValueError("invalid blind session scope")
    if any(type(item) is not datetime or item.utcoffset() is None for item in sessions):
        raise ValueError("timezone-aware sessions required")
    if any(a >= b for a, b in pairwise(sessions)):
        raise ValueError("strictly increasing sessions required")
    if any(type(ref) is not str or _HEX.fullmatch(ref) is None for ref in refs):
        raise ValueError("invalid blind snapshot reference")
    manifest = json.dumps(
        {
            "schema": 1,
            "blind_set_id": blind_set_id,
            "protocol_id": protocol_id,
            "symbol": symbol,
            "sessions": [item.astimezone(UTC).isoformat() for item in sessions],
            "refs": list(refs),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("ascii")
    with closing(sqlite3.connect(database)) as conn, conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS blind_set ("
            "blind_set_id TEXT PRIMARY KEY NOT NULL, manifest BLOB NOT NULL)"
        )
        conn.execute(
            "INSERT INTO blind_set (blind_set_id, manifest) VALUES (?, ?) "
            "ON CONFLICT (blind_set_id) DO NOTHING",
            (blind_set_id, manifest),
        )
        if conn.execute(
            "SELECT manifest FROM blind_set WHERE blind_set_id = ?", (blind_set_id,)
        ).fetchone() != (manifest,):
            raise BlindExecutionRejected("blind set manifest conflict")


@dataclass(frozen=True, slots=True)
class BlindResult:
    attempt_id: str
    status: str
    outcome: str | None
    failure_category: str | None
    evidence_digest: str


def _validate_result_values(
    attempt_id: object,
    status: object,
    outcome: object,
    failure_category: object,
    evidence_digest: object,
) -> None:
    _require_id(attempt_id, "attempt")
    if status not in RESULT_STATUSES:
        raise ValueError("invalid controlled result status")
    if status == "COMPLETED":
        if outcome not in RESULT_OUTCOMES or failure_category is not None:
            raise ValueError("completed result needs an allowed outcome and no failure category")
    elif outcome is not None or failure_category not in FAILURE_CATEGORIES:
        raise ValueError("unevaluated result needs a failure category and no outcome")
    _require_hex(evidence_digest)


def _reject_json_constant(_: str) -> object:
    raise ValueError("non-finite JSON constant")


def parse_blind_result(raw: bytes, *, expected_attempt_id: str) -> BlindResult:
    """Accept only the fixed conclusion schema; never echo raw worker bytes."""
    if type(raw) is not bytes or not 1 <= len(raw) <= 2048:
        raise BlindResultRejected("controlled blind result is absent or oversized")
    try:
        parsed = json.loads(raw.decode("utf-8"), parse_constant=_reject_json_constant)
    except (UnicodeError, ValueError):
        raise BlindResultRejected("controlled blind result is not valid JSON") from None
    if type(parsed) is not dict or parsed.keys() != RESULT_KEYS:
        raise BlindResultRejected("controlled blind result keys are not allowed")
    status = parsed.get("status")
    outcome = parsed.get("outcome")
    failure_category = parsed.get("failure_category")
    evidence_digest = parsed.get("evidence_digest")
    if type(parsed.get("schema")) is not int or parsed.get("schema") != 1:
        raise BlindResultRejected("controlled blind result schema differs")
    if parsed.get("attempt_id") != expected_attempt_id:
        raise BlindResultRejected("controlled blind result is for another attempt")
    try:
        _validate_result_values(
            parsed.get("attempt_id"), status, outcome, failure_category, evidence_digest
        )
    except ValueError:
        raise BlindResultRejected("controlled blind result violates its fixed schema") from None
    return BlindResult(
        attempt_id=expected_attempt_id,
        status=status,
        outcome=outcome,
        failure_category=failure_category,
        evidence_digest=evidence_digest,
    )


def build_run_manifest(
    authorization: BlindAuthorization, *, code: bytes, parameters: bytes
) -> dict[str, object]:
    """Build the worker input without blind prices, windows, or research results."""
    if type(authorization) is not BlindAuthorization:
        raise ValueError("typed blind authorization required")
    if (
        type(code) is not bytes
        or type(parameters) is not bytes
        or not 1 <= len(code) <= 2**20
        or not 1 <= len(parameters) <= 2**20
    ):
        raise ValueError("frozen candidate bytes required")
    return {
        "schema": 1,
        "attempt_id": authorization.attempt_id,
        "authorization_id": authorization.authorization_id,
        "blind_set_id": authorization.blind_set_id,
        "protocol_id": authorization.protocol_id,
        "candidate_id": authorization.candidate_id,
        "submission_digest": authorization.submission_digest,
        "blind_set_sha256": authorization.blind_set_sha256,
        "code_sha256": sha256(code).hexdigest(),
        "parameters_sha256": sha256(parameters).hexdigest(),
    }


def encode_run_manifest(manifest: dict[str, object]) -> bytes:
    if type(manifest) is not dict or manifest.keys() != RUN_KEYS or manifest.get("schema") != 1:
        raise ValueError("invalid blind run manifest")
    return json.dumps(
        manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("ascii")


class BlindExecutionService:
    """Durable one-shot reservations; every failure leaves the blind window consumed."""

    def __init__(self, database: Path) -> None:
        database = Path(database)
        database.parent.mkdir(parents=True, exist_ok=True)
        self._database = database
        SyntheticBlindExposure(database)
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS blind_attempt (
                    attempt_id TEXT PRIMARY KEY NOT NULL,
                    blind_set_id TEXT NOT NULL UNIQUE,
                    authorization_id TEXT NOT NULL UNIQUE,
                    blind_scope_digest TEXT NOT NULL UNIQUE,
                    lineage_id TEXT NOT NULL,
                    series_id TEXT NOT NULL,
                    starts TEXT NOT NULL,
                    stops TEXT NOT NULL,
                    protocol_id TEXT NOT NULL,
                    candidate_id TEXT NOT NULL,
                    submission_digest TEXT NOT NULL,
                    blind_set_sha256 TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('RESERVED', 'COMPLETED', 'FAILED')),
                    outcome TEXT,
                    failure_category TEXT,
                    evidence_digest TEXT,
                    created_at TEXT NOT NULL,
                    completed_at TEXT
                );
                CREATE TABLE IF NOT EXISTS blind_sample (
                    attempt_id TEXT NOT NULL REFERENCES blind_attempt(attempt_id),
                    symbol TEXT NOT NULL,
                    session TEXT NOT NULL,
                    snapshot TEXT NOT NULL,
                    PRIMARY KEY(attempt_id, session)
                );
                CREATE INDEX IF NOT EXISTS blind_sample_snapshot ON blind_sample(snapshot);
                CREATE INDEX IF NOT EXISTS blind_attempt_windows
                    ON blind_attempt (lineage_id, series_id, starts, stops);
                """
            )

    def reserve(
        self, blind_set: BlindSet, *, candidate_id: str, submission_digest: str
    ) -> BlindAuthorization:
        if type(blind_set) is not BlindSet:
            raise ValueError("typed blind set required")
        _require_id(candidate_id, "candidate")
        _require_hex(submission_digest)
        attempt_id = f"SYNTH-R209-{secrets.token_hex(6).upper()}"
        authorization_id = secrets.token_hex(16)
        now = datetime.now(UTC).isoformat(timespec="seconds")
        window = blind_set.window
        scope_digest = blind_set.scope_digest
        with closing(sqlite3.connect(self._database, timeout=30, isolation_level=None)) as conn:
            began = False
            try:
                conn.execute("BEGIN IMMEDIATE")
                began = True
                self._reject_consumed(conn, blind_set, scope_digest, authorization_id)
                scope = (
                    blind_set.lineage_id,
                    window.series_id,
                    window.start.isoformat(),
                    window.stop.isoformat(),
                )
                attempt = (
                    attempt_id,
                    blind_set.blind_set_id,
                    authorization_id,
                    scope_digest,
                    *scope,
                    blind_set.protocol_id,
                    candidate_id,
                    submission_digest,
                    blind_set.sha256,
                    "RESERVED",
                    now,
                )
                exposure = (attempt_id, *scope, ExposureKind.DATA_SEEN.value)
                written = conn.execute(
                    "INSERT INTO blind_attempt (attempt_id, blind_set_id, authorization_id, "
                    "blind_scope_digest, lineage_id, series_id, starts, stops, protocol_id, "
                    "candidate_id, submission_digest, blind_set_sha256, status, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    attempt,
                ).rowcount
                logged = conn.execute(
                    "INSERT INTO synthetic_blind_exposure (exposure_id, lineage_id, series_id, "
                    "starts, stops, kind) VALUES (?, ?, ?, ?, ?, ?)",
                    exposure,
                ).rowcount
                samples = [
                    (attempt_id, blind_set.symbol, day.isoformat(), ref)
                    for day, ref in zip(blind_set.sessions, blind_set.refs, strict=True)
                ]
                conn.executemany(
                    "INSERT INTO blind_sample(attempt_id,symbol,session,snapshot) VALUES(?,?,?,?)",
                    samples,
                )
                stored = conn.execute(
                    "SELECT attempt_id,symbol,session,snapshot FROM blind_sample "
                    "WHERE attempt_id=? ORDER BY session",
                    (attempt_id,),
                ).fetchall()
                # Re-read every fact after the last write, before granting permission.
                overlap = " WHERE lineage_id=? AND series_id=? AND stops>? AND starts<?"
                attempts = conn.execute(
                    "SELECT attempt_id, blind_set_id, authorization_id, blind_scope_digest, "
                    "lineage_id, series_id, starts, stops, protocol_id, candidate_id, "
                    "submission_digest, blind_set_sha256, status, created_at, outcome, "
                    "failure_category, evidence_digest, completed_at FROM blind_attempt" + overlap,
                    scope,
                ).fetchall()
                exposures = conn.execute(
                    "SELECT exposure_id,lineage_id,series_id,starts,stops,kind "
                    "FROM synthetic_blind_exposure" + overlap,
                    scope,
                ).fetchall()
                if (
                    written != 1
                    or logged != 1
                    or stored != samples
                    or attempts != [(*attempt, None, None, None, None)]
                    or exposures != [exposure]
                ):
                    raise BlindExecutionRejected("incomplete or inconsistent reservation")
                conn.execute("COMMIT")
            except Exception:
                if began:
                    try:
                        conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                raise
        return BlindAuthorization(
            attempt_id=attempt_id,
            authorization_id=authorization_id,
            blind_set_id=blind_set.blind_set_id,
            lineage_id=blind_set.lineage_id,
            protocol_id=blind_set.protocol_id,
            candidate_id=candidate_id,
            submission_digest=submission_digest,
            blind_set_sha256=blind_set.sha256,
            scope_digest=scope_digest,
            window=window,
        )

    @staticmethod
    def _reject_consumed(
        conn: sqlite3.Connection,
        blind_set: BlindSet,
        scope_digest: str,
        authorization_id: str,
    ) -> None:
        window = blind_set.window
        # Use the actual UTC sessions and content, independent of paths, set IDs,
        # declared windows, strategy revisions or caller-assigned series names.
        first_day = min(blind_set.sessions).date()
        last_day = max(blind_set.sessions).date()
        # M08 exposures may have no attempt or sample rows. Their window check
        # below is sufficient only if the declaration contains every UTC day.
        if not (window.start <= first_day and last_day < window.stop):
            raise BlindExecutionRejected("blind sessions outside declared window")
        first = first_day.isoformat()
        last = last_day.isoformat()
        overlap = conn.execute(
            "SELECT 1 FROM blind_sample WHERE symbol=? GROUP BY attempt_id "
            "HAVING min(substr(session,1,10))<=? AND max(substr(session,1,10))>=? LIMIT 1",
            (blind_set.symbol, last, first),
        ).fetchone()
        shared = conn.execute(
            "SELECT 1 FROM blind_sample WHERE snapshot IN (SELECT value FROM json_each(?)) LIMIT 1",
            (json.dumps(blind_set.refs),),
        ).fetchone()
        # Old ledgers do not contain normalized sessions. Retain the original
        # reservation and freeze overlapping legacy windows even under new labels.
        legacy = conn.execute(
            "SELECT 1 FROM blind_attempt a WHERE blind_set_sha256=? OR "
            "(starts<=? AND stops>? AND NOT EXISTS "
            "(SELECT 1 FROM blind_sample s WHERE s.attempt_id=a.attempt_id)) LIMIT 1",
            (blind_set.sha256, last, first),
        ).fetchone()
        if overlap or shared or legacy:
            raise BlindExecutionRejected("blind content or coverage already consumed")
        exposure = conn.execute(
            "SELECT 1 FROM synthetic_blind_exposure WHERE lineage_id = ? AND series_id = ? "
            "AND starts < ? AND stops > ? LIMIT 1",
            (
                blind_set.lineage_id,
                window.series_id,
                window.stop.isoformat(),
                window.start.isoformat(),
            ),
        ).fetchone()
        attempt = conn.execute(
            "SELECT 1 FROM blind_attempt WHERE lineage_id = ? AND series_id = ? "
            "AND starts < ? AND stops > ? LIMIT 1",
            (
                blind_set.lineage_id,
                window.series_id,
                window.stop.isoformat(),
                window.start.isoformat(),
            ),
        ).fetchone()
        identity = conn.execute(
            "SELECT 1 FROM blind_attempt WHERE blind_scope_digest = ? OR blind_set_id = ? "
            "OR authorization_id = ? LIMIT 1",
            (scope_digest, blind_set.blind_set_id, authorization_id),
        ).fetchone()
        if exposure or attempt or identity:
            raise BlindExecutionRejected("blind set, scope, or window is already consumed")

    def complete(self, authorization: BlindAuthorization, result: BlindResult) -> None:
        if type(authorization) is not BlindAuthorization or type(result) is not BlindResult:
            raise ValueError("typed blind authorization and result required")
        if result.attempt_id != authorization.attempt_id:
            raise ValueError("result is for another blind attempt")
        try:
            _validate_result_values(
                result.attempt_id,
                result.status,
                result.outcome,
                result.failure_category,
                result.evidence_digest,
            )
        except ValueError:
            raise BlindResultRejected("blind result violates the ledger schema") from None
        ledger_status = "COMPLETED" if result.status == "COMPLETED" else "FAILED"
        with closing(sqlite3.connect(self._database)) as conn, conn:
            updated = conn.execute(
                "UPDATE blind_attempt SET status = ?, outcome = ?, failure_category = ?, "
                "evidence_digest = ?, completed_at = ? WHERE attempt_id = ? "
                "AND authorization_id = ? AND status = 'RESERVED'",
                (
                    ledger_status,
                    result.outcome,
                    result.failure_category,
                    result.evidence_digest,
                    datetime.now(UTC).isoformat(timespec="seconds"),
                    authorization.attempt_id,
                    authorization.authorization_id,
                ),
            ).rowcount
        if updated != 1:
            raise BlindExecutionRejected("blind attempt is not open")

    def fail(self, authorization: BlindAuthorization, category: str) -> None:
        if type(authorization) is not BlindAuthorization:
            raise ValueError("typed blind authorization required")
        if category not in FAILURE_CATEGORIES:
            raise ValueError("unknown blind failure category")
        with closing(sqlite3.connect(self._database)) as conn, conn:
            updated = conn.execute(
                "UPDATE blind_attempt SET status = 'FAILED', failure_category = ?, "
                "completed_at = ? WHERE attempt_id = ? AND authorization_id = ? "
                "AND status = 'RESERVED'",
                (
                    category,
                    datetime.now(UTC).isoformat(timespec="seconds"),
                    authorization.attempt_id,
                    authorization.authorization_id,
                ),
            ).rowcount
        if updated != 1:
            raise BlindExecutionRejected("blind attempt is not open")
