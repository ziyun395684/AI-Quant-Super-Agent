"""Local strategy code versions, reusable components and research iterations.

All records live in one local SQLite ledger. Code snapshots are validated with a
small static guard (safe imports, no file/network/process/eval access, no dunder
attribute access) and, for full strategies, the local interface convention
(PARAMETERS plus generate_signal / manage_position / check_risk). This is a local
research safeguard, not a sandbox or a formal review.
"""

from __future__ import annotations

import ast
import re
import sqlite3
from contextlib import closing, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

MAX_CODE_BYTES = 200_000
_ALLOWED_IMPORTS = frozenset(
    {
        "collections",
        "dataclasses",
        "datetime",
        "decimal",
        "fractions",
        "functools",
        "itertools",
        "math",
        "statistics",
        "typing",
    }
)
_FORBIDDEN_CALLS = frozenset(
    {
        "__import__",
        "breakpoint",
        "compile",
        "delattr",
        "eval",
        "exec",
        "getattr",
        "globals",
        "input",
        "locals",
        "open",
        "setattr",
        "vars",
    }
)
_REQUIRED_INTERFACES = ("PARAMETERS", "generate_signal", "manage_position", "check_risk")
_VERSION_COLUMNS = "strategy_id, version, code, code_digest, parent_version, message, created_at"
_COMPONENT_COLUMNS = "component_id, name, version, code, code_digest, description, created_at"
_ITERATION_COLUMNS = (
    "iteration_id, strategy_id, from_version, to_version, hypothesis_id, note, created_at"
)
STRATEGY_TEMPLATE = """PARAMETERS = {"threshold_ticks": 20, "fee_per_change": 100}


def generate_signal(context):
    close_ticks = context["close_ticks"]
    return {"target_units": 1 if close_ticks >= PARAMETERS["threshold_ticks"] else 0}


def manage_position(signal, state):
    return {"target_units": signal["target_units"], "current_units": state["units"]}


def check_risk(state):
    return {"allowed": state["units"] >= 0}
"""


class StrategyRegistryRejected(ValueError):
    """The strategy record cannot be registered as supplied."""


class StrategyCodeRejected(StrategyRegistryRejected):
    """The strategy code fails the local static guard or interface convention."""


@dataclass(frozen=True, slots=True)
class StrategyVersion:
    strategy_id: str
    version: int
    code: str
    code_digest: str
    parent_version: int | None
    message: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class StrategyComponent:
    component_id: str
    name: str
    version: int
    code: str
    code_digest: str
    description: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class StrategyIteration:
    iteration_id: str
    strategy_id: str
    from_version: int
    to_version: int
    hypothesis_id: str | None
    note: str
    created_at: datetime


