"""Bounded multi-agent research discussion for the synthetic runtime.

Implements the collaboration rules of the chat specification (10.1/10.2): a session
declares its topic, goal, end condition and participating roster; a session is capped
at five rounds; a round that adds no new evidence or repeats an earlier conclusion
stops further model calls and returns control to the coordinator. A recorded consensus
is a research decision only and never a scientific acceptance.

The module persists everything in the caller's SQLite database and appends one outbox
event per transition so the public group chat and audit trail observe the same facts.
It never calls a model, executes a tool or grants a permission.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from contextlib import nullcontext
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.engine import Connection

from poc.events.store import Event, OutboxStore
from poc.scheduler.agent_roster import AgentId, WorkType, route_task
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.task_state import Priority

MAX_ROUNDS = 5
MAX_STATEMENTS_PER_ROUND = 8
MAX_EVIDENCE_REFS = 32

_PRIORITY_BY_WORK = {
    WorkType.ORCHESTRATION: Priority.HUMAN_DIRECTIVE,
    WorkType.OPPORTUNITY_SCAN: Priority.NEW_OPPORTUNITY,
    WorkType.HYPOTHESIS: Priority.ACTIVE_RESEARCH,
    WorkType.DATA_RESEARCH: Priority.ACTIVE_RESEARCH,
    WorkType.STRATEGY_IMPLEMENTATION: Priority.ACTIVE_RESEARCH,
    WorkType.BACKTEST: Priority.ACTIVE_RESEARCH,
    WorkType.INDEPENDENT_AUDIT: Priority.INDEPENDENT_AUDIT,
    WorkType.RISK_REVIEW: Priority.SAFETY,
    WorkType.HISTORICAL_REPLAY: Priority.ACTIVE_RESEARCH,
    WorkType.ASSET_KNOWLEDGE: Priority.ACTIVE_RESEARCH,
}


class DiscussionRejected(ValueError):
    """The request violates the bounded-collaboration contract."""


class DiscussionBlocked(DiscussionRejected):
    """Discussion stopped producing value and awaits coordinator re-evaluation."""


class DiscussionStatus(StrEnum):
    OPEN = "OPEN"
    BLOCKED = "BLOCKED"
    CONCLUDED = "CONCLUDED"
    ABANDONED = "ABANDONED"


def _signature(claim: str) -> str:
    normalised = re.sub(r"\s+", " ", claim.strip().lower())
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()[:16]


def _text(value: object, name: str, *, minimum: int, maximum: int) -> str:
    if not isinstance(value, str) or not minimum <= len(value.strip()) <= maximum:
        raise DiscussionRejected(f"{name} must contain {minimum}-{maximum} characters")
    return value.strip()


def _refs(value: object) -> tuple[str, ...]:
    if not isinstance(value, (tuple, list)) or len(value) > MAX_EVIDENCE_REFS:
        raise DiscussionRejected(f"at most {MAX_EVIDENCE_REFS} evidence references are allowed")
    refs = tuple(item.strip() for item in value)
    if any(not ref for ref in refs) or len(set(refs)) != len(refs):
        raise DiscussionRejected("evidence references must be unique non-empty identifiers")
    return refs


class SyntheticDiscussion:
    """Durable, restart-safe bounded discussion store."""

    def __init__(self, database: Path, *, journal: SyntheticTaskJournal | None = None):
        self.database = str(database)
        self.engine = create_engine(f"sqlite+pysqlite:///{self.database}")
        self.journal = journal
        self.outbox = OutboxStore(self.engine)
        self.outbox.initialize()
        with self.engine.begin() as conn:
            conn.exec_driver_sql(
                "CREATE TABLE IF NOT EXISTS m04_discussion_sessions ("
                "session_id TEXT PRIMARY KEY, topic TEXT NOT NULL, goal TEXT NOT NULL,"
                " end_condition TEXT NOT NULL, max_rounds INTEGER NOT NULL,"
                " round_no INTEGER NOT NULL, status TEXT NOT NULL,"
                " block_reason TEXT, conclusion TEXT, event_version INTEGER NOT NULL,"
                " created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
            )
            conn.exec_driver_sql(
                "CREATE TABLE IF NOT EXISTS m04_discussion_participants ("
                "session_id TEXT NOT NULL, agent_id TEXT NOT NULL,"
                " PRIMARY KEY (session_id, agent_id))"
            )
            conn.exec_driver_sql(
                "CREATE TABLE IF NOT EXISTS m04_discussion_statements ("
                "statement_id TEXT PRIMARY KEY, session_id TEXT NOT NULL,"
                " round_no INTEGER NOT NULL, agent_id TEXT NOT NULL, claim TEXT NOT NULL,"
                " evidence_refs TEXT NOT NULL, signature TEXT NOT NULL,"
                " created_at TEXT NOT NULL)"
            )
            conn.exec_driver_sql(
                "CREATE TABLE IF NOT EXISTS m04_discussion_tasks ("
                "task_id TEXT PRIMARY KEY, session_id TEXT NOT NULL,"
                " work_type TEXT NOT NULL, owner_agent_id TEXT NOT NULL,"
                " dissent TEXT NOT NULL, created_at TEXT NOT NULL)"
            )

    # -- session lifecycle -------------------------------------------------
    def open_session(
        self,
        topic: str,
        goal: str,
        end_condition: str,
        participants: frozenset[AgentId],
        *,
        max_rounds: int = 3,
        now: datetime | None = None,
        connection: Connection | None = None,
    ) -> dict:
        topic = _text(topic, "topic", minimum=3, maximum=200)
        goal = _text(goal, "goal", minimum=3, maximum=500)
        end_condition = _text(end_condition, "end condition", minimum=3, maximum=500)
        if not isinstance(participants, frozenset) or not participants:
            raise DiscussionRejected("an immutable, non-empty participant set is required")
        if any(type(agent) is not AgentId for agent in participants):
            raise DiscussionRejected("participants must be typed roster identities")
        if type(max_rounds) is not int or not 1 <= max_rounds <= MAX_ROUNDS:
            raise DiscussionRejected(f"max rounds must be between 1 and {MAX_ROUNDS}")
        stamp = self._stamp(now or datetime.now(UTC))
        session_id = f"discussion-{uuid.uuid4().hex}"
        with self.engine.begin() if connection is None else nullcontext(connection) as conn:
            conn.exec_driver_sql(
                "INSERT INTO m04_discussion_sessions(session_id,topic,goal,end_condition,"
                "max_rounds,round_no,status,event_version,created_at,updated_at)"
                " VALUES(?,?,?,?,?,1,'OPEN',1,?,?)",
                (session_id, topic, goal, end_condition, max_rounds, stamp, stamp),
            )
            for agent in sorted(participants):
                conn.exec_driver_sql(
                    "INSERT INTO m04_discussion_participants(session_id,agent_id) VALUES(?,?)",
                    (session_id, str(agent)),
                )
            self._emit(
                conn,
                session_id,
                1,
                "synthetic.discussion.opened",
                {
                    "topic": topic,
                    "goal": goal,
                    "end_condition": end_condition,
                    "participants": sorted(str(agent) for agent in participants),
                    "max_rounds": max_rounds,
                },
                stamp,
            )
            return self.load(session_id, conn=conn)

    def statement(
        self,
        session_id: str,
        agent_id: AgentId,
        claim: str,
        evidence_refs: tuple[str, ...] = (),
        *,
        now: datetime | None = None,
        connection: Connection | None = None,
    ) -> dict:
        claim = _text(claim, "claim", minimum=3, maximum=2000)
        refs = _refs(evidence_refs)
        stamp = self._stamp(now or datetime.now(UTC))
        with self.engine.begin() if connection is None else nullcontext(connection) as conn:
            session = self._session(conn, session_id)
            self._require_open(session, "add a statement")
            if type(agent_id) is not AgentId or str(agent_id) not in session["participants"]:
                raise DiscussionRejected("only declared participants may contribute")
            round_no = session["round_no"]
            used = conn.exec_driver_sql(
                "SELECT COUNT(*) FROM m04_discussion_statements WHERE session_id=? AND round_no=?",
                (session_id, round_no),
            ).scalar_one()
            if used >= MAX_STATEMENTS_PER_ROUND:
                raise DiscussionRejected("round statement limit reached")
            statement_id = f"statement-{uuid.uuid4().hex}"
            conn.exec_driver_sql(
                "INSERT INTO m04_discussion_statements(statement_id,session_id,round_no,agent_id,"
                "claim,evidence_refs,signature,created_at) VALUES(?,?,?,?,?,?,?,?)",
                (
                    statement_id,
                    session_id,
                    round_no,
                    str(agent_id),
                    claim,
                    json.dumps(refs),
                    _signature(claim),
                    stamp,
                ),
            )
            version = session["event_version"] + 1
            conn.exec_driver_sql(
                "UPDATE m04_discussion_sessions SET event_version=?,updated_at=? WHERE session_id=?",
                (version, stamp, session_id),
            )
            self._emit(
                conn,
                session_id,
                version,
                "synthetic.discussion.statement",
                {
                    "statement_id": statement_id,
                    "round": round_no,
                    "agent_id": str(agent_id),
                    "claim": claim,
                    "evidence_refs": list(refs),
                },
                stamp,
            )
        return {"statement_id": statement_id, "round": round_no, "signature": _signature(claim)}

    def close_round(self, session_id: str, *, now: datetime | None = None) -> dict:
        """Advance one round or block the session when the round added no value."""
        stamp = self._stamp(now or datetime.now(UTC))
        with self.engine.begin() as conn:
            session = self._session(conn, session_id)
            self._require_open(session, "close a round")
            round_no = session["round_no"]
            rows = conn.exec_driver_sql(
                "SELECT evidence_refs,signature FROM m04_discussion_statements"
                " WHERE session_id=? AND round_no=?",
                (session_id, round_no),
            ).all()
            if not rows:
                raise DiscussionRejected("a round cannot close without statements")
            earlier = conn.exec_driver_sql(
                "SELECT evidence_refs,signature FROM m04_discussion_statements"
                " WHERE session_id=? AND round_no<?",
                (session_id, round_no),
            ).all()
            seen_refs = {ref for refs, _ in earlier for ref in json.loads(refs)}
            seen_signatures = {signature for _, signature in earlier}
            fresh_refs = {ref for refs, _ in rows for ref in json.loads(refs)} - seen_refs
            fresh_claims = {signature for _, signature in rows} - seen_signatures
            reason = None
            if round_no >= session["max_rounds"]:
                reason = "ROUND_LIMIT"
            elif not fresh_refs:
                reason = "NO_NEW_EVIDENCE"
            elif not fresh_claims:
                reason = "REPEATED_CONCLUSION"
            version = session["event_version"] + 1
            if reason is not None:
                conn.exec_driver_sql(
                    "UPDATE m04_discussion_sessions SET status='BLOCKED',block_reason=?,"
                    "event_version=?,updated_at=? WHERE session_id=?",
                    (reason, version, stamp, session_id),
                )
                self._emit(
                    conn,
                    session_id,
                    version,
                    "synthetic.discussion.blocked",
                    {
                        "reason": reason,
                        "round": round_no,
                    },
                    stamp,
                )
            else:
                conn.exec_driver_sql(
                    "UPDATE m04_discussion_sessions SET round_no=?,event_version=?,updated_at=?"
                    " WHERE session_id=?",
                    (round_no + 1, version, stamp, session_id),
                )
                self._emit(
                    conn,
                    session_id,
                    version,
                    "synthetic.discussion.round_closed",
                    {
                        "round": round_no,
                        "new_evidence": sorted(fresh_refs),
                    },
                    stamp,
                )
        return self.load(session_id)

    def conclude(
        self,
        session_id: str,
        *,
        coordinator: AgentId,
        conclusion: str,
        work_type: WorkType | None = None,
        dissent: tuple[str, ...] = (),
        now: datetime | None = None,
        connection: Connection | None = None,
    ) -> dict:
        """Record the research conclusion and, when requested, a structured task draft."""
        conclusion = _text(conclusion, "conclusion", minimum=3, maximum=2000)
        if coordinator is not AgentId.A00:
            raise DiscussionRejected("only the coordinator may close a discussion")
        if work_type is not None and type(work_type) is not WorkType:
            raise DiscussionRejected("typed work type required for a task draft")
        if connection is not None and work_type is not None:
            raise DiscussionRejected("transactional discussion leaves task creation to its caller")
        if not isinstance(dissent, (tuple, list)):
            raise DiscussionRejected("dissent must list recorded statement identifiers")
        moment = now or datetime.now(UTC)
        stamp = self._stamp(moment)
        with self.engine.begin() if connection is None else nullcontext(connection) as conn:
            session = self._session(conn, session_id)
            if session["status"] not in (DiscussionStatus.OPEN, DiscussionStatus.BLOCKED):
                raise DiscussionRejected("discussion is already closed")
            recorded = {
                row[0]: row[1]
                for row in conn.exec_driver_sql(
                    "SELECT statement_id,agent_id FROM m04_discussion_statements"
                    " WHERE session_id=?",
                    (session_id,),
                ).all()
            }
            if any(statement not in recorded for statement in dissent):
                raise DiscussionRejected("dissent must reference statements from this session")
            task = None
            if work_type is not None:
                task_id = f"discussion-task-{uuid.uuid4().hex}"
                assignment = route_task(task_id, work_type)
                conn.exec_driver_sql(
                    "INSERT INTO m04_discussion_tasks(task_id,session_id,work_type,"
                    "owner_agent_id,dissent,created_at) VALUES(?,?,?,?,?,?)",
                    (
                        task_id,
                        session_id,
                        str(work_type),
                        str(assignment.agent_id),
                        json.dumps(list(dissent)),
                        stamp,
                    ),
                )
                task = {
                    "task_id": task_id,
                    "work_type": str(work_type),
                    "owner_agent_id": str(assignment.agent_id),
                }
            version = session["event_version"] + 1
            conn.exec_driver_sql(
                "UPDATE m04_discussion_sessions SET status='CONCLUDED',conclusion=?,"
                "event_version=?,updated_at=? WHERE session_id=?",
                (conclusion, version, stamp, session_id),
            )
            self._emit(
                conn,
                session_id,
                version,
                "synthetic.discussion.concluded",
                {
                    "conclusion": conclusion,
                    "dissent": list(dissent),
                    "task": task,
                },
                stamp,
            )
            result = self.load(session_id, conn=conn)
        result["task"] = task
        if task is not None and self.journal is not None:
            # The journal task is a durable research task, not a permission to run.
            created = self.journal.create(
                task["task_id"],
                max_attempts=3,
                lease_duration=300,
                retry_delay=30,
                now=int(moment.timestamp()),
                priority=_PRIORITY_BY_WORK[work_type],
                dedupe_key=f"discussion:{session_id}",
            )
            task["journal_state"] = str(created.state)
        return result

    def abandon(
        self, session_id: str, *, coordinator: AgentId, reason: str, now: datetime | None = None
    ) -> dict:
        reason = _text(reason, "reason", minimum=3, maximum=500)
        if coordinator is not AgentId.A00:
            raise DiscussionRejected("only the coordinator may abandon a discussion")
        stamp = self._stamp(now or datetime.now(UTC))
        with self.engine.begin() as conn:
            session = self._session(conn, session_id)
            if session["status"] in (DiscussionStatus.CONCLUDED, DiscussionStatus.ABANDONED):
                raise DiscussionRejected("discussion is already closed")
            version = session["event_version"] + 1
            conn.exec_driver_sql(
                "UPDATE m04_discussion_sessions SET status='ABANDONED',block_reason=?,"
                "event_version=?,updated_at=? WHERE session_id=?",
                (reason, version, stamp, session_id),
            )
            self._emit(
                conn,
                session_id,
                version,
                "synthetic.discussion.abandoned",
                {
                    "reason": reason,
                },
                stamp,
            )
        return self.load(session_id)

    # -- reads -------------------------------------------------------------
    def load(self, session_id: str, *, conn=None) -> dict:
        if conn is None:
            with self.engine.connect() as connection:
                return self.load(session_id, conn=connection)
        row = conn.exec_driver_sql(
            "SELECT session_id,topic,goal,end_condition,max_rounds,round_no,status,"
            "block_reason,conclusion FROM m04_discussion_sessions WHERE session_id=?",
            (session_id,),
        ).first()
        if row is None:
            raise DiscussionRejected("unknown discussion session")
        participants = {
            item[0]
            for item in conn.exec_driver_sql(
                "SELECT agent_id FROM m04_discussion_participants WHERE session_id=?",
                (session_id,),
            ).all()
        }
        statements = [
            {
                "statement_id": item[0],
                "round": item[1],
                "agent_id": item[2],
                "claim": item[3],
                "evidence_refs": json.loads(item[4]),
            }
            for item in conn.exec_driver_sql(
                "SELECT statement_id,round_no,agent_id,claim,evidence_refs"
                " FROM m04_discussion_statements WHERE session_id=? ORDER BY round_no,rowid",
                (session_id,),
            ).all()
        ]
        return {
            "session_id": row[0],
            "topic": row[1],
            "goal": row[2],
            "end_condition": row[3],
            "max_rounds": row[4],
            "round": row[5],
            "status": DiscussionStatus(row[6]),
            "block_reason": row[7],
            "conclusion": row[8],
            "participants": participants,
            "statements": statements,
        }

    # -- internals ---------------------------------------------------------
    @staticmethod
    def _stamp(now: datetime) -> str:
        if not isinstance(now, datetime) or now.utcoffset() is None:
            raise DiscussionRejected("timezone-aware timestamp required")
        return now.astimezone(UTC).isoformat(timespec="microseconds")

    def _session(self, conn, session_id: str) -> dict:
        row = conn.exec_driver_sql(
            "SELECT status,round_no,max_rounds,event_version,block_reason"
            " FROM m04_discussion_sessions WHERE session_id=?",
            (session_id,),
        ).first()
        if row is None:
            raise DiscussionRejected("unknown discussion session")
        participants = {
            item[0]
            for item in conn.exec_driver_sql(
                "SELECT agent_id FROM m04_discussion_participants WHERE session_id=?",
                (session_id,),
            ).all()
        }
        return {
            "status": DiscussionStatus(row[0]),
            "round_no": row[1],
            "max_rounds": row[2],
            "event_version": row[3],
            "block_reason": row[4],
            "participants": participants,
        }

    @staticmethod
    def _require_open(session: dict, action: str) -> None:
        if session["status"] is DiscussionStatus.BLOCKED:
            raise DiscussionBlocked(
                f"cannot {action}: discussion is blocked by {session.get('block_reason') or 'policy'} "
                "and needs the coordinator to re-evaluate"
            )
        if session["status"] is not DiscussionStatus.OPEN:
            raise DiscussionRejected(f"cannot {action}: discussion is already closed")

    def _emit(
        self, conn, session_id: str, version: int, event_type: str, payload: dict, stamp: str
    ) -> None:
        OutboxStore.append(
            conn,
            Event(
                event_id=f"discussion-event-{uuid.uuid4().hex}",
                aggregate_id=f"synthetic-discussion:{session_id}",
                aggregate_version=version,
                event_type=event_type,
                payload=payload,
                created_at=datetime.fromisoformat(stamp),
            ),
        )


def resolve_dissent(
    *, action: str, evidence: tuple[str, ...], objections: tuple[dict, ...]
) -> dict:
    """At most one evidenced dissent per control role, with no authority to widen a grant."""
    if (
        type(action) is not str
        or action not in ("REPLICATE", "WAIT_NEW_DATA", "STOP")
        or type(evidence) is not tuple
        or len(evidence) > MAX_EVIDENCE_REFS
        or not all(type(ref) is str and re.fullmatch("[a-f0-9]{64}", ref) for ref in evidence)
        or len(set(evidence)) != len(evidence)
        or type(objections) is not tuple
        or len(objections) > 2
    ):
        raise DiscussionRejected("invalid decision, evidence or objection bounds")
    heard = set()
    records = []
    for obj in objections:
        if (
            type(obj) is not dict
            or set(obj) != {"owner", "evidence", "reason"}
            or type(obj["owner"]) is not str
            or obj["owner"] not in ("A06", "A07")
            or obj["owner"] in heard
            or type(obj["evidence"]) is not str
            or obj["evidence"] not in evidence
        ):
            raise DiscussionRejected("dissent requires a distinct reviewer and known evidence")
        reason = _text(obj["reason"], "reason", minimum=1, maximum=200)
        records.append({**obj, "reason": reason})
        heard.add(obj["owner"])
    changed = bool(heard) and action != "STOP"
    return {"action": "STOP" if changed else action, "changed": changed, "objections": records}
