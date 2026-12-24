"""Persistent public group chat core for the synthetic runtime (M14 / CHAT core).

Implements the single public room ``QUANT-PUBLIC``: server-verified senders, durable
messages, twelve structured card types, mentions with targeted deliveries, research
topics, cross-module references and history search. It never calls a model, executes
tools or grants permissions; the host resolves the caller's credential into a
``Sender`` before posting.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    delete,
    func,
    insert,
    select,
    update,
)
from sqlalchemy.engine import Connection

from poc.events.store import Event, OutboxStore, outbox
from poc.scheduler.agent_roster import AgentId, validate_roles

ROOM_ID = "QUANT-PUBLIC"
ROOM_NAME = "AI 量化研发公共群聊"
MAX_CONTENT = 4000
MAX_REFERENCES = 32
MAX_LIMIT = 200
ALL_MENTION = "ALL"

_MEMBER_AGENT = re.compile(r"A\d\d")
_MEMBER_HUMAN = re.compile(r"HUMAN-[A-Z0-9-]{1,32}")
_MENTION_TOKEN = re.compile(r"@(A\d\d|[Aa][Ll][Ll]|所有)")
_OBJECT_TYPE = re.compile(r"[a-z_]{1,32}")
_OBJECT_ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
_PROJECT_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_VERSION = re.compile(r"[A-Za-z0-9_.-]{1,32}")

metadata = MetaData()
rooms_t = Table(
    "chat_rooms",
    metadata,
    Column("room_id", String(32), primary_key=True),
    Column("name", String(128), nullable=False),
    Column("created_at", DateTime, nullable=False),
)
members_t = Table(
    "chat_members",
    metadata,
    Column("member_id", String(64), primary_key=True),
    Column("sender_type", String(16), nullable=False),
    Column("display_name", String(128), nullable=False),
    Column("joined_at", DateTime, nullable=False),
)
topics_t = Table(
    "chat_topics",
    metadata,
    Column("topic_id", String(32), primary_key=True),
    Column("title", String(200), nullable=False),
    Column("project_id", String(64)),
    Column("status", String(24), nullable=False),
    Column("created_at", DateTime, nullable=False),
    Column("updated_at", DateTime, nullable=False),
)
messages_t = Table(
    "chat_messages",
    metadata,
    Column("message_id", String(48), primary_key=True),
    Column("room_id", String(32), nullable=False),
    Column("sequence", Integer, nullable=False),
    Column("sender_id", String(64), nullable=False),
    Column("sender_type", String(16), nullable=False),
    Column("message_type", String(32), nullable=False),
    Column("topic_id", String(32)),
    Column("project_id", String(64)),
    Column("content", Text, nullable=False),
    Column("importance", String(16), nullable=False),
    Column("execution_status", String(16)),
    Column("model_call_id", String(64)),
    Column("created_at", DateTime, nullable=False),
    UniqueConstraint("room_id", "sequence", name="uq_chat_messages_room_sequence"),
)
mentions_t = Table(
    "chat_message_mentions",
    metadata,
    Column("message_id", String(48), primary_key=True),
    Column("target_id", String(64), primary_key=True),
)
references_t = Table(
    "chat_message_references",
    metadata,
    Column("message_id", String(48), primary_key=True),
    Column("object_type", String(32), primary_key=True),
    Column("object_id", String(64), primary_key=True),
    Column("strategy_version", String(32)),
)
cards_t = Table(
    "chat_message_cards",
    metadata,
    Column("message_id", String(48), primary_key=True),
    Column("card", JSON, nullable=False),
)
deliveries_t = Table(
    "chat_message_deliveries",
    metadata,
    Column("message_id", String(48), primary_key=True),
    Column("recipient_id", String(64), primary_key=True),
    Column("delivered_at", DateTime),
)
read_state_t = Table(
    "chat_read_state",
    metadata,
    Column("member_id", String(64), primary_key=True),
    Column("room_id", String(32), primary_key=True),
    Column("last_read_sequence", Integer, nullable=False),
    Column("updated_at", DateTime, nullable=False),
)


class ChatRejected(ValueError):
    """The message, member or query violates the public chat contract."""


class SenderType(StrEnum):
    HUMAN = "human"
    AGENT = "agent"
    SYSTEM = "system"


class MessageType(StrEnum):
    TEXT = "text"
    OPPORTUNITY_CARD = "opportunity_card"
    HYPOTHESIS_CARD = "hypothesis_card"
    TASK_CARD = "task_card"
    STRATEGY_CARD = "strategy_card"
    EXPERIMENT_CARD = "experiment_card"
    EVALUATION_CARD = "evaluation_card"
    AUDIT_CARD = "audit_card"
    APPROVAL_CARD = "approval_card"
    INCIDENT_CARD = "incident_card"
    KNOWLEDGE_CARD = "knowledge_card"
    CONTROL_CARD = "control_card"


class Importance(StrEnum):
    NORMAL = "normal"
    IMPORTANT = "important"
    URGENT = "urgent"


class TopicStatus(StrEnum):
    DISCUSSING = "discussing"
    WAITING_VALIDATION = "waiting_validation"
    CONCLUDED = "concluded"
    CLOSED = "closed"


class ExecutionStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


_CARD_FIELDS: dict[MessageType, tuple[str, ...]] = {
    MessageType.OPPORTUNITY_CARD: ("opportunity_id", "score"),
    MessageType.HYPOTHESIS_CARD: ("hypothesis_id", "falsification"),
    MessageType.TASK_CARD: ("task_id", "owner", "status"),
    MessageType.STRATEGY_CARD: ("strategy_id", "version", "stage"),
    MessageType.EXPERIMENT_CARD: ("experiment_id", "status"),
    MessageType.EVALUATION_CARD: ("target_id", "verdict"),
    MessageType.AUDIT_CARD: ("audit_id", "status"),
    MessageType.APPROVAL_CARD: ("approval_id", "status"),
    MessageType.INCIDENT_CARD: ("severity", "summary"),
    MessageType.KNOWLEDGE_CARD: ("knowledge_id", "status"),
    MessageType.CONTROL_CARD: ("command_id", "result"),
}


@dataclass(frozen=True, slots=True)
class Reference:
    object_type: str
    object_id: str
    strategy_version: str | None = None

    def as_dict(self) -> dict:
        return {
            "object_type": self.object_type,
            "object_id": self.object_id,
            "strategy_version": self.strategy_version,
        }


@dataclass(frozen=True, slots=True)
class Sender:
    """A host-verified chat member; construct only from a resolved credential."""

    member_id: str
    sender_type: SenderType

    @classmethod
    def agent(cls, agent_id: AgentId) -> Sender:
        if type(agent_id) is not AgentId:
            raise ChatRejected("typed agent identity required")
        return cls(agent_id.value, SenderType.AGENT)

    @classmethod
    def human(cls, member_id: str) -> Sender:
        if type(member_id) is not str or not _MEMBER_HUMAN.fullmatch(member_id):
            raise ChatRejected("human member ID must match HUMAN-[A-Z0-9-]{1,32}")
        return cls(member_id, SenderType.HUMAN)

    @classmethod
    def system(cls) -> Sender:
        return cls("SYSTEM", SenderType.SYSTEM)


def _now(value: datetime | None) -> datetime:
    stamp = value if value is not None else datetime.now(UTC)
    if not isinstance(stamp, datetime) or stamp.utcoffset() is None:
        raise ChatRejected("timezone-aware timestamp required")
    return stamp.astimezone(UTC).replace(tzinfo=None)


def _iso(value: datetime) -> str:
    return value.replace(tzinfo=UTC).isoformat()


def _text(value: object, name: str, *, minimum: int, maximum: int) -> str:
    if not isinstance(value, str) or not minimum <= len(value.strip()) <= maximum:
        raise ChatRejected(f"{name} must contain {minimum}-{maximum} characters")
    return value.strip()


def _typed_enum(value: object, enum_cls: type, name: str):
    if type(value) is not enum_cls:
        raise ChatRejected(f"typed {name} required")
    return value


def _coerce(value: object, enum_cls: type, name: str):
    if value is None or type(value) is enum_cls:
        return value
    if isinstance(value, str):
        try:
            return enum_cls(value)
        except ValueError:
            pass
    raise ChatRejected(f"invalid {name}")


class PublicChat:
    """Durable, restart-safe single-public-room chat store."""

    def __init__(self, database: Path):
        self.database = str(database)
        self.engine = create_engine(f"sqlite+pysqlite:///{self.database}")
        self.outbox = OutboxStore(self.engine)
        self.outbox.initialize()
        metadata.create_all(self.engine)
        validate_roles()
        with self.engine.begin() as conn:
            stamp = _now(None)
            if (
                conn.execute(select(rooms_t.c.room_id).where(rooms_t.c.room_id == ROOM_ID)).first()
                is None
            ):
                conn.execute(
                    insert(rooms_t).values(room_id=ROOM_ID, name=ROOM_NAME, created_at=stamp)
                )
            for agent_id in sorted(AgentId):
                self._ensure_member(
                    conn, agent_id.value, SenderType.AGENT, f"{agent_id.value} Agent", stamp
                )
            self._ensure_member(conn, "SYSTEM", SenderType.SYSTEM, "System", stamp)

    @staticmethod
    def _ensure_member(
        conn: Connection,
        member_id: str,
        sender_type: SenderType,
        display_name: str,
        stamp: datetime,
    ) -> None:
        if (
            conn.execute(
                select(members_t.c.member_id).where(members_t.c.member_id == member_id)
            ).first()
            is None
        ):
            conn.execute(
                insert(members_t).values(
                    member_id=member_id,
                    sender_type=sender_type.value,
                    display_name=display_name,
                    joined_at=stamp,
                )
            )

    # -- membership ---------------------------------------------------------
    def join_human(self, member_id: str, display_name: str, *, now: datetime | None = None) -> dict:
        if type(member_id) is not str or not _MEMBER_HUMAN.fullmatch(member_id):
            raise ChatRejected("human member ID must match HUMAN-[A-Z0-9-]{1,32}")
        display_name = _text(display_name, "display name", minimum=1, maximum=64)
        stamp = _now(now)
        with self.engine.begin() as conn:
            self._ensure_member(conn, member_id, SenderType.HUMAN, display_name, stamp)
        return {
            "member_id": member_id,
            "sender_type": SenderType.HUMAN,
            "display_name": display_name,
        }

    def members(self) -> list[dict]:
        with self.engine.connect() as conn:
            rows = conn.execute(select(members_t).order_by(members_t.c.member_id)).all()
        return [
            {
                "member_id": row.member_id,
                "sender_type": SenderType(row.sender_type),
                "display_name": row.display_name,
            }
            for row in rows
        ]

    def room(self) -> dict:
        with self.engine.connect() as conn:
            row = conn.execute(select(rooms_t).where(rooms_t.c.room_id == ROOM_ID)).one()
        return {"room_id": row.room_id, "name": row.name, "created_at": _iso(row.created_at)}

    # -- topics -------------------------------------------------------------
    def create_topic(
        self,
        title: str,
        *,
        project_id: str | None = None,
        topic_id: str | None = None,
        status: TopicStatus = TopicStatus.DISCUSSING,
        now: datetime | None = None,
    ) -> dict:
        title = _text(title, "topic title", minimum=3, maximum=200)
        if type(status) is not TopicStatus:
            raise ChatRejected("typed topic status required")
        if project_id is not None and (
            not isinstance(project_id, str) or not _PROJECT_ID.fullmatch(project_id)
        ):
            raise ChatRejected("invalid project identifier")
        stamp = _now(now)
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            if topic_id is None:
                count = conn.execute(select(func.count()).select_from(topics_t)).scalar_one()
                topic_id = f"TOPIC-{count + 1:03d}"
            elif not isinstance(topic_id, str) or not re.fullmatch(r"TOPIC-\d{3}", topic_id):
                raise ChatRejected("topic ID must match TOPIC-NNN")
            if conn.execute(
                select(topics_t.c.topic_id).where(topics_t.c.topic_id == topic_id)
            ).first():
                raise ChatRejected("topic ID already exists")
            conn.execute(
                insert(topics_t).values(
                    topic_id=topic_id,
                    title=title,
                    project_id=project_id,
                    status=status.value,
                    created_at=stamp,
                    updated_at=stamp,
                )
            )
            return self._topic(conn, topic_id)

    def set_topic_status(
        self, topic_id: str, status: TopicStatus, *, now: datetime | None = None
    ) -> dict:
        if type(status) is not TopicStatus:
            raise ChatRejected("typed topic status required")
        stamp = _now(now)
        with self.engine.begin() as conn:
            result = conn.execute(
                update(topics_t)
                .where(topics_t.c.topic_id == topic_id)
                .values(status=status.value, updated_at=stamp)
            )
            if result.rowcount != 1:
                raise ChatRejected("unknown topic")
            return self._topic(conn, topic_id)

    def topics(
        self, *, project_id: str | None = None, status: TopicStatus | None = None
    ) -> list[dict]:
        if status is not None and type(status) is not TopicStatus:
            raise ChatRejected("typed topic status required")
        query = select(topics_t).order_by(topics_t.c.topic_id)
        if project_id is not None:
            query = query.where(topics_t.c.project_id == project_id)
        if status is not None:
            query = query.where(topics_t.c.status == status.value)
        with self.engine.connect() as conn:
            rows = conn.execute(query).all()
            return [self._topic(conn, row.topic_id) for row in rows]

    def _topic(self, conn: Connection, topic_id: str) -> dict:
        row = conn.execute(select(topics_t).where(topics_t.c.topic_id == topic_id)).first()
        if row is None:
            raise ChatRejected("unknown topic")
        count = conn.execute(
            select(func.count()).select_from(messages_t).where(messages_t.c.topic_id == topic_id)
        ).scalar_one()
        return {
            "topic_id": row.topic_id,
            "title": row.title,
            "project_id": row.project_id,
            "status": TopicStatus(row.status),
            "message_count": count,
            "created_at": _iso(row.created_at),
            "updated_at": _iso(row.updated_at),
        }

    # -- posting ------------------------------------------------------------
    def post(
        self,
        sender: Sender,
        content: str,
        *,
        message_type: MessageType = MessageType.TEXT,
        mentions: tuple[str, ...] = (),
        references: tuple[Reference, ...] = (),
        topic_id: str | None = None,
        project_id: str | None = None,
        card: dict | None = None,
        importance: Importance = Importance.NORMAL,
        execution_status: ExecutionStatus | None = None,
        model_call_id: str | None = None,
        now: datetime | None = None,
    ) -> dict:
        if type(sender) is not Sender or type(sender.sender_type) is not SenderType:
            raise ChatRejected("a server-verified sender is required")
        content = _text(content, "message content", minimum=1, maximum=MAX_CONTENT)
        message_type = _typed_enum(message_type, MessageType, "message type")
        importance = _typed_enum(importance, Importance, "importance")
        if execution_status is not None:
            execution_status = _typed_enum(execution_status, ExecutionStatus, "execution status")
        if not isinstance(mentions, tuple) or any(not isinstance(item, str) for item in mentions):
            raise ChatRejected("mentions must be an immutable tuple of member IDs")
        if not isinstance(references, tuple) or len(references) > MAX_REFERENCES:
            raise ChatRejected(f"at most {MAX_REFERENCES} references are allowed")
        seen_refs: set[tuple[str, str, str | None]] = set()
        for ref in references:
            if type(ref) is not Reference:
                raise ChatRejected("typed references required")
            if not _OBJECT_TYPE.fullmatch(ref.object_type) or not _OBJECT_ID.fullmatch(
                ref.object_id
            ):
                raise ChatRejected("invalid reference identity")
            if ref.strategy_version is not None and not _VERSION.fullmatch(ref.strategy_version):
                raise ChatRejected("invalid strategy version")
            key = (ref.object_type, ref.object_id, ref.strategy_version)
            if key in seen_refs:
                raise ChatRejected("references must be unique")
            seen_refs.add(key)
        if project_id is not None and (
            not isinstance(project_id, str) or not _PROJECT_ID.fullmatch(project_id)
        ):
            raise ChatRejected("invalid project identifier")
        if model_call_id is not None and (
            not isinstance(model_call_id, str) or not _OBJECT_ID.fullmatch(model_call_id)
        ):
            raise ChatRejected("invalid model call identifier")
        card = self._card(message_type, card)
        stamp = _now(now)
        message_id = f"MSG-{uuid.uuid4().hex[:16]}"

        with self.engine.begin() as conn:
            # Reserve the SQLite writer before reading the room and outbox sequence.
            # Two tabs, or a tab and an Agent, can otherwise choose the same number.
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            if (
                conn.execute(
                    select(members_t.c.member_id).where(members_t.c.member_id == sender.member_id)
                ).first()
                is None
            ):
                raise ChatRejected("unknown chat member")
            if (
                topic_id is not None
                and conn.execute(
                    select(topics_t.c.topic_id).where(topics_t.c.topic_id == topic_id)
                ).first()
                is None
            ):
                raise ChatRejected("unknown topic")
            mention_targets = self._resolve_mentions(
                conn=conn, sender=sender, content=content, explicit=mentions
            )
            sequence = (
                conn.execute(
                    select(func.coalesce(func.max(messages_t.c.sequence), 0)).where(
                        messages_t.c.room_id == ROOM_ID
                    )
                ).scalar_one()
                + 1
            )
            conn.execute(
                insert(messages_t).values(
                    message_id=message_id,
                    room_id=ROOM_ID,
                    sequence=sequence,
                    sender_id=sender.member_id,
                    sender_type=sender.sender_type.value,
                    message_type=message_type.value,
                    topic_id=topic_id,
                    project_id=project_id,
                    content=content,
                    importance=importance.value,
                    execution_status=execution_status.value if execution_status else None,
                    model_call_id=model_call_id,
                    created_at=stamp,
                )
            )
            for target in mention_targets:
                conn.execute(insert(mentions_t).values(message_id=message_id, target_id=target))
                if target != sender.member_id:
                    conn.execute(
                        insert(deliveries_t).values(
                            message_id=message_id, recipient_id=target, delivered_at=None
                        )
                    )
            for ref in references:
                conn.execute(
                    insert(references_t).values(
                        message_id=message_id,
                        object_type=ref.object_type,
                        object_id=ref.object_id,
                        strategy_version=ref.strategy_version,
                    )
                )
            if card is not None:
                conn.execute(insert(cards_t).values(message_id=message_id, card=card))
            version = (
                conn.execute(
                    select(func.coalesce(func.max(outbox.c.aggregate_version), 0)).where(
                        outbox.c.aggregate_id == f"chat-room:{ROOM_ID}"
                    )
                ).scalar_one()
                + 1
            )
            OutboxStore.append(
                conn,
                Event(
                    event_id=f"chat-{uuid.uuid4().hex}",
                    aggregate_id=f"chat-room:{ROOM_ID}",
                    aggregate_version=version,
                    event_type="chat.message.posted",
                    payload={
                        "message_id": message_id,
                        "room_id": ROOM_ID,
                        "sequence": sequence,
                        "sender_id": sender.member_id,
                        "sender_type": sender.sender_type.value,
                        "message_type": message_type.value,
                        "topic_id": topic_id,
                        "project_id": project_id,
                        "mentions": list(mention_targets),
                        "references": [ref.as_dict() for ref in references],
                        "importance": importance.value,
                        "created_at": _iso(stamp),
                    },
                    created_at=stamp.replace(tzinfo=UTC),
                ),
            )
            return self._message(conn, message_id)

    def _card(self, message_type: MessageType, card: object) -> dict | None:
        if message_type is MessageType.TEXT:
            if card is not None:
                raise ChatRejected("text messages cannot carry a structured card")
            return None
        if not isinstance(card, dict) or not card:
            raise ChatRejected(f"{message_type.value} messages require a structured card")
        for key, value in card.items():
            if not isinstance(key, str) or not key or len(key) > 64:
                raise ChatRejected("card keys must be short strings")
            if not isinstance(value, (str, int, float, bool)) and value is not None:
                raise ChatRejected("card values must be scalar")
        for field in _CARD_FIELDS[message_type]:
            value = card.get(field)
            if value is None or (isinstance(value, str) and not value.strip()):
                raise ChatRejected(f"card field {field} is required")
            if isinstance(value, str) and len(value) > 512:
                raise ChatRejected(f"card field {field} is too long")
        return {key: card[key] for key in sorted(card)}

    def _resolve_mentions(
        self, *, conn: Connection | None, sender: Sender, content: str, explicit: tuple[str, ...]
    ) -> tuple[str, ...]:
        tokens = {
            ALL_MENTION if match.lower() == "all" or match == "所有" else match
            for match in _MENTION_TOKEN.findall(content)
        }
        for item in explicit:
            stripped = item.strip()
            if not stripped:
                raise ChatRejected("mention targets must be non-empty")
            tokens.add(ALL_MENTION if stripped.lower() == "all" or stripped == "所有" else stripped)
        merged: set[str] = set()
        for item in tokens:
            if item.upper() == ALL_MENTION:
                merged.update(agent.value for agent in AgentId)
                continue
            merged.add(item)
        if conn is None:
            return tuple(sorted(merged))
        known = {
            row[0]
            for row in conn.execute(
                select(members_t.c.member_id).where(members_t.c.member_id.in_(merged))
            ).all()
        }
        unknown = sorted(merged - known)
        if unknown:
            raise ChatRejected(f"unknown mention target: {unknown[0]}")
        return tuple(sorted(merged))

    # -- reading ------------------------------------------------------------
    def _message(self, conn: Connection, message_id: str) -> dict:
        row = conn.execute(select(messages_t).where(messages_t.c.message_id == message_id)).first()
        if row is None:
            raise ChatRejected("unknown message")
        mentions = [
            item[0]
            for item in conn.execute(
                select(mentions_t.c.target_id)
                .where(mentions_t.c.message_id == message_id)
                .order_by(mentions_t.c.target_id)
            ).all()
        ]
        refs = [
            Reference(item.object_type, item.object_id, item.strategy_version)
            for item in conn.execute(
                select(references_t)
                .where(references_t.c.message_id == message_id)
                .order_by(references_t.c.object_type, references_t.c.object_id)
            ).all()
        ]
        card_row = conn.execute(
            select(cards_t.c.card).where(cards_t.c.message_id == message_id)
        ).first()
        return {
            "message_id": row.message_id,
            "room_id": row.room_id,
            "sequence": row.sequence,
            "sender_id": row.sender_id,
            "sender_type": SenderType(row.sender_type),
            "message_type": MessageType(row.message_type),
            "topic_id": row.topic_id,
            "project_id": row.project_id,
            "content": row.content,
            "mentions": tuple(mentions),
            "references": tuple(ref.as_dict() for ref in refs),
            "card": card_row.card if card_row else None,
            "importance": Importance(row.importance),
            "execution_status": ExecutionStatus(row.execution_status)
            if row.execution_status
            else None,
            "model_call_id": row.model_call_id,
            "created_at": _iso(row.created_at),
        }

    def message(self, message_id: str) -> dict:
        """Read one committed message by identifier."""
        with self.engine.connect() as conn:
            return self._message(conn, message_id)

    def messages(
        self,
        *,
        limit: int = 100,
        after_sequence: int | None = None,
        before_sequence: int | None = None,
        latest: bool = False,
        topic_id: str | None = None,
    ) -> list[dict]:
        if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
            raise ChatRejected(f"limit must be between 1 and {MAX_LIMIT}")
        if type(latest) is not bool:
            raise ChatRejected("latest must be a boolean")
        if after_sequence is not None and before_sequence is not None:
            raise ChatRejected("after_sequence and before_sequence cannot be combined")
        if latest and (after_sequence is not None or before_sequence is not None):
            raise ChatRejected("latest cannot be combined with a sequence cursor")
        query = select(messages_t.c.message_id).where(messages_t.c.room_id == ROOM_ID)
        if after_sequence is not None:
            if type(after_sequence) is not int or after_sequence < 0:
                raise ChatRejected("after_sequence must be a non-negative integer")
            query = query.where(messages_t.c.sequence > after_sequence)
        if before_sequence is not None:
            if type(before_sequence) is not int or before_sequence < 0:
                raise ChatRejected("before_sequence must be a non-negative integer")
            query = query.where(messages_t.c.sequence < before_sequence)
        if topic_id is not None:
            query = query.where(messages_t.c.topic_id == topic_id)
        if before_sequence is not None or latest:
            query = query.order_by(messages_t.c.sequence.desc()).limit(limit)
        else:
            query = query.order_by(messages_t.c.sequence).limit(limit)
        with self.engine.connect() as conn:
            ids = [row[0] for row in conn.execute(query).all()]
            if before_sequence is not None or latest:
                ids.reverse()
            return [self._message(conn, message_id) for message_id in ids]

    def search(
        self,
        *,
        keyword: str | None = None,
        sender_id: AgentId | str | None = None,
        mention_of: AgentId | str | None = None,
        project_id: str | None = None,
        strategy_version: str | None = None,
        experiment_id: str | None = None,
        message_type: MessageType | str | None = None,
        topic_id: str | None = None,
        execution_status: ExecutionStatus | str | None = None,
        importance: Importance | str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = MAX_LIMIT,
    ) -> list[dict]:
        # ponytail: keyword/reference filters run in Python over the room's rows;
        # move to an FTS index or reference joins when the room outgrows local scale.
        if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
            raise ChatRejected(f"limit must be between 1 and {MAX_LIMIT}")
        if keyword is not None and (not isinstance(keyword, str) or not keyword.strip()):
            raise ChatRejected("keyword must be a non-empty string")
        sender = sender_id.value if type(sender_id) is AgentId else sender_id
        mentioned = mention_of.value if type(mention_of) is AgentId else mention_of
        message_type = _coerce(message_type, MessageType, "message type")
        importance = _coerce(importance, Importance, "importance")
        execution_status = _coerce(execution_status, ExecutionStatus, "execution status")
        query = select(messages_t.c.message_id).where(messages_t.c.room_id == ROOM_ID)
        if sender is not None:
            query = query.where(messages_t.c.sender_id == sender)
        if project_id is not None:
            query = query.where(messages_t.c.project_id == project_id)
        if topic_id is not None:
            query = query.where(messages_t.c.topic_id == topic_id)
        if message_type is not None:
            query = query.where(messages_t.c.message_type == message_type.value)
        if importance is not None:
            query = query.where(messages_t.c.importance == importance.value)
        if execution_status is not None:
            query = query.where(messages_t.c.execution_status == execution_status.value)
        if since is not None:
            query = query.where(messages_t.c.created_at >= _now(since))
        if until is not None:
            query = query.where(messages_t.c.created_at <= _now(until))
        if mentioned is not None:
            query = query.where(
                messages_t.c.message_id.in_(
                    select(mentions_t.c.message_id).where(mentions_t.c.target_id == mentioned)
                )
            )
        query = query.order_by(messages_t.c.sequence)
        found: list[dict] = []
        with self.engine.connect() as conn:
            for (message_id,) in conn.execute(query).all():
                message = self._message(conn, message_id)
                if (
                    keyword is not None
                    and keyword.strip().casefold() not in message["content"].casefold()
                ):
                    continue
                refs = message["references"]
                if strategy_version is not None and not any(
                    ref["strategy_version"] == strategy_version for ref in refs
                ):
                    continue
                if experiment_id is not None and not any(
                    ref["object_type"] == "experiment" and ref["object_id"] == experiment_id
                    for ref in refs
                ):
                    continue
                found.append(message)
                if len(found) >= limit:
                    break
        return found

    # -- targeted delivery and read state -----------------------------------
    def deliveries(
        self, recipient_id: AgentId | str, *, undelivered_only: bool = True
    ) -> list[dict]:
        recipient = recipient_id.value if type(recipient_id) is AgentId else recipient_id
        query = (
            select(deliveries_t.c.message_id)
            .join(messages_t, messages_t.c.message_id == deliveries_t.c.message_id)
            .where(deliveries_t.c.recipient_id == recipient)
        )
        if undelivered_only:
            query = query.where(deliveries_t.c.delivered_at.is_(None))
        query = query.order_by(messages_t.c.sequence)
        with self.engine.connect() as conn:
            ids = [row[0] for row in conn.execute(query).all()]
            return [self._message(conn, message_id) for message_id in ids]

    def acknowledge_delivery(
        self, recipient_id: AgentId | str, message_id: str, *, now: datetime | None = None
    ) -> None:
        recipient = recipient_id.value if type(recipient_id) is AgentId else recipient_id
        stamp = _now(now)
        with self.engine.begin() as conn:
            result = conn.execute(
                update(deliveries_t)
                .where(
                    deliveries_t.c.recipient_id == recipient,
                    deliveries_t.c.message_id == message_id,
                    deliveries_t.c.delivered_at.is_(None),
                )
                .values(delivered_at=stamp)
            )
            if result.rowcount == 0:
                raise ChatRejected("no undelivered matching message for this member")

    def mark_read(
        self, member_id: AgentId | str, sequence: int, *, now: datetime | None = None
    ) -> None:
        member = member_id.value if type(member_id) is AgentId else member_id
        if type(sequence) is not int or sequence < 0:
            raise ChatRejected("sequence must be a non-negative integer")
        stamp = _now(now)
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            if (
                conn.execute(
                    select(members_t.c.member_id).where(members_t.c.member_id == member)
                ).first()
                is None
            ):
                raise ChatRejected("unknown chat member")
            existing = conn.execute(
                select(read_state_t.c.last_read_sequence).where(
                    read_state_t.c.member_id == member,
                    read_state_t.c.room_id == ROOM_ID,
                )
            ).first()
            if existing is None:
                conn.execute(
                    insert(read_state_t).values(
                        member_id=member,
                        room_id=ROOM_ID,
                        last_read_sequence=sequence,
                        updated_at=stamp,
                    )
                )
            elif sequence > existing[0]:
                conn.execute(
                    update(read_state_t)
                    .where(read_state_t.c.member_id == member, read_state_t.c.room_id == ROOM_ID)
                    .values(last_read_sequence=sequence, updated_at=stamp)
                )

    def unread(self, member_id: AgentId | str, *, limit: int = MAX_LIMIT) -> list[dict]:
        member = member_id.value if type(member_id) is AgentId else member_id
        if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
            raise ChatRejected(f"limit must be between 1 and {MAX_LIMIT}")
        with self.engine.connect() as conn:
            state = conn.execute(
                select(read_state_t.c.last_read_sequence).where(
                    read_state_t.c.member_id == member,
                    read_state_t.c.room_id == ROOM_ID,
                )
            ).first()
            last_read = state[0] if state else 0
            query = (
                select(messages_t.c.message_id)
                .where(
                    messages_t.c.room_id == ROOM_ID,
                    messages_t.c.sequence > last_read,
                    messages_t.c.sender_id != member,
                )
                .order_by(messages_t.c.sequence)
                .limit(limit)
            )
            ids = [row[0] for row in conn.execute(query).all()]
            return [self._message(conn, message_id) for message_id in ids]

    def clear_read_state(self, member_id: AgentId | str) -> None:
        member = member_id.value if type(member_id) is AgentId else member_id
        with self.engine.begin() as conn:
            conn.execute(delete(read_state_t).where(read_state_t.c.member_id == member))


__all__ = [
    "ALL_MENTION",
    "MAX_CONTENT",
    "MAX_LIMIT",
    "MAX_REFERENCES",
    "ROOM_ID",
    "ChatRejected",
    "ExecutionStatus",
    "Importance",
    "MessageType",
    "PublicChat",
    "Reference",
    "Sender",
    "SenderType",
    "TopicStatus",
]