def _clean_text(value: object, label: str, *, max_length: int, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise StrategyRegistryRejected(f"{label} must be a string")
    if any(ord(ch) < 32 for ch in value):
        raise StrategyRegistryRejected(f"{label} must not contain control characters")
    cleaned = " ".join(value.split())
    if not cleaned and not allow_empty:
        raise StrategyRegistryRejected(f"{label} must not be empty")
    if len(cleaned) > max_length:
        raise StrategyRegistryRejected(f"{label} must be at most {max_length} characters")
    return cleaned


def _code_label(value: object, label: str) -> str:
    cleaned = _clean_text(value, label, max_length=48)
    if re.fullmatch(r"[A-Za-z0-9._-]{1,48}", cleaned) is None:
        raise StrategyRegistryRejected(f"{label} must use letters, digits, dot, dash or underscore")
    return cleaned.upper()


def _timestamp(value: object) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise StrategyRegistryRejected("timezone-aware creation time required")
    return value.astimezone(UTC)


def _hypothesis_id(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or re.fullmatch(r"HYP-[A-F0-9]{12}", value) is None:
        raise StrategyRegistryRejected("hypothesis id must look like HYP-<12 hex>")
    return value


def validate_strategy_code(code: object, *, require_interfaces: bool = True) -> tuple[str, str]:
    """Return (normalized code, SHA-256 digest) or raise StrategyCodeRejected."""
    if not isinstance(code, str):
        raise StrategyCodeRejected("strategy code must be text")
    normalized = code.replace("\r\n", "\n").replace("\r", "\n")
    if not normalized.strip():
        raise StrategyCodeRejected("strategy code must not be empty")
    if "\x00" in normalized:
        raise StrategyCodeRejected("strategy code must not contain NUL bytes")
    payload = normalized.encode("utf-8")
    if len(payload) > MAX_CODE_BYTES:
        raise StrategyCodeRejected("strategy code is too large")
    try:
        tree = ast.parse(normalized)
    except SyntaxError as exc:
        raise StrategyCodeRejected(f"strategy code has invalid syntax: {exc.msg}") from exc

    functions: set[str] = set()
    assigned: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root not in _ALLOWED_IMPORTS:
                    raise StrategyCodeRejected(f"import not allowed: {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if node.level or root not in _ALLOWED_IMPORTS:
                raise StrategyCodeRejected(f"import not allowed: {node.module or 'relative'}")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in _FORBIDDEN_CALLS:
                raise StrategyCodeRejected(f"call not allowed: {node.func.id}")
            if isinstance(node.func, ast.Attribute) and node.func.attr in _FORBIDDEN_CALLS:
                raise StrategyCodeRejected(f"call not allowed: {node.func.attr}")
        elif isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            raise StrategyCodeRejected(f"dunder attribute not allowed: {node.attr}")
        elif isinstance(node, ast.Name) and node.id.startswith("__"):
            raise StrategyCodeRejected(f"dunder name not allowed: {node.id}")
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            functions.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    assigned.add(target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            assigned.add(node.target.id)
    if require_interfaces:
        names = functions | assigned
        missing = [name for name in _REQUIRED_INTERFACES if name not in names]
        if missing:
            raise StrategyCodeRejected(
                "strategy code is missing required interfaces: " + ", ".join(missing)
            )
    return normalized, sha256(payload).hexdigest()


def _version_record(row: tuple[object, ...]) -> StrategyVersion:
    return StrategyVersion(
        strategy_id=str(row[0]),
        version=int(row[1]),
        code=str(row[2]),
        code_digest=str(row[3]),
        parent_version=None if row[4] is None else int(row[4]),
        message=str(row[5]),
        created_at=datetime.fromisoformat(str(row[6])),
    )


def _component_record(row: tuple[object, ...]) -> StrategyComponent:
    return StrategyComponent(
        component_id=str(row[0]),
        name=str(row[1]),
        version=int(row[2]),
        code=str(row[3]),
        code_digest=str(row[4]),
        description=str(row[5]),
        created_at=datetime.fromisoformat(str(row[6])),
    )


def _iteration_record(row: tuple[object, ...]) -> StrategyIteration:
    return StrategyIteration(
        iteration_id=str(row[0]),
        strategy_id=str(row[1]),
        from_version=int(row[2]),
        to_version=int(row[3]),
        hypothesis_id=None if row[4] is None else str(row[4]),
        note=str(row[5]),
        created_at=datetime.fromisoformat(str(row[6])),
    )


class LocalStrategyRegistry:
    """Local SQLite ledger for strategy versions, components and iterations."""

    def __init__(self, path: Path) -> None:
        if not isinstance(path, Path):
            raise StrategyRegistryRejected("registry path must be a Path")
        self._path = path
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS local_strategy_versions (
                    strategy_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    code TEXT NOT NULL,
                    code_digest TEXT NOT NULL,
                    parent_version INTEGER,
                    message TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (strategy_id, version)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS local_strategy_components (
                    component_id TEXT PRIMARY KEY NOT NULL,
                    name TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    code TEXT NOT NULL,
                    code_digest TEXT NOT NULL,
                    description TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE (name, version)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS local_strategy_iterations (
                    iteration_id TEXT PRIMARY KEY NOT NULL,
                    strategy_id TEXT NOT NULL,
                    from_version INTEGER NOT NULL,
                    to_version INTEGER NOT NULL,
                    hypothesis_id TEXT,
                    note TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._path)
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def list_strategies(self) -> tuple[str, ...]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT DISTINCT strategy_id FROM local_strategy_versions ORDER BY strategy_id"
            ).fetchall()
        return tuple(str(row[0]) for row in rows)

    def get_version(self, strategy_id: str, version: int) -> StrategyVersion:
        strategy = _code_label(strategy_id, "strategy id")
        if type(version) is not int or version <= 0:
            raise StrategyRegistryRejected("version must be a positive integer")
        with closing(self._connect()) as conn:
            row = conn.execute(
                f"SELECT {_VERSION_COLUMNS} FROM local_strategy_versions "
                "WHERE strategy_id = ? AND version = ?",
                (strategy, version),
            ).fetchone()
        if row is None:
            raise KeyError((strategy, version))
        return _version_record(row)

    def list_versions(self, strategy_id: str) -> tuple[StrategyVersion, ...]:
        return self._list_versions(strategy_id)

    def _list_versions(
        self,
        strategy_id: str,
        connection: sqlite3.Connection | None = None,
    ) -> tuple[StrategyVersion, ...]:
        strategy = _code_label(strategy_id, "strategy id")
        with closing(self._connect()) if connection is None else nullcontext(connection) as conn:
            rows = conn.execute(
                f"SELECT {_VERSION_COLUMNS} FROM local_strategy_versions "
                "WHERE strategy_id = ? ORDER BY version",
                (strategy,),
            ).fetchall()
        return tuple(_version_record(row) for row in rows)

    def get_component(self, component_id: str) -> StrategyComponent:
        if not isinstance(component_id, str) or not component_id:
            raise StrategyRegistryRejected("component id required")
        with closing(self._connect()) as conn:
            row = conn.execute(
                f"SELECT {_COMPONENT_COLUMNS} FROM local_strategy_components "
                "WHERE component_id = ?",
                (component_id,),
            ).fetchone()
        if row is None:
            raise KeyError(component_id)
        return _component_record(row)

    def list_components(self) -> tuple[StrategyComponent, ...]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                f"SELECT {_COMPONENT_COLUMNS} FROM local_strategy_components ORDER BY name, version"
            ).fetchall()
        return tuple(_component_record(row) for row in rows)

    def list_iterations(self, strategy_id: str) -> tuple[StrategyIteration, ...]:
        strategy = _code_label(strategy_id, "strategy id")
        with closing(self._connect()) as conn:
            rows = conn.execute(
                f"SELECT {_ITERATION_COLUMNS} FROM local_strategy_iterations "
                "WHERE strategy_id = ? ORDER BY from_version, created_at, iteration_id",
                (strategy,),
            ).fetchall()
        return tuple(_iteration_record(row) for row in rows)

    def _insert_version(
        self,
        record: StrategyVersion,
        connection: sqlite3.Connection | None = None,
    ) -> None:
        with (
            closing(self._connect()) if connection is None else nullcontext(connection) as conn,
            conn if connection is None else nullcontext(),
        ):
            conn.execute(
                "INSERT INTO local_strategy_versions "
                "(strategy_id, version, code, code_digest, parent_version, message, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    record.strategy_id,
                    record.version,
                    record.code,
                    record.code_digest,
                    record.parent_version,
                    record.message,
                    record.created_at.isoformat(timespec="microseconds"),
                ),
            )

    def _insert_component(self, record: StrategyComponent) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO local_strategy_components "
                "(component_id, name, version, code, code_digest, description, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    record.component_id,
                    record.name,
                    record.version,
                    record.code,
                    record.code_digest,
                    record.description,
                    record.created_at.isoformat(timespec="microseconds"),
                ),
            )

    def _insert_iteration(self, record: StrategyIteration) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO local_strategy_iterations "
                "(iteration_id, strategy_id, from_version, to_version, hypothesis_id, note, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    record.iteration_id,
                    record.strategy_id,
                    record.from_version,
                    record.to_version,
                    record.hypothesis_id,
                    record.note,
                    record.created_at.isoformat(timespec="microseconds"),
                ),
            )


