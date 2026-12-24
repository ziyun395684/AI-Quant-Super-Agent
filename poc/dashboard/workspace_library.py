"""Local account-scoped strategy snapshots. User code is stored as inert text."""

from __future__ import annotations

import json
import math
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException

_LIMITS = {
    "title": 96,
    "code": 32768,
    "factors": 16384,
    "parameters": 16384,
    "research": 16384,
    "backtest": 16384,
    "memory": 16384,
}
_METRICS = ("returnPct", "drawdownPct", "sharpe")
_USAGE = ("requests", "tokens", "costMinor")


def _time():
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _validate(draft):
    if type(draft) is not dict or draft.keys() != _LIMITS.keys() | set(_METRICS):
        raise HTTPException(400, "策略字段不完整或含未知字段")
    for field, size in _LIMITS.items():
        text = draft[field]
        if (
            type(text) is not str
            or len(text) > size
            or "\x00" in text
            or (field in ("title", "code") and not text.strip())
        ):
            raise HTTPException(400, "标题、代码或研究内容不符合要求")
    for key in _METRICS:
        value = draft[key]
        if value is not None and (
            type(value) not in (int, float)
            or not -(2**53) < value < 2**53
            or not math.isfinite(value)
            or (key == "drawdownPct" and value < 0)
        ):
            raise HTTPException(400, "请填写有效的回测指标")


def require_admin(user):
    if user["admin"] is not True:
        raise HTTPException(403, "仅超级管理员可查看")


def _summary(row):
    return {
        key: row[key]
        for key in (
            "id",
            "ownerId",
            "username",
            "title",
            "version",
            "updatedAt",
            "source",
            *_METRICS,
        )
    }


def _audit(db, user, action, target):
    db.execute(
        "INSERT INTO access_audit(at,actor,action,target) VALUES(?,?,?,?)",
        (_time(), user["username"], action, target),
    )


_LATEST = """SELECT s.id,s.ownerId,s.username,s.source,v.title,v.version,v.updatedAt,
                v.returnPct,v.drawdownPct,v.sharpe
             FROM strategies s JOIN versions v ON v.strategy=s.id AND v.version=s.latest """


def _detail(db, user, sid):
    row = db.execute(
        _LATEST + " WHERE s.id=? AND (s.ownerId=? OR ?=1)", (sid, user["id"], user["admin"] is True)
    ).fetchone()
    if not row:
        raise HTTPException(404, "未找到策略")
    versions = [
        {
            **json.loads(v["payload"]),
            "version": v["version"],
            "updatedAt": v["updatedAt"],
            "source": row["source"],
        }
        for v in db.execute("SELECT * FROM versions WHERE strategy=? ORDER BY version DESC", (sid,))
    ]
    _audit(db, user, "查看策略", row["username"] + "/" + sid)
    return {"strategy": _summary(row), "versions": versions}


