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
from poc.model_gateway.flash_preflight import inspect_saved
from poc.model_gateway.research_roles import _encode, _load
from poc.model_gateway.role_model_config import RoleModelConfigService
from poc.model_gateway.x02_host import ProbeTarget
from poc.model_gateway.x02_protocol import digest
from poc.security.model_secret_store import LocalModelSecretStore
from poc.security.sandbox_fixture_staging import read_staged_file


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

    def service(self):
        database = self.config / "model-config.sqlite3"
        secrets = self.config / "model-secrets"
        store = _SyntheticStore if self.lab else LocalModelSecretStore
        return RoleModelConfigService(database, store(secrets))

    def target(self, r: dict) -> ProbeTarget:
        require(r["source"] == ("TEST_TRANSPORT" if self.lab else "CONTROLLED_HOST"))
        require(type(r["revision"]) is int and r["revision"] > 0)
        require(type(r["timeout_seconds"]) in {int, float} and 0 < r["timeout_seconds"] <= 30)
        require(type(r["limit_fen"]) is int and 0 < r["limit_fen"] <= 2**31 - 1)
        service = self.service()
        _regular(service.database)
        info = _regular(service.secrets.root / "role-model-A02.secret")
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
        )
        require(
            target.base_url == r["base_url"]
            and target.model == r["model"]
            and target.timeout == r["timeout_seconds"]
            and target.key_generation
        )
        return target


def _validate(r: dict) -> None:
    require(
        type(r) is dict
        and set(r)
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
    )
    keys = r["keys"]
    require(type(keys) is dict and set(keys) == {"requester", "approver", "auditor", "meter"})
    require(
        len(set(keys.values())) == 4
        and all(re.fullmatch("[a-f0-9]{64}", v) and int(v, 16) > 0 for v in keys.values())
    )
    now = datetime.now(UTC)
    start, end = instant(r["valid_from"]), instant(r["valid_until"])
    require(start <= now < end and end - start <= timedelta(minutes=30))


def make_plan(layout: Layout) -> dict:
    r = layout.read_registry()
    _validate(r)
    target = layout.target(r)
    now = datetime.now(UTC)
    scopes = tuple(
        sorted(
            {
                "global_daily": now.date().isoformat(),
                "global_monthly": now.strftime("%Y-%m"),
                "project": "x02",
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
    return {
        "schema": "AQS.T12.Host.1",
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
    return who + "-" + digest(bytes.fromhex(registry["keys"][who]))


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
    from poc.model_gateway.flash_preflight import FLASH_BASIS, FLASH_ENDPOINT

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
        FLASH_BASIS,
        rates.quote(),
        r["source"],
        rates,
    )


def recheck(layout: Layout, plan: dict) -> None:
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