def register_strategy_version(
    registry: LocalStrategyRegistry,
    strategy_id: str,
    code: str,
    *,
    parent_version: int | None = None,
    message: str = "",
    created_at: datetime | None = None,
    connection: sqlite3.Connection | None = None,
) -> tuple[StrategyVersion, bool]:
    """Register the next immutable code version of a strategy (linear lineage)."""
    if connection is not None:
        main = connection.execute(
            "SELECT file FROM pragma_database_list WHERE name='main'"
        ).fetchone()
        if (
            not connection.in_transaction
            or not main
            or not main[0]
            or not registry._path.samefile(main[0])
        ):
            raise StrategyRegistryRejected(
                "strategy registration requires the active registry transaction"
            )
    strategy = _code_label(strategy_id, "strategy id")
    normalized, digest = validate_strategy_code(code, require_interfaces=True)
    cleaned_message = _clean_text(message, "message", max_length=500, allow_empty=True)
    moment = _timestamp(created_at)
    versions = registry._list_versions(strategy, connection)
    latest = versions[-1] if versions else None
    if latest is not None and latest.code_digest == digest:
        if latest.message == cleaned_message:
            return latest, False
        raise StrategyRegistryRejected(
            f"identical strategy code already registered at version {latest.version}"
        )
    expected_parent = latest.version if latest is not None else None
    if parent_version is not None:
        if type(parent_version) is not int:
            raise StrategyRegistryRejected("parent version must be an integer")
        if parent_version != expected_parent:
            raise StrategyRegistryRejected(f"parent version must be {expected_parent}")
    version = 1 if latest is None else latest.version + 1
    record = StrategyVersion(
        strategy_id=strategy,
        version=version,
        code=normalized,
        code_digest=digest,
        parent_version=expected_parent,
        message=cleaned_message,
        created_at=moment,
    )
    registry._insert_version(record, connection)
    return record, True


