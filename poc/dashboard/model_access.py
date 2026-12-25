"""Personal A02 onboarding. Saving a cap never approves a dispatch or opens a route."""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from datetime import UTC, datetime
from uuid import uuid4

from poc.dashboard.model_config_service import build_model_config_service
from poc.dashboard.workspace_library import _audit
from poc.model_gateway.flash_preflight import FLASH_BASES
from poc.model_gateway.x02_custody import origin_digest
from poc.model_gateway.x02_registration import require
from poc.security.model_secret_store import LocalModelSecretStore
from poc.security.workspace_accounts import AccountError
from poc.security.workspace_vault import WorkspaceVault
from scripts.t12_workspace_precheck import account_binding

_LOCK = threading.Lock()
TTL = 600
MAX_FEN = 2**31 - 1


def model_service(root, user, *, write=False):
    from poc.dashboard.workspace_console import _safe

    owner = user["id"]
    require(re.fullmatch("[a-f0-9]{32}", owner))
    folder = root / "owners" / owner
    _safe(root / "owners", True)
    if write:
        folder.mkdir(mode=0o700, exist_ok=True)
    db = folder / "models.sqlite3"
    vault = folder / ".secrets"
    for path, directory in (
        (folder, True),
        (db, False),
        (vault, True),
        (vault / "role-model-A02.secret", False),
        (root / ".secrets", True),
        (root / ".secrets" / "accounts-v1.secret", False),
    ):
        if path.exists() or path.is_symlink():
            _safe(path, directory)
    master = LocalModelSecretStore(root / ".secrets")
    return build_model_config_service(db, secrets=WorkspaceVault(vault, owner, master))


def _origin(root, owner):
    data = account_binding(root, owner)
    return origin_digest(data) if data else None


def _row(db, owner):
    row = db.execute("SELECT * FROM personal_model_access WHERE owner=?", (owner,)).fetchone()
    if row:
        return dict(row)
    return {
        "version": 0,
        "monthFen": 0,
        "origin": None,
        "state": "PAUSED",
        "issued": 0,
        "binding": None,
        "job": None,
    }


def _month():
    return datetime.now(UTC).strftime("%Y-%m")


def _functional_holds(db, owner, active_run=None):
    """Only finalized, signed Host.2 projections may coexist with a new run.

    The receiver verifies the system signature against the frozen plan. Its
    controlled-host usage source is emitted only from a stopped authority.
    Neither a pending reservation nor an arbitrary missing price is terminal.
    """
    from poc.model_gateway.x02_protocol import CONTEXT

    table = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_model_review'"
    ).fetchone()
    missing = db.execute(
        """SELECT h.run, h.fen, u.eventId FROM personal_model_holds h
           LEFT JOIN model_usage u ON u.ownerId=h.owner AND u.eventId=h.run
             AND u.source='CONTROLLED_HOST' AND substr(u.day,1,7)=h.month
           WHERE h.owner=? AND u.estimatedMicroFen IS NULL""",
        (owner,),
    ).fetchall()
    pending = {run for run, _, event in missing if event is None}
    require(pending == ({active_run} if active_run is not None else set()))
    count = db.execute(
        """SELECT count(*) FROM model_usage WHERE ownerId=? AND source='CONTROLLED_HOST'
           AND estimatedMicroFen IS NULL""",
        (owner,),
    ).fetchone()[0]
    require(count == len(missing) - len(pending))
    if not count:
        return
    require(table)
    matched = db.execute(
        """SELECT count(*) FROM personal_model_holds h
           JOIN personal_model_review r ON r.run=h.run
           JOIN model_usage u ON u.ownerId=h.owner AND u.eventId=h.run
             AND u.source='CONTROLLED_HOST' AND substr(u.day,1,7)=h.month
           WHERE h.owner=? AND h.fen>0 AND u.estimatedMicroFen IS NULL
             AND u.role='A02' AND u.model='deepseek-flash' AND u.task=?
             AND u.inputTokens IS NULL AND u.outputTokens IS NULL
             AND u.cacheHitTokens IS NULL AND u.cacheMissTokens IS NULL
             AND length(u.priceVersion)>0 AND u.hitRate>0 AND u.missRate>=u.hitRate
             AND u.outputRate>0 AND substr(r.reserved_at,1,7)=h.month""",
        (owner, CONTEXT.task_id),
    ).fetchone()[0]
    require(matched == count)


