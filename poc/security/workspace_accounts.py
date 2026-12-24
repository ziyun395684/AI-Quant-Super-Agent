"""Local workspace identity only. No paid, trading, blind-data or control-plane grants."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import stat
import time
from contextlib import closing, contextmanager
from pathlib import Path

from poc.security import model_secret_store

NOTICE = (
    "超级管理员可以只读查看所有用户的策略完整代码、因子、参数、回测结果、"
    "AI 研究过程、研究经验与长期记忆、模型配置和用量统计。管理员查看操作会留存审计记录。"
    "普通用户只能查看自己的研究数据。控制台不展示任何用户的 API Key 明文。"
    "请勿在策略或研究记录中填写凭据。注册即表示你已阅读并同意上述范围。"
)
NOTICE_VERSION = "workspace-v1-" + hashlib.sha256(NOTICE.encode()).hexdigest()[:16]

_APP_ID = 0x41515357
_SCHEMA = 1
_TTL = 3600
_FAILURE_WINDOW = 60
_KDF_STEPS = 600_000
_UNAVAILABLE = "账号服务暂不可用"
_ACTIVATION = "管理员未预留、已激活或当前 Windows 账号无法激活"
_ADMIN = "superadmin"
_INVALID_SESSION = "请重新登录"


class AccountError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _now() -> int:
    return int(time.time())


def validate_credentials(username: str, password: str) -> bytes:
    if type(username) is not str or not re.fullmatch("[a-z][a-z0-9_]{2,31}", username):
        raise AccountError(400, "用户名应以小写字母开头，限 3–32 位小写字母、数字或下划线")
    if (
        type(password) is not str
        or not 12 <= len(password) <= 128
        or not password.strip()
        or "\x00" in password
    ):
        raise AccountError(400, "请使用 12–128 个字符的有效密码")
    try:
        return password.encode("utf-8")
    except UnicodeError:
        raise AccountError(400, "密码格式无效") from None


def require_activation_support() -> None:
    if not model_secret_store._dpapi_available():
        raise AccountError(503, "预留管理员需要当前 Windows 用户的本机保护")


def _bound_permit(uid: str, secret: bytes) -> bytes:
    # Leading NUL cannot be supplied through normal password validation.
    return b"\0AQS.workspace.admin.v1\0" + uid.encode("ascii") + secret


def _derive(raw: bytes, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", raw, salt, _KDF_STEPS)


def _digest(token: str) -> bytes:
    if type(token) is not str or not re.fullmatch("[A-Za-z0-9_-]{43}", token):
        raise AccountError(401, _INVALID_SESSION)
    return hashlib.sha256(token.encode("ascii")).digest()


def _user(row: sqlite3.Row) -> dict:
    uid, name, admin = row["id"], row["username"], row["admin"]
    if (
        type(uid) is not str
        or not re.fullmatch("[0-9a-f]{32}", uid)
        or type(name) is not str
        or not re.fullmatch("[a-z][a-z0-9_]{2,31}", name)
        or admin not in (0, 1)
    ):
        raise AccountError(503, _UNAVAILABLE)
    return {"id": uid, "username": name, "admin": bool(admin)}


def _initialize(db: sqlite3.Connection) -> None:
    db.execute(
        """CREATE TABLE workspace_account(
            id TEXT PRIMARY KEY NOT NULL,
            username TEXT UNIQUE NOT NULL,
            admin INTEGER NOT NULL CHECK (admin IN (0,1)),
            salt BLOB NOT NULL CHECK (length(salt)=16),
            verifier BLOB NOT NULL CHECK (length(verifier)=32),
            notice_version TEXT,
            accepted_at INTEGER,
            CHECK (admin=1 OR (notice_version IS NOT NULL AND accepted_at IS NOT NULL))
        )"""
    )
    db.execute("CREATE UNIQUE INDEX one_admin ON workspace_account(admin) WHERE admin=1")
    db.execute(
        """CREATE TABLE workspace_session(
            digest BLOB PRIMARY KEY NOT NULL CHECK (length(digest)=32),
            account_id TEXT NOT NULL REFERENCES workspace_account(id) ON DELETE CASCADE,
            issued_at INTEGER NOT NULL, expires_at INTEGER NOT NULL
        )"""
    )
    db.execute("CREATE INDEX session_expiry ON workspace_session(expires_at)")
    db.execute("CREATE INDEX session_owner ON workspace_session(account_id)")
    db.execute("CREATE TABLE workspace_failure(username TEXT NOT NULL, at INTEGER NOT NULL)")
    db.execute(f"PRAGMA application_id={_APP_ID}")
    db.execute(f"PRAGMA user_version={_SCHEMA}")


def _issue(db: sqlite3.Connection, user: dict) -> dict:
    now = _now()
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM workspace_session WHERE expires_at<=? OR issued_at>?", (now, now))
    db.execute(
        "INSERT INTO workspace_session VALUES(?,?,?,?)",
        (_digest(token), user["id"], now, now + _TTL),
    )
    # Bound session retention even when a user refreshes the in-memory client repeatedly.
    db.execute(
        """DELETE FROM workspace_session WHERE rowid IN (
            SELECT rowid FROM workspace_session WHERE account_id=?
            ORDER BY issued_at DESC,rowid DESC LIMIT -1 OFFSET 8
        )""",
        (user["id"],),
    )
    return {"token": token, "user": user}


class Accounts:
    """One file under a private server-owned root. Only the trusted host may initialize it."""

    def __init__(self, database: Path):
        self._database = database.absolute()
        try:
            fd = os.open(self._database, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
        except FileExistsError:
            pass
        except OSError:
            raise AccountError(503, _UNAVAILABLE) from None
        with self._transaction(write=True, initialize=True):
            pass

    @contextmanager
    def _transaction(self, *, write=False, initialize=False):
        path = self._database
        try:
            info = path.lstat()
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or path.resolve(strict=True) != path
                or (os.name == "posix" and (info.st_uid != os.geteuid() or info.st_mode & 0o077))
            ):
                raise AccountError(503, _UNAVAILABLE)
            uri = path.as_uri() + "?mode=rw"
            with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db, db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("PRAGMA foreign_keys=ON")
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                app_id = db.execute("PRAGMA application_id").fetchone()[0]
                schema = db.execute("PRAGMA user_version").fetchone()[0]
                if initialize and not (app_id or schema):
                    if db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
                        raise AccountError(503, _UNAVAILABLE)
                    _initialize(db)
                elif (app_id, schema) != (_APP_ID, _SCHEMA):
                    raise AccountError(503, _UNAVAILABLE)
                yield db
        except (OSError, sqlite3.Error, RuntimeError):
            raise AccountError(503, _UNAVAILABLE) from None

    def create_admin(self, username: str, password: str) -> dict:
        """CLI bootstrap only. Never expose this method as a registration option."""
        return self._create(username, password, admin=True)

    def prepare_admin(self) -> dict:
        """Offline Windows CLI only. The pending verifier cannot authenticate a password."""
        require_activation_support()
        with self._transaction(write=True) as db:
            if db.execute("SELECT 1 FROM workspace_account LIMIT 1").fetchone():
                raise AccountError(409, "管理员已经初始化")
            uid, salt = secrets.token_hex(16), secrets.token_bytes(16)
            material = _bound_permit(uid, secrets.token_bytes(32))
            try:
                encrypted = model_secret_store._dpapi_call(material, protect=True)
            except (OSError, model_secret_store.SecretStoreError):
                raise AccountError(503, _ACTIVATION) from None
            db.execute(
                "INSERT INTO workspace_account VALUES(?,?,1,?,?,NULL,NULL)",
                (uid, _ADMIN, salt, _derive(material, salt)),
            )
            db.execute(
                "CREATE TABLE workspace_activation ("
                "account_id TEXT PRIMARY KEY REFERENCES workspace_account(id), permit BLOB NOT NULL)"
            )
            db.execute("INSERT INTO workspace_activation VALUES(?,?)", (uid, encrypted))
            return {"id": uid, "username": _ADMIN, "admin": True}

    def activate_admin(self, password: str) -> dict:
        """Consume the current user's permit and replace the pending verifier atomically."""
        require_activation_support()
        raw = validate_credentials(_ADMIN, password)
        with self._transaction(write=True) as db:
            if not db.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='workspace_activation'"
            ).fetchone():
                raise AccountError(409, _ACTIVATION)
            row = db.execute(
                """SELECT a.id,a.username,a.admin,a.salt,a.verifier,p.permit
                   FROM workspace_account a JOIN workspace_activation p ON p.account_id=a.id
                   WHERE a.admin=1 AND a.username=?""",
                (_ADMIN,),
            ).fetchone()
            if not row or type(row["permit"]) is not bytes or not 1 <= len(row["permit"]) <= 4096:
                raise AccountError(409, _ACTIVATION)
            user = _user(row)
            try:
                material = model_secret_store._dpapi_call(row["permit"], protect=False)
            except (OSError, model_secret_store.SecretStoreError):
                raise AccountError(403, _ACTIVATION) from None
            if not (
                len(material) == len(_bound_permit(user["id"], bytes(32)))
                and material.startswith(_bound_permit(user["id"], b""))
                and type(row["salt"]) is type(row["verifier"]) is bytes
                and hmac.compare_digest(_derive(material, row["salt"]), row["verifier"])
            ):
                raise AccountError(403, _ACTIVATION)
            salt = secrets.token_bytes(16)
            db.execute(
                "UPDATE workspace_account SET salt=?,verifier=? WHERE id=?",
                (salt, _derive(raw, salt), user["id"]),
            )
            db.execute("DELETE FROM workspace_activation WHERE account_id=?", (user["id"],))
            db.execute("DELETE FROM workspace_session WHERE account_id=?", (user["id"],))
            db.execute("DELETE FROM workspace_failure WHERE username=?", (_ADMIN,))
            return user

    def register(self, username: str, password: str, accepted: bool, version: str) -> dict:
        if accepted is not True or type(version) is not str or version != NOTICE_VERSION:
            raise AccountError(400, "请阅读并确认当前版本的注册告知")
        return self._create(username, password, admin=False)

    def _create(self, username: str, password: str, *, admin: bool) -> dict:
        raw = validate_credentials(username, password)
        with self._transaction(write=True) as db:
            if admin:
                if db.execute("SELECT 1 FROM workspace_account LIMIT 1").fetchone():
                    raise AccountError(409, "管理员已经初始化")
            elif not db.execute("SELECT 1 FROM workspace_account WHERE admin=1").fetchone():
                raise AccountError(409, "请先在本机初始化管理员")
            if db.execute(
                "SELECT 1 FROM workspace_account WHERE username=?", (username,)
            ).fetchone():
                raise AccountError(409, "用户名已被使用")
            uid = secrets.token_hex(16)
            salt = secrets.token_bytes(16)
            db.execute(
                "INSERT INTO workspace_account VALUES(?,?,?,?,?,?,?)",
                (
                    uid,
                    username,
                    int(admin),
                    salt,
                    _derive(raw, salt),
                    None if admin else NOTICE_VERSION,
                    None if admin else _now(),
                ),
            )
            user = {"id": uid, "username": username, "admin": admin}
            return user if admin else _issue(db, user)

    def login(self, username: str, password: str) -> dict:
        raw = validate_credentials(username, password)
        # Serialize the check and failure record so parallel attempts share the same window.
        with self._transaction(write=True) as db:
            now = _now()
            db.execute("DELETE FROM workspace_failure WHERE at<=?", (now - _FAILURE_WINDOW,))
            total, per_name = db.execute(
                "SELECT count(*),count(*) FILTER(WHERE username=?) FROM workspace_failure",
                (username,),
            ).fetchone()
            if per_name >= 5 or total >= 60:
                raise AccountError(429, "登录失败次数过多，请稍后再试")
            row = db.execute(
                "SELECT * FROM workspace_account WHERE username=?", (username,)
            ).fetchone()
            salt, verifier = (row["salt"], row["verifier"]) if row else (bytes(16), bytes(32))
            if (
                type(salt) is not bytes
                or len(salt) != 16
                or type(verifier) is not bytes
                or len(verifier) != 32
            ):
                raise AccountError(503, _UNAVAILABLE)
            if hmac.compare_digest(_derive(raw, salt), verifier) and row:
                db.execute("DELETE FROM workspace_failure WHERE username=?", (username,))
                return _issue(db, _user(row))
            db.execute("INSERT INTO workspace_failure VALUES(?,?)", (username, now))
        # Raise after commit, otherwise SQLite would roll back the failure counter.
        raise AccountError(401, "用户名或密码错误")

    def resolve(self, token: str) -> dict:
        digest = _digest(token)
        with self._transaction() as db:
            now = _now()
            row = db.execute(
                """SELECT a.id,a.username,a.admin FROM workspace_session s
                   JOIN workspace_account a ON a.id=s.account_id
                   WHERE s.digest=? AND s.issued_at<=? AND s.expires_at>?""",
                (digest, now, now),
            ).fetchone()
            if not row:
                raise AccountError(401, _INVALID_SESSION)
            return _user(row)

    def logout(self, token: str) -> None:
        digest = _digest(token)
        with self._transaction(write=True) as db:
            db.execute("DELETE FROM workspace_session WHERE digest=?", (digest,))

    def list_users(self) -> list[dict]:
        with self._transaction() as db:
            return [
                _user(row)
                for row in db.execute(
                    "SELECT id,username,admin FROM workspace_account ORDER BY username"
                )
            ]

    def get_user(self, user_id: str) -> dict:
        if type(user_id) is str and re.fullmatch("[0-9a-f]{32}", user_id):
            with self._transaction() as db:
                row = db.execute(
                    "SELECT id,username,admin FROM workspace_account WHERE id=?", (user_id,)
                ).fetchone()
                if row:
                    return _user(row)
        raise AccountError(404, "账号不存在")