def register_strategy_component(
    registry: LocalStrategyRegistry,
    name: str,
    code: str,
    *,
    description: str = "",
    created_at: datetime | None = None,
) -> tuple[StrategyComponent, bool]:
    """Register a reusable component; identical code is idempotent, new code increments version."""
    component_name = _code_label(name, "component name")
    normalized, digest = validate_strategy_code(code, require_interfaces=False)
    cleaned_description = _clean_text(description, "description", max_length=500, allow_empty=True)
    moment = _timestamp(created_at)
    component_id = (
        f"CMP-{sha256((component_name + ':' + digest).encode('utf-8')).hexdigest()[:12].upper()}"
    )
    try:
        existing = registry.get_component(component_id)
    except KeyError:
        existing = None
    if existing is not None:
        if existing.description != cleaned_description:
            raise StrategyRegistryRejected(
                f"identical component code already registered at version {existing.version}"
            )
        return existing, False
    same_name = [
        component for component in registry.list_components() if component.name == component_name
    ]
    latest = same_name[-1] if same_name else None
    if latest is not None and latest.code_digest == digest:
        if latest.description == cleaned_description:
            return latest, False
        raise StrategyRegistryRejected(
            f"identical component code already registered at version {latest.version}"
        )
    record = StrategyComponent(
        component_id=component_id,
        name=component_name,
        version=1 if latest is None else latest.version + 1,
        code=normalized,
        code_digest=digest,
        description=cleaned_description,
        created_at=moment,
    )
    registry._insert_component(record)
    return record, True


