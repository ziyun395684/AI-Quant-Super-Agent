"""Host-owned registration and an immutable, publicly signable one-shot plan."""

from __future__ import annotations

import os
import re
import stat
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from poc.model_gateway._x02_loopback import offline
from poc.model_gateway.call_gate import CallRejected, CallRequest
from poc.model_gateway.flash_billing import FlashRates
from poc.model_gateway.flash_preflight import FLASH_BASIS, inspect_saved
from poc.model_gateway.research_roles import _encode, _load
from poc.model_gateway.role_model_config import RoleModelConfigService
from poc.model_gateway.x02_host import USAGE_BASIS, ProbeTarget
from poc.model_gateway.x02_protocol import VERIFICATION_TOKENS, digest
from poc.security.model_secret_store import LocalModelSecretStore
from poc.security.sandbox_fixture_staging import read_staged_file

LEGACY_SCHEMA = "AQS.T12.Host.1"
USER_SCHEMA = "AQS.T12.Host.2"


def require(ok: object) -> None:
    if not ok:
        raise CallRejected("controlled A02 precondition failed")


def instant(value: str) -> datetime:
    moment = datetime.fromisoformat(value)
    require(moment.tzinfo is not None and moment.utcoffset() == timedelta(0))
    return moment


def _regular(path: Path) -> os.stat_result:
    info = path.lstat()
    require(path.resolve(strict=True) == path and stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    return info


class _SyntheticStore(LocalModelSecretStore):
    def get(self, secret_id: str) -> str:
        # A lab process cannot send a real key even with a copied configuration.
        require(offline() and secret_id == "role-model-A02")
        return "synthetic-t12-loopback"


@dataclass(frozen=True)
class Layout:
    registry: Path
    config: Path
    state: Path
    inbox: Path
    lab: bool

    @classmethod
    def locate(cls, root: Path | None) -> Layout:
        if root is not None:
            require(offline() and root.is_absolute() and root.resolve(strict=True) == root)
            return cls(
                root / "registry.json", root / "config", root / "state", root / "inbox", True
            )
        # Live locations cannot be selected by the caller or the dashboard.
        require(
            os.name == "posix"
            and os.geteuid() != 0
            and os.getenv("AQS_PROFILE") == "CONTROLLED_HOST"
            and not os.getenv("LAB_OFFLINE")
            and not os.getenv("AQS_V33_LAB_HOST")
        )
        return cls(
            Path("/etc/aqs-t12/registry.json"),
            Path("/data"),
            Path("/var/lib/aqs-t12"),
            Path("/run/aqs-t12"),
            False,
        )

    def validate(self):
        for directory in (self.state, self.inbox):
            require(directory.resolve(strict=True) == directory and directory.is_dir())
        if not self.lab:
            info = self.state.stat()
            require(info.st_uid == os.geteuid() and info.st_mode & 0o077 == 0)

    def read_registry(self) -> dict:
        info = _regular(self.registry)
        if not self.lab:
            folder = self.registry.parent.stat()
            require(
                folder.st_uid == info.st_uid == 0 and not (info.st_mode | folder.st_mode) & 0o022
            )
        return _load(read_staged_file(self.registry, 8192))

    def _check_account_mount(self, owner: str):
        # Only this account and its A02 credential may be visible here.
        # Do not mount an entire workspace or the old shared console.
        directory = self.config / "owners" / owner
        master = self.config / ".secrets"
        secrets = directory / ".secrets"
        for folder, allowed in (
            (self.config, {"owners", ".secrets"}),
            (self.config / "owners", {owner}),
            (directory, {"models.sqlite3", ".secrets"}),
            (secrets, {"role-model-A02.secret"}),
            (master, {"accounts-v1.secret"}),
        ):
            require(folder.resolve(strict=True) == folder)
            require(os.statvfs(folder).f_flag & os.ST_RDONLY)
            require({p.name for p in folder.iterdir()} == allowed)
        for path in (
            directory / "models.sqlite3",
            master / "accounts-v1.secret",
            secrets / "role-model-A02.secret",
        ):
            info = _regular(path)
            require(os.statvfs(path).f_flag & os.ST_RDONLY)
            if path.suffix == ".secret":
                require(info.st_uid == os.geteuid() and info.st_mode & 0o077 == 0)

    def service(self, registry: dict):
        """Construct inert handles only. Recovery must work without mounted credentials."""
        if registry.get("schema") == USER_SCHEMA:
            owner = registry["account_id"]
            require(re.fullmatch("[0-9a-f]{32}", owner))
            directory = self.config / "owners" / owner
            secrets = directory / ".secrets"
            if self.lab:
                store = _SyntheticStore(secrets)
            else:
                from poc.security.workspace_vault import WorkspaceVault

                store = WorkspaceVault(
                    secrets, owner, LocalModelSecretStore(self.config / ".secrets")
                )
            return RoleModelConfigService(directory / "models.sqlite3", store)
        database = self.config / "model-config.sqlite3"
        secrets = self.config / "model-secrets"
        store = _SyntheticStore if self.lab else LocalModelSecretStore
        return RoleModelConfigService(database, store(secrets))

    def target(self, r: dict) -> ProbeTarget:
        require(r["source"] == ("TEST_TRANSPORT" if self.lab else "CONTROLLED_HOST"))
        require(type(r["revision"]) is int and r["revision"] > 0)
        require(type(r["timeout_seconds"]) in {int, float} and 0 < r["timeout_seconds"] <= 30)
        require(type(r["limit_fen"]) is int and 0 < r["limit_fen"] <= 2**31 - 1)
        service = self.service(r)
        _regular(service.database)
        info = _regular(service.secrets.root / "role-model-A02.secret")
        if r.get("schema") == USER_SCHEMA:
            if not self.lab:
                self._check_account_mount(r["account_id"])
                from poc.model_gateway.x02_custody import verify_installation

                proof = self.registry.parent / "account-proof.json"
                current = _regular(proof)
                require(current.st_uid == 0 and current.st_mode & 0o022 == 0)
                verify_installation(self.config, r, read_staged_file(proof, 65536))
            require(inspect_saved(service).get("version_record") is True)
        if self.lab:
            require(
                r["peer"] == "127.0.0.1"
                and re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}(/v1)?", r["base_url"])
            )
        else:
            require(info.st_uid == os.geteuid() and info.st_mode & 0o077 == 0)
            require(os.statvfs(self.config).f_flag & os.ST_RDONLY)
            require(os.statvfs(service.secrets.root).f_flag & os.ST_RDONLY)
            require(inspect_saved(service)["configuration"] == "MATCH")
        target = ProbeTarget.register_flash(
            service,
            revision=r["revision"],
            peer=r["peer"],
            source=r["source"],
            rates=FlashRates(**r["rates"]),
            basis=_basis(r),
            verification_tokens=r.get("verification_tokens"),
        )
        require(
            target.base_url == r["base_url"]
            and target.model == r["model"]
            and target.timeout == r["timeout_seconds"]
            and target.key_generation
        )
        return target


