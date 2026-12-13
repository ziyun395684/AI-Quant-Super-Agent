from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy import (
    JSON,
    BigInteger,
    Column,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    text,
)
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError

ROOT = Path(__file__).resolve().parents[2]
SECRET_DIR = ROOT / ".secrets"
REPORT_DIR = ROOT / "docs" / "poc-reports" / "S1-01-evidence"
APP_USER = "aqs_poc"
REGULAR_USER = "aqs_poc_regular"
DB_NAME = "aqs_poc_test"


class _SecretValue:
    """Keep secret fixture values out of pytest representations and tracebacks."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "<redacted>"


def _secret(name: str) -> _SecretValue:
    path = SECRET_DIR / name
    try:
        value = path.read_text(encoding="ascii").strip()
    except OSError as exc:
        raise RuntimeError(f"Required local secret {name!r} is unavailable") from exc
    if not value:
        raise RuntimeError(f"Required local secret {name!r} is empty")
    return _SecretValue(value)


def _url(user: str, password: str | _SecretValue, database: str | None = DB_NAME) -> URL:
    if isinstance(password, _SecretValue):
        password = password.reveal()
    return URL.create(
        "mysql+pymysql",
        username=user,
        password=password,
        host="127.0.0.1",
        port=13306,
        database=database,
        query={"charset": "utf8mb4", "connect_timeout": "5"},
    )


meta = MetaData()
accounts = Table(
    "test_accounts",
    meta,
    Column("account_id", String(64), primary_key=True),
    Column("balance", BigInteger, nullable=False),
    Column("version", Integer, nullable=False, default=0),
)
tasks = Table(
    "test_tasks",
    meta,
    Column("task_id", String(64), primary_key=True),
    Column("status", String(32), nullable=False),
    Column("version", Integer, nullable=False),
    Column("payload", JSON, nullable=False),
)
budget_accounts = Table(
    "test_budget_accounts",
    meta,
    Column("scope", String(16), primary_key=True),
    Column("scope_key", String(96), primary_key=True),
    Column("limit_cents", BigInteger, nullable=False),
    Column("spent_cents", BigInteger, nullable=False),
    Column("reserved_cents", BigInteger, nullable=False),
)
budget_reservations = Table(
    "test_budget_reservations",
    meta,
    Column("reservation_id", String(64), primary_key=True),
    Column("idempotency_key", String(128), nullable=False, unique=True),
    Column("amount_cents", BigInteger, nullable=False),
    Column("status", String(24), nullable=False),
    Column("settled_cents", BigInteger, nullable=False, default=0),
)
budget_ledger = Table(
    "test_budget_ledger",
    meta,
    Column("entry_id", String(64), primary_key=True),
    Column("reservation_id", String(64), nullable=False),
    Column("scope", String(16), nullable=False),
    Column("action", String(24), nullable=False),
    Column("amount_cents", BigInteger, nullable=False),
)
outbox = Table(
    "test_outbox_events",
    meta,
    Column("event_id", String(64), primary_key=True),
    Column("aggregate_id", String(64), nullable=False),
    Column("aggregate_version", Integer, nullable=False),
    Column("event_type", String(64), nullable=False),
    Column("payload", JSON, nullable=False),
    UniqueConstraint("aggregate_id", "aggregate_version", name="uq_outbox_aggregate_version"),
)
idempotency = Table(
    "test_idempotency_records",
    meta,
    Column("idempotency_key", String(128), primary_key=True),
    Column("request_hash", String(64), nullable=False),
    Column("result", JSON, nullable=False),
)
audit = Table(
    "test_audit_records",
    meta,
    Column("audit_id", String(64), primary_key=True),
    Column("contents", Text, nullable=False),
)


@pytest.fixture(scope="session")
def root_password() -> str:
    return _secret("mysql_root_password")


@pytest.fixture(scope="session")
def app_password() -> str:
    return _secret("mysql_app_password")


@pytest.fixture(scope="session")
def regular_password() -> str:
    return _secret("test_regular_password")


@pytest.fixture(scope="session")
def engine(root_password: str):
    """Prepare synthetic test schema on first use, never during pytest collection."""
    admin = create_engine(_url("root", root_password, "mysql"), pool_pre_ping=True)
    test_engine = None
    try:
        with admin.begin() as conn:
            conn.execute(
                text(
                    f"CREATE DATABASE IF NOT EXISTS `{DB_NAME}` "
                    "CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci"
                )
            )
        test_engine = create_engine(
            _url("root", root_password, DB_NAME), pool_pre_ping=True, future=True
        )
        meta.create_all(test_engine)
        with test_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT IGNORE INTO test_audit_records(audit_id, contents) "
                    "VALUES ('protected-seed', 'synthetic protected record')"
                )
            )
        with admin.begin() as conn:
            conn.execute(text(f"GRANT ALL PRIVILEGES ON `{DB_NAME}`.* TO '{APP_USER}'@'%'"))
            conn.exec_driver_sql(
                f"CREATE USER IF NOT EXISTS '{REGULAR_USER}'@'%%' IDENTIFIED BY %s",
                (_secret("test_regular_password").reveal(),),
            )
            conn.execute(
                text(
                    f"GRANT SELECT, INSERT ON `{DB_NAME}`.`test_audit_records` "
                    f"TO '{REGULAR_USER}'@'%'"
                )
            )
    except (SQLAlchemyError, OSError, RuntimeError) as exc:
        if test_engine is not None:
            test_engine.dispose()
        admin.dispose()
        pytest.fail(
            "MySQL integration environment is blocked during fixture setup; "
            f"database tests are NOT passed ({type(exc).__name__}).",
            pytrace=False,
        )

    try:
        yield test_engine
    finally:
        if test_engine is not None:
            test_engine.dispose()
        admin.dispose()


@pytest.fixture(scope="session")
def app_db(app_password: str, engine):
    db_engine = create_engine(_url(APP_USER, app_password, DB_NAME), pool_pre_ping=True)
    try:
        # Force the first connection inside fixture setup for a clear environment error.
        with db_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        yield db_engine
    finally:
        db_engine.dispose()


@pytest.fixture(autouse=True)
def unique_prefix(request):
    request.node.run_id = uuid.uuid4().hex
    return request.node.run_id


@pytest.fixture
def retained_control_schema(root_password):
    """Dedicated synthetic schema; never reset or drop any prior MySQL data."""
    schema = f"aqs_control_{uuid.uuid4().hex[:12]}"
    admin = create_engine(_url("root", root_password, "mysql"), pool_pre_ping=True)
    try:
        with admin.begin() as conn:
            conn.execute(
                text(f"CREATE DATABASE `{schema}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
            )
    finally:
        admin.dispose()
    print(f"Retained isolated MySQL test schema: {schema}")
    isolated = create_engine(_url("root", root_password, schema), pool_pre_ping=True)
    try:
        yield isolated
    finally:
        isolated.dispose()