def _balance(db, owner, limit, month, *, functional=False, active_run=None):
    # Never count synthetic examples. Round the sum of explicit estimates up once.
    spent, unknown = db.execute(
        """SELECT COALESCE(SUM(estimatedMicroFen),0),
    COUNT(*)-COUNT(estimatedMicroFen) FROM model_usage
    WHERE ownerId=? AND source='CONTROLLED_HOST' AND substr(day,1,7)=?""",
        (owner, month),
    ).fetchone()
    held = db.execute(
        """SELECT COALESCE(SUM(h.fen),0) FROM personal_model_holds h
        WHERE h.owner=? AND h.month=? AND NOT EXISTS
        (SELECT 1 FROM model_usage m WHERE m.ownerId=h.owner AND m.eventId=h.run
        AND m.source='CONTROLLED_HOST' AND substr(m.day,1,7)=h.month
        AND m.estimatedMicroFen IS NOT NULL)""",
        (owner, month),
    ).fetchone()[0]
    if functional:
        _functional_holds(db, owner, active_run)
        # Reserve the entire exposure, including any carried through month end.
        held = db.execute(
            """SELECT COALESCE(SUM(h.fen),0) FROM personal_model_holds h
               LEFT JOIN model_usage u ON u.ownerId=h.owner AND u.eventId=h.run
                 AND u.source='CONTROLLED_HOST' AND substr(u.day,1,7)=h.month
               WHERE h.owner=? AND u.estimatedMicroFen IS NULL""",
            (owner,),
        ).fetchone()[0]
        # Internal known spend only. The public view still reports unknown usage.
        unknown = False
    used = (spent + 999999) // 1000000
    return {
        "month": month,
        "usedFen": used if not unknown else None,
        "heldFen": held,
        "remainingFen": None if unknown else max(0, limit - used - held),
    }


def _review_remaining(db, owner, window):
    """Keep the approval ceiling separate from the recurring monthly allowance."""
    from poc.model_gateway.x02_execution_review import ReviewWindow

    now = datetime.now(UTC)
    require(type(window) is ReviewWindow and type(window.ceiling_fen) is int)
    require(window.starts <= now < min(window.deadline, window.tariff_end))
    if window.functional:
        _functional_holds(db, owner)
    else:
        require(
            not db.execute(
                """SELECT 1 FROM personal_model_holds h LEFT JOIN model_usage u
        ON u.ownerId=h.owner AND u.eventId=h.run AND u.source='CONTROLLED_HOST'
        AND substr(u.day,1,7)=h.month
        WHERE h.owner=? AND u.estimatedMicroFen IS NULL LIMIT 1""",
                (owner,),
            ).fetchone()
        )
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_model_review'"
    ).fetchone():
        return window.ceiling_fen
    # Count the upper bound of every admitted attempt, even after an estimated
    # usage receipt clears its hold. Neither a tariff change nor a new run resets it.
    total = db.execute(
        """SELECT COALESCE(SUM(h.fen),0) FROM personal_model_review r
        JOIN personal_model_holds h ON h.run=r.run
        WHERE h.owner=? AND r.reserved_at>=?""",
        (owner, window.starts.astimezone(UTC).isoformat(timespec="microseconds")),
    ).fetchone()[0]
    return max(0, window.ceiling_fen - total)