def registry_schema(r: dict) -> str:
    """Select an explicit policy without downgrading malformed or expired registrations."""
    require(type(r) is dict)
    modern = "schema" in r
    bound = modern and r.get("source") == "CONTROLLED_HOST"
    functional = "verification_tokens" in r
    if modern:
        require(r["schema"] == USER_SCHEMA and re.fullmatch("[0-9a-f]{32}", r["account_id"]))
    require(
        set(r)
        == {
            "source",
            "model",
            "base_url",
            "revision",
            "peer",
            "rates",
            "limit_fen",
            "timeout_seconds",
            "valid_from",
            "valid_until",
            "keys",
        }
        | ({"schema", "account_id"} if modern else set())
        | ({"custody"} if bound else set())
        | ({"verification_tokens"} if functional else set())
    )
    keys = r["keys"]
    require(type(keys) is dict)
    if modern:
        require({"requester", "system"} <= set(keys) <= {"requester", "system", "meter"})
    else:
        require(set(keys) == {"requester", "approver", "auditor", "meter"})
    require(
        len(set(keys.values())) == len(keys)
        and all(re.fullmatch("[a-f0-9]{64}", v) and int(v, 16) > 0 for v in keys.values())
    )
    if bound:
        custody = r["custody"]
        require(
            type(custody) is dict
            and set(custody) == {"origin", "recipient", "max_output_tokens"}
            and all(
                type(custody[k]) is str
                and re.fullmatch("[a-f0-9]{64}", custody[k])
                and int(custody[k], 16) > 0
                for k in ("origin", "recipient")
            )
            and custody["recipient"] not in keys.values()
            and type(custody["max_output_tokens"]) is int
            and 1 <= custody["max_output_tokens"] <= 256
        )
    if functional:
        require(bound and "meter" not in keys and type(r["verification_tokens"]) is int)
        installed = r["custody"]["max_output_tokens"]
        require(
            0 < r["verification_tokens"] <= (VERIFICATION_TOKENS if installed == 256 else installed)
        )
    return USER_SCHEMA if modern else LEGACY_SCHEMA


