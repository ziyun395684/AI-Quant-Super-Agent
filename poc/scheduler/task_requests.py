"""Typed requests and truthful outcomes attached to local M04 tasks.

Chat natural-language plans create ordinary M04 tasks; the typed request is
stored beside the journal so a local worker can execute it, and the recorded
result summary is what chat receipts may report. Records are optional: tasks
without a request keep the existing deterministic synthetic execution.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection

from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.task_state import TransitionDenied

_TASK_ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
_KIND = re.compile(r"[a-z][a-z0-9_]{0,31}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_SOURCE_ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
_MAX_PAYLOAD_CHARS = 8192
_MAX_SUMMARY = 2000
_MAX_PATH = 512
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")

LAB_TASK_PREFIX = "lab-"

_REQUEST_TABLE = "aqs_task_requests"
_RESULT_TABLE = "aqs_task_results"


class TaskRequestRejected(ValueError):
    """A typed task request or execution result is malformed."""


@dataclass(frozen=True, slots=True)
class TaskRequest:
    task_id: str
    kind: str
    payload: dict[str, Any]
    source_message_id: str | None = None


@dataclass(frozen=True, slots=True)
class TaskExecutionResult:
    """Outcome reported by a local tool executor for one task request."""

    ok: bool
    digest: str
    summary: str
    report_path: str | None = None
    evidence_digest: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.ok, bool):
            raise TaskRequestRejected("ok must be a boolean")
        if not isinstance(self.digest, str) or _DIGEST.fullmatch(self.digest) is None:
            raise TaskRequestRejected("digest must be a lowercase SHA-256 hex string")
        if not isinstance(self.summary, str):
            raise TaskRequestRejected("summary must be text")
        summary = self.summary.strip()
        if not 1 <= len(summary) <= _MAX_SUMMARY or _CONTROL.search(summary):
            raise TaskRequestRejected("summary must be single-line 1-2000 characters")
        object.__setattr__(self, "summary", summary)
        if self.report_path is not None and (
            not isinstance(self.report_path, str)
            or not 1 <= len(self.report_path) <= _MAX_PATH
            or _CONTROL.search(self.report_path)
        ):
            raise TaskRequestRejected("invalid report path")
        if self.evidence_digest is not None and (
            not isinstance(self.evidence_digest, str)
            or _DIGEST.fullmatch(self.evidence_digest) is None
        ):
            raise TaskRequestRejected("evidence_digest must be a lowercase SHA-256 hex string")


@dataclass(frozen=True, slots=True)
class TaskResultRecord:
    task_id: str
    ok: bool
    digest: str
    summary: str
    report_path: str | None
    evidence_digest: str | None
    recorded_at: str


def _validate_task_id(task_id: object) -> str:
    if not isinstance(task_id, str) or _TASK_ID.fullmatch(task_id) is None:
        raise TaskRequestRejected("invalid task id")
    return task_id


def _stamp(now: datetime | int | None) -> datetime:
    if now is None:
        return datetime.now(UTC)
    if type(now) is int:
        if now < 0:
            raise TaskRequestRejected("negative task timestamp")
        return datetime.fromtimestamp(now, UTC)
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise TaskRequestRejected("timezone-aware timestamp required")
    return now.astimezone(UTC)


def _validate_request(
    task_id: str,
    kind: str,
    payload: Mapping[str, Any],
    source_message_id: str | None,
) -> tuple[str, dict[str, Any], str | None]:
    if not isinstance(kind, str) or _KIND.fullmatch(kind) is None:
        raise TaskRequestRejected("invalid task request kind")
    if not isinstance(payload, Mapping):
        raise TaskRequestRejected("task request payload must be a mapping")
    clean = dict(payload)
    if not clean or any(not isinstance(key, str) for key in clean):
        raise TaskRequestRejected("task request payload must be a non-empty string-keyed mapping")
    try:
        encoded = json.dumps(clean, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise TaskRequestRejected("task request payload is not JSON serializable") from exc
    if len(encoded) > _MAX_PAYLOAD_CHARS:
        raise TaskRequestRejected("task request payload is too large")
    if source_message_id is not None and (
        not isinstance(source_message_id, str) or _SOURCE_ID.fullmatch(source_message_id) is None
    ):
        raise TaskRequestRejected("invalid source message id")
    return task_id, json.loads(encoded), source_message_id


def _table_exists(conn: Connection, name: str) -> bool:
    row = conn.execute(
        text("SELECT name FROM sqlite_master WHERE type = 'table' AND name = :name"),
        {"name": name},
    ).scalar_one_or_none()
    return row is not None


def _ensure_tables(conn: Connection) -> None:
    conn.execute(
        text(
            "CREATE TABLE IF NOT EXISTS aqs_task_requests ("
            "task_id TEXT PRIMARY KEY, kind TEXT NOT NULL, payload_json TEXT NOT NULL, "
            "source_message_id TEXT, created_at TEXT NOT NULL)"
        )
    )
    conn.execute(
        text(
            "CREATE TABLE IF NOT EXISTS aqs_task_results ("
            "task_id TEXT PRIMARY KEY, ok INTEGER NOT NULL, digest TEXT NOT NULL, "
            "summary TEXT NOT NULL, report_path TEXT, evidence_digest TEXT, "
            "recorded_at TEXT NOT NULL)"
        )
    )


def save_task_request(
    journal: SyntheticTaskJournal,
    task_id: str,
    *,
    kind: str,
    payload: Mapping[str, Any],
    source_message_id: str | None = None,
    now: datetime | int | None = None,
    connection: Connection | None = None,
) -> TaskRequest:
    """Persist one immutable typed request for an existing local task."""
    if not isinstance(journal, SyntheticTaskJournal):
        raise TaskRequestRejected("typed task journal required")
    checked_id, clean_payload, source_id = _validate_request(
        _validate_task_id(task_id), kind, payload, source_message_id
    )
    if connection is not None and (
        connection.engine is not journal.engine or not connection.in_transaction()
    ):
        raise TaskRequestRejected("task request requires an active journal transaction")
    request = TaskRequest(checked_id, kind, clean_payload, source_id)
    encoded = json.dumps(clean_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    stamp = _stamp(now).isoformat()
    with journal.engine.begin() if connection is None else nullcontext(connection) as conn:
        try:
            journal.load(checked_id, connection=conn)
        except TransitionDenied as exc:
            raise TaskRequestRejected("task does not exist in the local journal") from exc
        _ensure_tables(conn)
        existing = (
            conn.execute(
                text(
                    "SELECT task_id, kind, payload_json, source_message_id "
                    "FROM aqs_task_requests WHERE task_id = :task_id"
                ),
                {"task_id": checked_id},
            )
            .mappings()
            .first()
        )
        if existing is not None:
            if (
                existing["kind"] == request.kind
                and existing["payload_json"] == encoded
                and existing["source_message_id"] == source_id
            ):
                return request
            raise TaskRequestRejected("a different task request already exists")
        conn.execute(
            text(
                "INSERT INTO aqs_task_requests "
                "(task_id, kind, payload_json, source_message_id, created_at) "
                "VALUES (:task_id, :kind, :payload_json, :source_message_id, :created_at)"
            ),
            {
                "task_id": checked_id,
                "kind": request.kind,
                "payload_json": encoded,
                "source_message_id": source_id,
                "created_at": stamp,
            },
        )
    return request


def load_task_request(journal: SyntheticTaskJournal, task_id: str) -> TaskRequest | None:
    """Read a stored request without creating database files or tables."""
    if not isinstance(journal, SyntheticTaskJournal):
        raise TaskRequestRejected("typed task journal required")
    checked_id = _validate_task_id(task_id)
    database = journal.engine.url.database
    if database and database != ":memory:" and not Path(database).exists():
        return None
    with journal.engine.connect() as conn:
        if not _table_exists(conn, _REQUEST_TABLE):
            return None
        row = (
            conn.execute(
                text(
                    "SELECT kind, payload_json, source_message_id "
                    "FROM aqs_task_requests WHERE task_id = :task_id"
                ),
                {"task_id": checked_id},
            )
            .mappings()
            .first()
        )
    if row is None:
        return None
    try:
        payload = json.loads(row["payload_json"])
    except (TypeError, json.JSONDecodeError) as exc:
        raise TaskRequestRejected("stored task request is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise TaskRequestRejected("stored task request payload is not an object")
    return TaskRequest(checked_id, row["kind"], payload, row["source_message_id"])


def record_task_result(
    journal: SyntheticTaskJournal,
    task_id: str,
    result: TaskExecutionResult,
    *,
    now: datetime | int | None = None,
    connection: Connection | None = None,
) -> None:
    """Persist the truthful summary reported by a local tool executor."""
    if not isinstance(journal, SyntheticTaskJournal):
        raise TaskRequestRejected("typed task journal required")
    if not isinstance(result, TaskExecutionResult):
        raise TaskRequestRejected("typed TaskExecutionResult required")
    checked_id = _validate_task_id(task_id)
    stamp = _stamp(now).isoformat()
    if connection is not None and (
        connection.engine is not journal.engine or not connection.in_transaction()
    ):
        raise TaskRequestRejected("task result requires an active journal transaction")
    with journal.engine.begin() if connection is None else nullcontext(connection) as conn:
        _ensure_tables(conn)
        conn.execute(
            text(
                "INSERT INTO aqs_task_results "
                "(task_id, ok, digest, summary, report_path, evidence_digest, recorded_at) "
                "VALUES (:task_id, :ok, :digest, :summary, :report_path, :evidence_digest, "
                ":recorded_at) "
                "ON CONFLICT(task_id) DO UPDATE SET ok = excluded.ok, "
                "digest = excluded.digest, summary = excluded.summary, "
                "report_path = excluded.report_path, "
                "evidence_digest = excluded.evidence_digest, "
                "recorded_at = excluded.recorded_at"
            ),
            {
                "task_id": checked_id,
                "ok": int(result.ok),
                "digest": result.digest,
                "summary": result.summary,
                "report_path": result.report_path,
                "evidence_digest": result.evidence_digest,
                "recorded_at": stamp,
            },
        )


def load_task_result(journal: SyntheticTaskJournal, task_id: str) -> TaskResultRecord | None:
    """Read a stored execution result without creating database files or tables."""
    if not isinstance(journal, SyntheticTaskJournal):
        raise TaskRequestRejected("typed task journal required")
    checked_id = _validate_task_id(task_id)
    database = journal.engine.url.database
    if database and database != ":memory:" and not Path(database).exists():
        return None
    with journal.engine.connect() as conn:
        if not _table_exists(conn, _RESULT_TABLE):
            return None
        row = (
            conn.execute(
                text(
                    "SELECT ok, digest, summary, report_path, evidence_digest, recorded_at "
                    "FROM aqs_task_results WHERE task_id = :task_id"
                ),
                {"task_id": checked_id},
            )
            .mappings()
            .first()
        )
    if row is None:
        return None
    return TaskResultRecord(
        task_id=checked_id,
        ok=bool(row["ok"]),
        digest=str(row["digest"]),
        summary=str(row["summary"]),
        report_path=row["report_path"],
        evidence_digest=row["evidence_digest"],
        recorded_at=str(row["recorded_at"]),
    )


def failure_result(reason: str) -> TaskExecutionResult:
    """Build a digest-bound failure result from a concise reason."""
    text_value = reason.strip().replace("\n", " ")[:_MAX_SUMMARY] or "local tool failed"
    digest = sha256(f"task-request-failed:{text_value}".encode()).hexdigest()
    return TaskExecutionResult(ok=False, digest=digest, summary=text_value)