def _effective(row, origin):
    if not row["monthFen"]:
        return "PAUSED"
    if not origin or origin != row["origin"]:
        return "STALE"
    if row["state"] in ("PENDING", "INSTALLING") and not 0 <= time.time() - row["issued"] < TTL:
        return "FAILED"
    return row["state"]


def _matches(row, job):
    return all(
        row[k] == job[k] for k in ("owner", "version", "origin", "job", "issued", "monthFen")
    )


def _compatible(role):
    return (
        role.provider == "deepseek"
        and role.model == "deepseek-flash"
        and role.base_url in FLASH_BASES
    )


class Access:
    def __init__(self, root, library, run=None):
        self.root = root
        self.library = library
        self.run = run

    def _view(self, db, user):
        owner = user["id"]
        role = model_service(self.root, user).get_role("A02")
        row = _row(db, owner)
        origin = _origin(self.root, owner) if role.api_key_configured else None
        return {
            "version": row["version"],
            "revision": role.revision,
            "monthFen": row["monthFen"],
            "state": _effective(row, origin),
            "hasKey": role.api_key_configured,
            "compatible": not role.configured or _compatible(role),
            "authorized": False,
            "real": "NOT_RUN",
            **_balance(db, owner, row["monthFen"], _month()),
        }

    def view(self, user):
        with self.library.transaction() as db:
            return self._view(db, user)

    def save(self, user, data):
        owner = user["id"]
        key = data.get("key", "")
        limit = data["monthFen"]
        if not (
            type(key) is str
            and (not key or (key.isascii() and key.isprintable() and 8 <= len(key.strip()) <= 512))
            and all(
                type(data[k]) is int and 0 <= data[k] <= MAX_FEN
                for k in ("monthFen", "version", "revision")
            )
        ):
            raise AccountError(400, "请核对密钥和月度预算")
        with self.library.transaction() as db:
            row = _row(db, owner)
            svc = model_service(self.root, user, write=True)
            role = svc.get_role("A02")
            if (row["version"], role.revision) != (data["version"], data["revision"]):
                raise AccountError(409, "请重新读取配置")
            if (
                row["state"] in ("INSTALLING", "PENDING")
                and limit
                and time.time() - row["issued"] < TTL
            ):
                raise AccountError(409, "本次安装尚未结束")
            if limit or key:
                if role.configured and not _compatible(role):
                    raise AccountError(409, "当前 A02 使用其他配置")
                if not key and not role.api_key_configured:
                    raise AccountError(400, "首次保存需要密钥")
                if key or not role.enabled or role.timeout_seconds > 30:
                    svc.update_role(
                        "A02",
                        provider="deepseek",
                        model="deepseek-flash",
                        base_url=role.base_url if role.configured else "https://api.deepseek.com",
                        enabled=True,
                        temperature=role.temperature if role.configured else 0.0,
                        max_tokens=role.max_tokens if role.configured else 8192,
                        timeout_seconds=min(role.timeout_seconds, 30) if role.configured else 30,
                        api_key=key or None,
                        actor=user["username"],
                    )
            origin = _origin(self.root, owner)
            if limit and not origin:
                raise AccountError(409, "请核对版本")
            same = bool(origin and row["origin"] == origin)
            previous = row["binding"] if same else None
            job = None
            state = "PAUSED"
            issued = int(time.time())
            version = row["version"] + 1
            if limit:
                if previous and row["state"] == "INSTALLED":
                    state = "INSTALLED"
                else:
                    state = "PENDING"
                    job = {
                        "owner": owner,
                        "origin": origin,
                        "version": version,
                        "job": uuid4().hex,
                        "issued": issued,
                        "monthFen": limit,
                        "binding": previous,
                    }
            db.execute(
                "INSERT OR REPLACE INTO personal_model_access VALUES(?,?,?,?,?,?,?,?)",
                (
                    owner,
                    version,
                    limit,
                    origin,
                    state,
                    previous,
                    job["job"] if job else None,
                    issued,
                ),
            )
            _audit(db, user, "保存个人模型预算" if limit else "暂停个人模型预算", user["username"])
            return self._view(db, user), job

    def work(self, job):
        # No request or API key captured. A stopped or superseded job cannot become active.
        owner = job["owner"]
        with _LOCK:
            with self.library.transaction() as db:
                row = _row(db, owner)
                if (
                    not _matches(row, job)
                    or row["binding"] != job["binding"]
                    or _effective(row, _origin(self.root, owner)) != "PENDING"
                ):
                    return
                db.execute(
                    "UPDATE personal_model_access SET state='INSTALLING' WHERE owner=?", (owner,)
                )
            ok = False
            try:
                if self.run:
                    ok = self.run(self.root, job) is True
            except Exception:  # noqa: BLE001 - never relay worker diagnostics or local paths
                ok = False
            with self.library.transaction() as db:
                row = _row(db, owner)
                if _matches(row, job) and row["state"] == "INSTALLING":
                    ok = ok and _effective(row, _origin(self.root, owner)) == "INSTALLING"
                    bound = job["binding"] or job["job"] if ok else row["binding"]
                    db.execute(
                        "UPDATE personal_model_access SET state=?,binding=? WHERE owner=?",
                        ("INSTALLED" if ok else "FAILED", bound, owner),
                    )

    def prepare_readiness(
        self, plan, pending, request, observations, *, trusted_registry, installation, window=None
    ):
        """Internal workspace entry only. Preserve every host check before reserving.

        A reservation is not a signed readiness statement. An unknown outcome
        remains reserved until the trusted account usage delivery arrives.
        """
        from poc.model_gateway.x02_preparation import prepare_readiness

        require(trusted_registry.get("source") == "CONTROLLED_HOST")
        owner = trusted_registry["account_id"]
        evidence = prepare_readiness(
            plan,
            pending,
            request,
            observations,
            trusted_registry=trusted_registry,
            current_origin=lambda: account_binding(self.root, owner),
            installation=installation,
        )
        self.reserve(
            owner,
            trusted_registry["custody"]["origin"],
            plan["run"],
            trusted_registry["limit_fen"],
            month=dict(plan["request"]["scopes"])["global_monthly"],
            window=window,
        )
        return evidence

    def reserve(self, owner, origin, run, fen, *, month=None, window=None):
        """Additional account ceiling. No web endpoint, host authorization or unverified refund."""
        require(type(fen) is int and 0 < fen <= MAX_FEN and re.fullmatch("[a-f0-9]{32}", run))
        with self.library.transaction() as db:
            row = _row(db, owner)
            require(
                row["state"] == "INSTALLED"
                and row["binding"]
                and row["origin"] == origin
                and origin
                and origin == _origin(self.root, owner)
            )
            active = _month()
            require(month is None or month == active)
            month = active
            available = _balance(
                db,
                owner,
                row["monthFen"],
                month,
                functional=window is not None and window.functional,
            )["remainingFen"]
            require(available is not None and available >= fen)
            require(not db.execute("SELECT 1 FROM model_usage WHERE eventId=?", (run,)).fetchone())
            if window is not None:
                require(_review_remaining(db, owner, window) >= fen)
            try:
                db.execute(
                    "INSERT INTO personal_model_holds VALUES (?,?,?,?,?)",
                    (run, owner, month, fen, row["version"]),
                )
                if window is not None:
                    db.execute("""CREATE TABLE IF NOT EXISTS personal_model_review (
                        run TEXT PRIMARY KEY REFERENCES personal_model_holds(run),
                        reserved_at TEXT NOT NULL)""")
                    db.execute(
                        "INSERT INTO personal_model_review VALUES (?,?)",
                        (run, datetime.now(UTC).isoformat(timespec="microseconds")),
                    )
            except sqlite3.IntegrityError:
                require(False)
