"""Local research topic and hypothesis ledger with deterministic duplicate checks.

A human-specified research topic is stored once with its hypothesis and provenance.
Registration is local-only and deterministic: there is no model call, no remote
service and no formal research qualification implied.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

SOURCE_HUMAN = "human"
DEFAULT_METHOD = "fixed-threshold"
_COLUMNS = (
    "hypothesis_id, topic, topic_key, symbol, timeframe, hypothesis, hypothesis_key, "
    "rationale, method, source, created_at"
)


class ResearchTopicRejected(ValueError):
    """The research topic cannot be registered or checked as supplied."""


class DuplicateResearchHypothesis(ResearchTopicRejected):
    """The same normalized hypothesis already exists for this symbol and timeframe."""


@dataclass(frozen=True, slots=True)
class ResearchTopic:
    hypothesis_id: str
    topic: str
    topic_key: str
    symbol: str
    timeframe: str
    hypothesis: str
    hypothesis_key: str
    rationale: str
    method: str
    source: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class DuplicateMatch:
    record: ResearchTopic
    reason: str


@dataclass(frozen=True, slots=True)
class DuplicateCheck:
    duplicates: tuple[DuplicateMatch, ...]
    related: tuple[DuplicateMatch, ...]

    @property
    def ok(self) -> bool:
        return not self.duplicates


def _clean_text(value: object, label: str, *, max_length: int, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ResearchTopicRejected(f"{label} must be a string")
    if any(ord(ch) < 32 for ch in value):
        raise ResearchTopicRejected(f"{label} must not contain control characters")
    cleaned = " ".join(value.split())
    if not cleaned and not allow_empty:
        raise ResearchTopicRejected(f"{label} must not be empty")
    if len(cleaned) > max_length:
        raise ResearchTopicRejected(f"{label} must be at most {max_length} characters")
    return cleaned


def _key(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    kept = "".join(
        ch for ch in normalized if not ch.isspace() and not unicodedata.category(ch).startswith("P")
    )
    if not kept:
        raise ResearchTopicRejected("text has no comparable content")
    return kept


def _symbol(value: object) -> str:
    cleaned = _clean_text(value, "symbol", max_length=32)
    if re.fullmatch(r"[A-Za-z0-9._-]{1,32}", cleaned) is None:
        raise ResearchTopicRejected(
            "symbol must be a code of letters, digits, dot, dash or underscore"
        )
    return cleaned.upper()


def _timeframe(value: object) -> str:
    cleaned = _clean_text(value, "timeframe", max_length=16).lower()
    if re.fullmatch(r"[a-z0-9_-]{1,16}", cleaned) is None:
        raise ResearchTopicRejected("timeframe must be a short code such as 1d")
    return cleaned


def _method(value: object) -> str:
    cleaned = _clean_text(value, "method", max_length=64).lower()
    if re.fullmatch(r"[a-z0-9._-]{1,64}", cleaned) is None:
        raise ResearchTopicRejected("method must be a short code")
    return cleaned


def _timestamp(value: object) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ResearchTopicRejected("timezone-aware creation time required")
    return value.astimezone(UTC)


def _hypothesis_id(topic_key: str, symbol: str, timeframe: str, hypothesis_key: str) -> str:
    payload = json.dumps(
        [topic_key, symbol, timeframe, hypothesis_key],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return f"HYP-{sha256(payload.encode('utf-8')).hexdigest()[:12].upper()}"


@dataclass(frozen=True, slots=True)
class _TopicFields:
    topic: str
    topic_key: str
    symbol: str
    timeframe: str
    hypothesis: str
    hypothesis_key: str
    rationale: str
    method: str


def _fields(
    *,
    topic: object,
    symbol: object,
    timeframe: object,
    hypothesis: object,
    rationale: object = "",
    method: object = DEFAULT_METHOD,
) -> _TopicFields:
    topic_clean = _clean_text(topic, "topic", max_length=120)
    hypothesis_clean = _clean_text(hypothesis, "hypothesis", max_length=500)
    return _TopicFields(
        topic=topic_clean,
        topic_key=_key(topic_clean),
        symbol=_symbol(symbol),
        timeframe=_timeframe(timeframe),
        hypothesis=hypothesis_clean,
        hypothesis_key=_key(hypothesis_clean),
        rationale=_clean_text(rationale, "rationale", max_length=1000, allow_empty=True),
        method=_method(method),
    )


def _record(row: tuple[object, ...]) -> ResearchTopic:
    return ResearchTopic(
        hypothesis_id=str(row[0]),
        topic=str(row[1]),
        topic_key=str(row[2]),
        symbol=str(row[3]),
        timeframe=str(row[4]),
        hypothesis=str(row[5]),
        hypothesis_key=str(row[6]),
        rationale=str(row[7]),
        method=str(row[8]),
        source=str(row[9]),
        created_at=datetime.fromisoformat(str(row[10])),
    )


class LocalResearchTopicStore:
    """Append-only local SQLite ledger of human-specified research topics."""

    def __init__(self, path: Path) -> None:
        if not isinstance(path, Path):
            raise ResearchTopicRejected("store path must be a Path")
        self._path = path
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS local_research_topics (
                    hypothesis_id TEXT PRIMARY KEY NOT NULL,
                    topic TEXT NOT NULL,
                    topic_key TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    hypothesis TEXT NOT NULL,
                    hypothesis_key TEXT NOT NULL,
                    rationale TEXT NOT NULL,
                    method TEXT NOT NULL,
                    source TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS local_research_topic_scope "
                "ON local_research_topics (symbol, timeframe, created_at, hypothesis_id)"
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._path)
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def get(self, hypothesis_id: str) -> ResearchTopic:
        if not isinstance(hypothesis_id, str) or not hypothesis_id:
            raise ResearchTopicRejected("hypothesis id required")
        with closing(self._connect()) as conn:
            row = conn.execute(
                f"SELECT {_COLUMNS} FROM local_research_topics WHERE hypothesis_id = ?",
                (hypothesis_id,),
            ).fetchone()
        if row is None:
            raise KeyError(hypothesis_id)
        return _record(row)

    def list_topics(self) -> tuple[ResearchTopic, ...]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                f"SELECT {_COLUMNS} FROM local_research_topics ORDER BY created_at, hypothesis_id"
            ).fetchall()
        return tuple(_record(row) for row in rows)

    def _same_scope(self, symbol: str, timeframe: str) -> tuple[ResearchTopic, ...]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                f"SELECT {_COLUMNS} FROM local_research_topics "
                "WHERE symbol = ? AND timeframe = ? ORDER BY created_at, hypothesis_id",
                (symbol, timeframe),
            ).fetchall()
        return tuple(_record(row) for row in rows)

    def _insert(self, record: ResearchTopic) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO local_research_topics "
                "(hypothesis_id, topic, topic_key, symbol, timeframe, hypothesis, "
                "hypothesis_key, rationale, method, source, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    record.hypothesis_id,
                    record.topic,
                    record.topic_key,
                    record.symbol,
                    record.timeframe,
                    record.hypothesis,
                    record.hypothesis_key,
                    record.rationale,
                    record.method,
                    record.source,
                    record.created_at.isoformat(timespec="microseconds"),
                ),
            )


def check_topic_duplicates(
    store: LocalResearchTopicStore,
    *,
    topic: str,
    symbol: str,
    timeframe: str,
    hypothesis: str,
) -> DuplicateCheck:
    """Return same-hypothesis duplicates and same-topic related records."""
    fields = _fields(
        topic=topic,
        symbol=symbol,
        timeframe=timeframe,
        hypothesis=hypothesis,
    )
    duplicates: list[DuplicateMatch] = []
    related: list[DuplicateMatch] = []
    for record in store._same_scope(fields.symbol, fields.timeframe):
        if record.hypothesis_key == fields.hypothesis_key:
            duplicates.append(DuplicateMatch(record, "same_hypothesis"))
        elif record.topic_key == fields.topic_key:
            related.append(DuplicateMatch(record, "same_topic"))
    return DuplicateCheck(tuple(duplicates), tuple(related))


def register_human_topic(
    store: LocalResearchTopicStore,
    *,
    topic: str,
    symbol: str,
    hypothesis: str,
    timeframe: str = "1d",
    rationale: str = "",
    method: str = DEFAULT_METHOD,
    created_at: datetime | None = None,
) -> tuple[ResearchTopic, bool]:
    """Register a human-specified topic/hypothesis; returns (record, created)."""
    fields = _fields(
        topic=topic,
        symbol=symbol,
        timeframe=timeframe,
        hypothesis=hypothesis,
        rationale=rationale,
        method=method,
    )
    moment = _timestamp(created_at)
    hypothesis_id = _hypothesis_id(
        fields.topic_key, fields.symbol, fields.timeframe, fields.hypothesis_key
    )
    try:
        existing = store.get(hypothesis_id)
    except KeyError:
        existing = None
    if existing is not None:
        same = (
            existing.topic_key == fields.topic_key
            and existing.hypothesis_key == fields.hypothesis_key
            and existing.symbol == fields.symbol
            and existing.timeframe == fields.timeframe
            and existing.rationale == fields.rationale
            and existing.method == fields.method
            and existing.source == SOURCE_HUMAN
        )
        if not same:
            raise ResearchTopicRejected("existing research topic differs")
        return existing, False

    duplicates = [
        match
        for match in check_topic_duplicates(
            store,
            topic=fields.topic,
            symbol=fields.symbol,
            timeframe=fields.timeframe,
            hypothesis=fields.hypothesis,
        ).duplicates
        if match.record.hypothesis_id != hypothesis_id
    ]
    if duplicates:
        ids = ", ".join(match.record.hypothesis_id for match in duplicates)
        raise DuplicateResearchHypothesis(
            f"same hypothesis already registered for {fields.symbol}/{fields.timeframe}: {ids}"
        )

    record = ResearchTopic(
        hypothesis_id=hypothesis_id,
        topic=fields.topic,
        topic_key=fields.topic_key,
        symbol=fields.symbol,
        timeframe=fields.timeframe,
        hypothesis=fields.hypothesis,
        hypothesis_key=fields.hypothesis_key,
        rationale=fields.rationale,
        method=fields.method,
        source=SOURCE_HUMAN,
        created_at=moment,
    )
    store._insert(record)
    return record, True


def render_research_topics_markdown(topics: tuple[ResearchTopic, ...]) -> str:
    """Render the local topic ledger deterministically."""
    lines = [
        "# 本地研究课题与假设登记",
        "",
        "本登记只保存本地人工指定的研究课题与假设，不调用模型，不代表正式立项或研究级资格。",
        "",
    ]
    if not topics:
        lines.append("尚无研究课题。")
        return "\n".join(lines) + "\n"
    lines.extend(
        [
            "| 课题 ID | 课题 | 标的 | 周期 | 方法 | 来源 | 假设 | 理由 | 登记时间 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for record in topics:
        lines.append(
            f"| {record.hypothesis_id} | {record.topic} | {record.symbol} | "
            f"{record.timeframe} | {record.method} | {record.source} | "
            f"{record.hypothesis} | {record.rationale or '—'} | "
            f"{record.created_at.isoformat()} |"
        )
    return "\n".join(lines) + "\n"


def render_duplicate_check(check: DuplicateCheck) -> str:
    verdict = "通过" if check.ok else "不通过"
    lines = [
        (
            f"重复检查：{verdict}（重复假设 {len(check.duplicates)} 条 / "
            f"相关课题 {len(check.related)} 条）"
        )
    ]
    for match in check.duplicates:
        lines.append(
            f"- 重复假设：{match.record.hypothesis_id}（课题：{match.record.topic}；"
            f"理由：{match.reason}）"
        )
    for match in check.related:
        lines.append(
            f"- 相关课题：{match.record.hypothesis_id}（课题：{match.record.topic}；"
            f"理由：{match.reason}）"
        )
    return "\n".join(lines)