class Library:
    def __init__(self, database: Path):
        self.database = database
        with closing(sqlite3.connect(database)) as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS strategies (
                id TEXT PRIMARY KEY, ownerId TEXT NOT NULL, username TEXT NOT NULL,
                source TEXT NOT NULL CHECK(source IN ('MANUAL','SYNTHETIC')),
                latest INTEGER NOT NULL, requests INTEGER,tokens INTEGER,costMinor INTEGER
            );
            CREATE INDEX IF NOT EXISTS owner_strategy ON strategies(ownerId,id);
            CREATE TABLE IF NOT EXISTS versions (
                strategy TEXT NOT NULL REFERENCES strategies(id), version INTEGER NOT NULL,
                updatedAt TEXT NOT NULL,title TEXT NOT NULL,returnPct REAL,drawdownPct REAL,
                sharpe REAL,payload TEXT NOT NULL,PRIMARY KEY(strategy,version)
            );
            CREATE TABLE IF NOT EXISTS access_audit (
                seq INTEGER PRIMARY KEY, at TEXT NOT NULL,actor TEXT NOT NULL,
                action TEXT NOT NULL,target TEXT NOT NULL
            );
            """)

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            yield db

    def record(self, user, action, target):
        with self.transaction() as db:
            _audit(db, user, action, target)

    def list_strategies(self, user, *, everyone=False):
        if everyone:
            require_admin(user)
        with self.transaction() as db:
            rows = db.execute(
                _LATEST + " WHERE s.ownerId=? OR ?=1 ORDER BY v.updatedAt DESC,s.id",
                (user["id"], everyone),
            )
            items = [_summary(row) for row in rows]
            _audit(
                db,
                user,
                "查看平台策略" if everyone else "查看个人策略",
                "全部账号" if everyone else user["username"],
            )
            return {"items": items}

    def detail(self, user, sid):
        with self.transaction() as db:
            return _detail(db, user, sid)

    def _write(self, user, drafts, *, usage=None, sid=None, expected=None):
        for draft in drafts:
            _validate(draft)
        source = "MANUAL" if usage is None else "SYNTHETIC"
        with self.transaction() as db:
            if sid is None:
                sid = uuid4().hex
                first = 1
                db.execute(
                    "INSERT INTO strategies VALUES(?,?,?,?,?,?,?,?)",
                    (
                        sid,
                        user["id"],
                        user["username"],
                        source,
                        len(drafts),
                        *(usage or [None] * 3),
                    ),
                )
            else:
                row = db.execute(
                    "SELECT latest,source FROM strategies WHERE id=? AND ownerId=?",
                    (sid, user["id"]),
                ).fetchone()
                if not row:
                    raise HTTPException(404, "未找到策略")
                if row["source"] != "MANUAL":
                    raise HTTPException(409, "合成研究归档只读")
                if row["latest"] != expected:
                    raise HTTPException(409, "版本已变化，请重新读取")
                first = row["latest"] + 1
                db.execute("UPDATE strategies SET latest=? WHERE id=?", (first, sid))
            for version, draft in enumerate(drafts, first):
                db.execute(
                    "INSERT INTO versions VALUES(?,?,?,?,?,?,?,?)",
                    (
                        sid,
                        version,
                        _time(),
                        draft["title"],
                        *(draft[k] for k in _METRICS),
                        json.dumps(draft, ensure_ascii=False, allow_nan=False),
                    ),
                )
            _audit(db, user, "保存策略版本" if usage is None else "归档合成研究", sid)
            return _detail(db, user, sid)

    def save(self, user, draft, sid=None):
        expected = None
        if sid is not None:
            draft = dict(draft)
            expected = draft.pop("expectedVersion", None)
            if type(expected) is not int or expected < 1:
                raise HTTPException(400, "请指定有效的原版本")
        return self._write(user, [draft], sid=sid, expected=expected)

    def archive(self, user, result):
        usage = tuple(result[k] for k in _USAGE)
        if not result["versions"] or any(
            v is not None and (type(v) is not int or v < 0) for v in usage
        ):
            raise ValueError("invalid archive")
        return self._write(user, result["versions"], usage=usage)

    def accounts(self, user, users):
        require_admin(user)
        with self.transaction() as db:
            rows = db.execute("""SELECT s.ownerId, COUNT(*) AS strategies,SUM(s.latest) AS versions,
                MAX(v.updatedAt) AS lastUpdate,SUM(s.requests) AS requests,SUM(s.tokens) AS tokens,
                SUM(s.costMinor) AS costMinor
                FROM strategies s JOIN versions v ON v.strategy=s.id AND v.version=s.latest
                GROUP BY s.ownerId""")
            stats = {row["ownerId"]: dict(row) for row in rows}
            items = []
            for account in users:
                data = stats.get(account["id"], {})
                items.append(
                    {
                        **account,
                        "strategies": data.get("strategies", 0),
                        "versions": data.get("versions", 0),
                        "lastUpdate": data.get("lastUpdate"),
                        **{k: data.get(k) for k in _USAGE},
                    }
                )
            _audit(db, user, "查看账号概览", "全部账号")
            return {"items": items}

    def audit(self, user):
        require_admin(user)
        with self.transaction() as db:
            _audit(db, user, "查看审计", "最近 200 条")
            return {
                "items": [
                    dict(r)
                    for r in db.execute(
                        "SELECT at,actor,action,target FROM access_audit ORDER BY seq DESC LIMIT 200"
                    )
                ]
            }
