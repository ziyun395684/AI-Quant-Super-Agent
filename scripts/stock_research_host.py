"""Single-use continuation of the owner's installed research host, with one shared cap."""

import json
import sys
import traceback
from contextlib import closing
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from poc.dashboard import model_access as access
from poc.research import t18_protocol as p
from scripts import t12_operator as op
from scripts import t18_access
from scripts import t18_stock as base

# Conservative start, before the first local preflight for this batch.
BATCH = datetime(2026, 12, 25, 15, 14, tzinfo=UTC)
LIMIT = 500
COMMON = (
    *base.FILES,
    "scripts/stock_research_host.py",
    "poc/model_gateway/usage.py",
    "poc/dashboard/workspace_library.py",
    "poc/model_gateway/x02_provider.py",
)
T18 = "62886df637e32cbfbf35702c3d84684e8052c37536ef701d60f97e96f1a6e920"


def approved_sources(files):
    return {k: p.digest((base.ROOT / k).read_bytes()) for k in files}


def review(evidence, source):
    raw = (evidence / "review.json").read_bytes()
    data = json.loads(raw)
    p.require(
        data["reviewer"]
        and data["reviewer"] != "operator"
        and data["status"] == "PASS"
        and data["sha256"] == source,
        "independent review",
    )
    return p.digest(raw)


def ceiling(root, owner, window, maximum):
    with op.ws._reader(
        root / "library.sqlite3", {"personal_model_holds", "model_usage", "personal_model_review"}
    ) as db:
        remaining = access._review_remaining(db, owner, window)
    p.require(0 < maximum <= remaining <= LIMIT, "batch limit")
    return remaining


class StockHost(base.Station):
    def _sources(self):
        return approved_sources(self.files)

    def _review(self):
        return review(self.evidence, self._sources())

    def _prepare(self, start, peer):
        root, owner = self.root, self.owner
        op._memory()
        meta = op.ws.account_binding(root, owner)
        origin = op.c.origin_digest(meta)
        p.require(base.installed(root, owner) and meta["model"] == p.MODEL, "binding")
        version, balance = base.budget_state(root, owner, origin)
        tariff = op.tariff(start)
        # Overlapping leases count every admitted attempt from the same original
        # batch epoch. Monthly and atomic per-request reservations remain in force.
        window = replace(
            tariff,
            starts=BATCH,
            ceiling_fen=LIMIT,
            functional=True,
            deadline=min(start + timedelta(minutes=20), tariff.tariff_end - timedelta(seconds=45)),
        )
        rates = window.rates
        maximum = self.calls * rates.amount(
            0, self.gateway_type.input_limit, self.gateway_type.output_limit
        )
        now = base.now()
        p.require(
            BATCH <= start <= now < window.deadline
            and op.tariff(now).rates == rates
            and maximum <= min(self.cap, balance["remainingFen"]),
            "cost",
        )
        remaining = ceiling(root, owner, window, maximum)
        p.require(p.digest((base.EVIDENCE / "result.json").read_bytes()) == T18, "prerequisite")
        data = self._history()
        service = access.model_service(root, {"id": owner})
        target = base.ProbeTarget.register_flash(
            service,
            revision=meta["revision"],
            peer=peer,
            source="CONTROLLED_HOST",
            rates=rates,
            basis=base.USAGE_BASIS,
            verification_tokens=self.gateway_type.output_limit,
        )
        p.require(
            target.model == p.MODEL and target.key_generation and target.timeout <= 30, "target"
        )
        target.verify_config(service)
        plan = {
            "task": self.task,
            "mission": self.mission_id,
            "history": data,
            "host": self._sources(),
            "owner": p.digest(owner),
            "origin": origin,
            "account_version": version,
            "model": p.MODEL,
            "route": "api.deepseek.com",
            "price": asdict(rates),
            "batch_start": BATCH.isoformat(),
            "batch_limit_fen": LIMIT,
            "batch_remaining_fen": remaining,
            "start": start.isoformat(),
            "end": window.deadline.isoformat(),
            "peer": peer,
            "max_calls": self.calls,
            "max_fen": maximum,
            "prior": base.prior(),
            "t18": T18,
            "fields": list(self.fields),
            "policy": "one-use, only anonymous bins, no retry of dispatched calls",
        }
        return plan, service, target, window, balance

    @classmethod
    def prepare(cls, root, owner, register):
        probe = cls.__new__(cls)
        probe.root, probe.owner = root, owner
        plan, _, target, _, balance = probe._prepare(base.now(), op.handshake.resolve()[0])
        with closing(base.open_channel(target, target.timeout)) as channel:
            target.verify_channel(channel)
        if register:
            plan["review"] = probe._review()
            folder = root.parent / cls.mission_id
            folder.mkdir()
            op.ws._root(folder)
            op.ui.private_write(folder / "plan.dpapi", plan)
        visible = {
            k: plan[k]
            for k in (
                "mission",
                "max_fen",
                "max_calls",
                "batch_remaining_fen",
                "start",
                "end",
                "model",
                "price",
            )
        }
        print(
            json.dumps(
                {
                    **visible,
                    "registered": register,
                    "approval": p.digest(plan),
                    "history": p.digest(plan["history"]),
                    "balance": balance,
                    "free_kib": op._memory(),
                    "calls": 0,
                }
            )
        )
        return True


def execute(cls):
    root = op._read_home()
    folder = root.parent / cls.mission_id
    args = sys.argv[1:]
    if args == ["stop"]:
        op.ws._root(folder)
        (folder / "STOP").touch(exist_ok=True)
        return True
    op._memory()
    with t18_access.registered(root) as owner:
        if args in (["plan"], ["check"]):
            return cls.prepare(root, owner, args[0] == "plan")
        op.ws._root(folder)
        return cls(root, owner, folder, args[1]).run()


def main(cls):
    try:
        ok = execute(cls)
    except Exception as error:  # noqa: BLE001
        # Exception text can include provider text or local account metadata.
        print(
            json.dumps(
                {
                    "state": "BLOCKED",
                    "error": type(error).__name__,
                    "where": [
                        [Path(f.filename).name, f.name, f.lineno]
                        for f in traceback.extract_tb(error.__traceback__)[-10:]
                    ],
                }
            )
        )
        ok = False
    raise SystemExit(0 if ok else 1)