def _validate(r: dict) -> None:
    registry_schema(r)
    now = datetime.now(UTC)
    start, end = instant(r["valid_from"]), instant(r["valid_until"])
    require(start <= now < end and end - start <= timedelta(minutes=30))


def _basis(r: dict) -> str:
    return (
        USAGE_BASIS if r.get("schema") == USER_SCHEMA and "meter" not in r["keys"] else FLASH_BASIS
    )


def _consent(r: dict) -> dict:
    return {
        "account_id": r["account_id"],
        "confirm_single_service_recovery": True,
        "operation_mode": "APPROVAL",
        "metering": "INDEPENDENT_BILL" if "meter" in r["keys"] else USAGE_BASIS,
    }


def validate_plan_policy(plan: dict) -> None:
    """Also validate on recovery without requiring an unexpired grant or credential access."""
    r = plan["registry"]
    require(plan["schema"] == registry_schema(r))
    if plan["schema"] == USER_SCHEMA:
        require(_encode(plan["user_authorization"]) == _encode(_consent(r)))
        if "verification_tokens" in r:
            require(plan["request"]["max_output_tokens"] == r["verification_tokens"])
        require(plan["request"]["actor"] == subject(r, "requester"))
        require(dict(plan["request"]["scopes"])["project"] == "x02-" + r["account_id"])
    else:
        require("user_authorization" not in plan)


def make_plan(layout: Layout) -> dict:
    r = layout.read_registry()
    _validate(r)
    target = layout.target(r)
    modern = r.get("schema") == USER_SCHEMA
    now = datetime.now(UTC)
    scopes = tuple(
        sorted(
            {
                "global_daily": now.date().isoformat(),
                "global_monthly": now.strftime("%Y-%m"),
                "project": "x02-" + r["account_id"] if modern else "x02",
                "task": "x02-single",
            }.items()
        )
    )
    run = uuid4().hex
    req = target.prepare(
        actor=subject(r, "requester"),
        scopes=scopes,
        fence=1,
        lease=run,
        expires_at=instant(r["valid_until"]),
    )
    require(target.quote.ceiling(req) == r["limit_fen"])
    require(target.functional is ("verification_tokens" in r))
    if target.functional:
        require(target.output_limit == r["verification_tokens"])
    return {
        "schema": USER_SCHEMA if modern else LEGACY_SCHEMA,
        **({"user_authorization": _consent(r)} if modern else {}),
        "run": run,
        "registry": r,
        "generation_binding": target.key_generation,
        "request": req.metadata(),
        "calls": 1,
        "retries": 0,
        "data": "SYNTHETIC",
        "stop_after_attempt": True,
    }


def subject(registry: dict, who: str) -> str:
    identity = who + "-" + digest(bytes.fromhex(registry["keys"][who]))
    if registry.get("schema") == USER_SCHEMA and who == "requester":
        return identity + "-" + registry["account_id"]
    return identity


def request_for(plan: dict, approval_id: str | None = None) -> CallRequest:
    metadata = plan["request"]
    return CallRequest(
        **{
            **metadata,
            "scopes": tuple(tuple(pair) for pair in metadata["scopes"]),
            "expires_at": instant(metadata["expires_at"]),
            "approval_id": approval_id,
        }
    )


def snapshot(plan: dict) -> ProbeTarget:
    """Rebuild from the protected plan for recovery without touching any credential."""
    r = plan["registry"]
    rates = FlashRates(**r["rates"])
    req = request_for(plan)
    from poc.model_gateway.flash_preflight import FLASH_ENDPOINT

    return ProbeTarget(
        "deepseek",
        r["base_url"],
        r["model"],
        r["revision"],
        plan["generation_binding"],
        float(r["timeout_seconds"]),
        req.max_output_tokens,
        r["peer"],
        FLASH_ENDPOINT,
        _basis(r),
        rates.quote(),
        r["source"],
        rates,
        functional="verification_tokens" in r,
    )


def recheck(layout: Layout, plan: dict) -> None:
    validate_plan_policy(plan)
    r = layout.read_registry()
    _validate(r)
    require(_encode(r) == _encode(plan["registry"]))
    target = layout.target(r)
    require(_encode(asdict(target)) == _encode(asdict(snapshot(plan))))
    req = request_for(plan)
    require(
        target.prepare(
            actor=subject(r, "requester"),
            scopes=req.scopes,
            fence=1,
            lease=plan["run"],
            expires_at=instant(r["valid_until"]),
        )
        == req
        and target.quote.ceiling(req) == r["limit_fen"]
    )
