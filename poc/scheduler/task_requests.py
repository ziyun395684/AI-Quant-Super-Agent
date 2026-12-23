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

from poc.scheduler.mission_graph import Handoff, make_handoff, validate_handoff
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.task_state import TransitionDenied

__all__ = [
    "LAB_TASK_PREFIX",
    "MAX_WORKER_ROUNDS",
    "MISSION_NODE_KIND",
    "MISSION_NODE_SCHEMA",
    "Handoff",
    "TaskExecutionResult",
    "TaskRequest",
    "TaskRequestRejected",
    "TaskResultRecord",
    "failure_result",
    "load_task_request",
    "load_task_result",
    "make_handoff",
    "mission_node_payload",
    "record_task_result",
    "save_mission_node",
    "save_task_request",
    "validate_handoff",
    "validate_mission_node",
]

_TASK_ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
_KIND = re.compile(r"[a-z][a-z0-9_]{0,31}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_SOURCE_ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
_MAX_PAYLOAD_CHARS = 8192
_MAX_SUMMARY = 2000
_MAX_PATH = 512
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")

LAB_TASK_PREFIX = "lab-"
MAX_WORKER_ROUNDS = 16
MISSION_NODE_KIND = "v33_mission_node"
MISSION_NODE_SCHEMA = "MissionNode.v1"
_MISSION_NODE_FIELDS = frozenset(
    {
        "schema", "mission_id", "round_no", "seq", "owner", "work_type",
        "contract_version", "upstream_task_ids", "upstream_artifacts", "lease_fence",
        "deadline_at", "resource_limit", "idempotency_key", "input_digest",
        "attempt", "terminal_reason",
    }
)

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


def mission_node_payload(
    *,
    task_id: str,
    mission_id: str,
    round_no: int,
    seq: int,
    owner: str,
    work_type: str,
    upstream_task_ids: tuple[str, ...] = (),
    upstream_artifacts: tuple[Mapping[str, str], ...] = (),
    lease_fence: int,
    deadline_at: int,
    resource_limit: Mapping[str, int],
    input_digest: str,
    attempt: int = 1,
    contract_version: str = MISSION_NODE_SCHEMA,
    terminal_reason: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Build and validate one immutable V2 mission-node request payload."""

    if not isinstance(mission_id, str) or _SOURCE_ID.fullmatch(mission_id) is None:
        raise TaskRequestRejected("invalid mission id")
    if not all(isinstance(item, str) and _TASK_ID.fullmatch(item) for item in upstream_task_ids):
        raise TaskRequestRejected("invalid upstream task ids")
    artifacts = [dict(item) for item in upstream_artifacts]
    for item in artifacts:
        if (
            set(item) != {"task_id", "digest"}
            or not isinstance(item["task_id"], str)
            or _TASK_ID.fullmatch(item["task_id"]) is None
            or not isinstance(item["digest"], str)
            or _DIGEST.fullmatch(item["digest"]) is None
        ):
            raise TaskRequestRejected("invalid upstream artifact reference")
    key = (
        sha256(f"{mission_id}:{round_no}:{seq}:{input_digest}".encode()).hexdigest()
        if idempotency_key is None
        else idempotency_key
    )
    payload = {
        "schema": MISSION_NODE_SCHEMA,
        "mission_id": mission_id,
        "round_no": round_no,
        "seq": seq,
        "owner": str(owner),
        "work_type": str(work_type),
        "contract_version": contract_version,
        "upstream_task_ids": list(upstream_task_ids),
        "upstream_artifacts": artifacts,
        "lease_fence": lease_fence,
        "deadline_at": deadline_at,
        "resource_limit": dict(resource_limit),
        "idempotency_key": key,
        "input_digest": input_digest,
        "attempt": attempt,
        "terminal_reason": terminal_reason,
    }
    validate_mission_node(task_id, payload)
    return payload


def validate_mission_node(task_id: str, payload: Mapping[str, Any]) -> tuple[Any, Any]:
    """Validate a MissionNode.v1 payload against the durable route policy."""
    from poc.scheduler.agent_roster import AgentId, WorkType, route_task

    _validate_task_id(task_id)
    if not isinstance(payload, Mapping) or set(payload) != _MISSION_NODE_FIELDS:
        raise TaskRequestRejected("mission node payload must contain exactly the declared fields")
    if payload["schema"] != MISSION_NODE_SCHEMA or payload["contract_version"] != MISSION_NODE_SCHEMA:
        raise TaskRequestRejected("unsupported mission node contract")
    if not isinstance(payload["mission_id"], str) or _SOURCE_ID.fullmatch(payload["mission_id"]) is None:
        raise TaskRequestRejected("invalid mission id")
    if type(payload["round_no"]) is not int or not 1 <= payload["round_no"] <= MAX_WORKER_ROUNDS:
        raise TaskRequestRejected("invalid mission round")
    if type(payload["seq"]) is not int or not 1 <= payload["seq"] <= 16:
        raise TaskRequestRejected("invalid mission node sequence")
    try:
        owner = AgentId(payload["owner"])
        work_type = WorkType(payload["work_type"])
        assignment = route_task(task_id, work_type)
    except (TypeError, ValueError) as exc:
        raise TaskRequestRejected("mission node role or work type is not routable") from exc
    if assignment.agent_id is not owner:
        raise TaskRequestRejected("mission node owner differs from route policy")
    upstream = payload["upstream_task_ids"]
    if not isinstance(upstream, list) or len(upstream) > 8 or not all(
        isinstance(item, str) and _TASK_ID.fullmatch(item) for item in upstream
    ):
        raise TaskRequestRejected("invalid upstream task ids")
    artifacts = payload["upstream_artifacts"]
    if not isinstance(artifacts, list) or len(artifacts) > 8:
        raise TaskRequestRejected("invalid upstream artifacts")
    for item in artifacts:
        if (
            not isinstance(item, Mapping)
            or set(item) != {"task_id", "digest"}
            or not isinstance(item["task_id"], str)
            or _TASK_ID.fullmatch(item["task_id"]) is None
            or not isinstance(item["digest"], str)
            or _DIGEST.fullmatch(item["digest"]) is None
        ):
            raise TaskRequestRejected("invalid upstream artifact reference")
    if type(payload["lease_fence"]) is not int or payload["lease_fence"] < 0:
        raise TaskRequestRejected("invalid lease fence")
    if type(payload["deadline_at"]) is not int or payload["deadline_at"] < 0:
        raise TaskRequestRejected("invalid deadline")
    limits = payload["resource_limit"]
    if (
        not isinstance(limits, Mapping)
        or set(limits) != {"model_calls", "tokens", "cost_minor", "compute_runs"}
        or any(type(value) is not int or value < 0 for value in limits.values())
    ):
        raise TaskRequestRejected("invalid resource limit")
    if not isinstance(payload["idempotency_key"], str) or _DIGEST.fullmatch(payload["idempotency_key"]) is None:
        raise TaskRequestRejected("invalid idempotency key")
    if not isinstance(payload["input_digest"], str) or _DIGEST.fullmatch(payload["input_digest"]) is None:
        raise TaskRequestRejected("invalid input digest")
    if type(payload["attempt"]) is not int or payload["attempt"] < 1:
        raise TaskRequestRejected("invalid attempt")
    reason = payload["terminal_reason"]
    if reason is not None and (
        not isinstance(reason, str) or not reason.strip() or len(reason) > 200 or _CONTROL.search(reason)
    ):
        raise TaskRequestRejected("invalid terminal reason")
    return owner, work_type


def save_mission_node(
    journal: SyntheticTaskJournal,
    task_id: str,
    *,
    payload: Mapping[str, Any],
    now: datetime | int | None = None,
    connection: Connection | None = None,
) -> TaskRequest:
    """Persist one validated MissionNode.v1 request using the typed request journal."""
    validate_mission_node(task_id, payload)
    return save_task_request(
        journal,
        task_id,
        kind=MISSION_NODE_KIND,
        payload=payload,
        now=now,
        connection=connection,
    )