def record_strategy_iteration(
    registry: LocalStrategyRegistry,
    strategy_id: str,
    *,
    from_version: int,
    to_version: int,
    note: str,
    hypothesis_id: str | None = None,
    created_at: datetime | None = None,
) -> tuple[StrategyIteration, bool]:
    """Record a research iteration between two consecutive stored versions."""
    strategy = _code_label(strategy_id, "strategy id")
    if type(from_version) is not int or type(to_version) is not int:
        raise StrategyRegistryRejected("iteration versions must be integers")
    if from_version <= 0 or to_version <= 0 or to_version != from_version + 1:
        raise StrategyRegistryRejected("iteration must advance by exactly one version")
    source = registry.get_version(strategy, from_version)
    target = registry.get_version(strategy, to_version)
    if target.parent_version != source.version:
        raise StrategyRegistryRejected("iteration parent lineage does not match")
    cleaned_note = _clean_text(note, "note", max_length=1000)
    hypothesis = _hypothesis_id(hypothesis_id)
    moment = _timestamp(created_at)
    key = f"{strategy}|{from_version}|{to_version}|{hypothesis or ''}|{cleaned_note}"
    iteration_id = f"ITR-{sha256(key.encode('utf-8')).hexdigest()[:12].upper()}"
    for existing in registry.list_iterations(strategy):
        if existing.iteration_id == iteration_id:
            return existing, False
    record = StrategyIteration(
        iteration_id=iteration_id,
        strategy_id=strategy,
        from_version=from_version,
        to_version=to_version,
        hypothesis_id=hypothesis,
        note=cleaned_note,
        created_at=moment,
    )
    registry._insert_iteration(record)
    return record, True


def render_strategy_markdown(registry: LocalStrategyRegistry, strategy_id: str) -> str:
    """Render one strategy's version history and research iterations."""
    strategy = _code_label(strategy_id, "strategy id")
    versions = registry.list_versions(strategy)
    iterations = registry.list_iterations(strategy)
    lines = [
        f"# 本地策略版本历史：{strategy}",
        "",
        "本历史只记录本地登记的不可变代码快照、静态校验结果与研究迭代备注，不代表正式评审或研究级资格。",
        "",
    ]
    if not versions:
        lines.append("尚无策略版本。")
        return "\n".join(lines) + "\n"
    lines.extend(
        [
            "| 版本 | 父版本 | 代码摘要 | 备注 | 登记时间 |",
            "| ---: | ---: | --- | --- | --- |",
        ]
    )
    for version in versions:
        lines.append(
            f"| {version.version} | {version.parent_version if version.parent_version is not None else '—'} | "
            f"`{version.code_digest}` | {version.message or '—'} | "
            f"{version.created_at.isoformat()} |"
        )
    lines.extend(["", "## 研究迭代", ""])
    if not iterations:
        lines.append("尚无研究迭代记录。")
    else:
        lines.extend(
            [
                "| 迭代 ID | 起始版本 | 目标版本 | 假设引用 | 备注 | 登记时间 |",
                "| --- | ---: | ---: | --- | --- | --- |",
            ]
        )
        for iteration in iterations:
            lines.append(
                f"| {iteration.iteration_id} | {iteration.from_version} | "
                f"{iteration.to_version} | {iteration.hypothesis_id or '—'} | "
                f"{iteration.note} | {iteration.created_at.isoformat()} |"
            )
    return "\n".join(lines) + "\n"


def render_components_markdown(components: tuple[StrategyComponent, ...]) -> str:
    """Render reusable local strategy components."""
    lines = [
        "# 本地可复用策略组件",
        "",
        "本清单只列出已通过本地静态校验的代码片段，不代表正式沙箱验收或生产可用。",
        "",
    ]
    if not components:
        lines.append("尚无策略组件。")
        return "\n".join(lines) + "\n"
    lines.extend(
        [
            "| 组件 ID | 名称 | 版本 | 代码摘要 | 说明 | 登记时间 |",
            "| --- | --- | ---: | --- | --- | --- |",
        ]
    )
    for component in components:
        lines.append(
            f"| {component.component_id} | {component.name} | {component.version} | "
            f"`{component.code_digest}` | {component.description or '—'} | "
            f"{component.created_at.isoformat()} |"
        )
    return "\n".join(lines) + "\n"
