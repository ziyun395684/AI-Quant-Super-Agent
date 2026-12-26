"""T37. Incremental official daily reports and an offline TDX reconciliation."""

import argparse
import json
import sys
import warnings
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poc.backtest.exchange_ledger import compare
from poc.data.exchange_delivery import PAIR, freeze_rb
from poc.data.exchange_history import Archive, _atomic, digest, encode
from poc.data.exchange_venues import VENUES, UnquotedContracts, fetch_day
from poc.data.shfe_daily import shfe_day

ROOT = Path(__file__).resolve().parents[1] / "artifacts" / "exchange-history"
TDX = Path("D:/tongdaxin/vipdoc/ds/lday")
SUPPORTED = ("SHFE", *VENUES)


def report(venue, day, read):
    if venue == "SHFE":
        return shfe_day(day, read)
    with warnings.catch_warnings(record=True) as notes:
        warnings.simplefilter("always")
        rows = fetch_day(venue, day, read)
    if any(not isinstance(note.message, UnquotedContracts) for note in notes):
        raise ValueError("unexpected exchange parser warning")
    return {"rows": rows, "excluded": [cid for note in notes for cid in note.message.contracts]}


def sync(args, days):
    archive = Archive(ROOT, online=args.online)
    failed = 0
    total = 0
    for venue in dict.fromkeys(args.venue or SUPPORTED):
        for day in days:

            def build(read, current=day, origin=venue):
                return report(origin, current, read)

            summary = {"venue": venue, "day": str(day)}
            try:
                if args.reindex:
                    key = archive.reindex(venue, day, build)
                else:
                    key = archive.update(venue, day, build, refresh=args.refresh)
                data = archive.replay(key, build)
                summary.update(
                    status="OBSERVED",
                    snapshot=key,
                    contracts=len(data["rows"]),
                    excluded=len(data.get("zero_volume", data.get("excluded", []))),
                )
            except (
                OSError,
                HTTPException,
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
                OverflowError,
            ) as exc:
                failed += 1
                summary.update(status="UNVERIFIED", reason=type(exc).__name__)
                if type(exc) is ValueError:
                    summary["detail"] = str(exc)[:110]
            total += 1
            print(json.dumps(summary, sort_keys=True), flush=True)
    return 2 if not total or failed else 0


def reconcile(archive, *, research=False):
    tape, manifest = freeze_rb(archive, TDX, research=research)
    n = len(tape) // 2
    # Fixed accounting exercise. No search over roll dates or prices.
    targets = tuple(
        (PAIR[0], 1) if i < 5 else (PAIR[1], 1) if i < 10 else (PAIR[1], -1) if i < 15 else None
        for i in range(n)
    )
    settlements = compare(tape, targets, 10_000_000)
    if not (
        any(len(r.legs) == 2 and r.legs[0].contract != r.legs[1].contract for r in settlements)
        and any(r.position and r.position[1] < 0 for r in settlements)
        and settlements[-1].position is None
    ):
        raise ValueError("incomplete ledger exercise")
    ledger = [asdict(r) | {"day": r.day.isoformat()} for r in settlements]
    doc = {
        "schema": "AQS.T37.Exchange.1",
        "source": manifest,
        "settlements": ledger,
        "targets": targets,
        "cash_cents": 10_000_000,
        "slippage_ticks": 1,
        "fees": "exchange_only",
        "execution": "next_close",
        "status": "HOST_RECONCILED",
        "qualification": False,
    }
    payload = encode(doc)
    sha = digest(payload)
    path = archive.root / "verified" / (sha + ".json")
    if path.exists():
        if path.read_bytes() != payload:
            raise ValueError("ledger archive conflict")
    else:
        _atomic(path, payload)
    print(
        json.dumps(
            {
                "status": doc["status"],
                "delivery_count": len(PAIR),
                "verified": len(manifest["verified"]),
                "layout": manifest["layout"],
                "sessions": n,
                "legs": sum(len(r.legs) for r in settlements),
                "sha256": sha,
                "external_calls_to_model": 0,
            },
            sort_keys=True,
        )
    )
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    cmd = parser.add_subparsers(dest="action", required=True)
    update = cmd.add_parser("sync", help="request or reverify official daily reports")
    update.add_argument("--venue", action="append", choices=SUPPORTED)
    update.add_argument("--from", dest="start", type=date.fromisoformat, required=True)
    update.add_argument("--through", type=date.fromisoformat)
    update.add_argument(
        "--latest", action="store_true", help="extend to last completed weekday in Shanghai"
    )
    update.add_argument(
        "--refresh",
        action="store_true",
        help="re-fetch corrections without erasing earlier evidence",
    )
    update.add_argument(
        "--reindex",
        action="store_true",
        help="rebuild normalized hashes offline from existing source bytes",
    )
    check = cmd.add_parser("reconcile", help="verify the reviewed non-delivery pair against TDX")
    check.add_argument(
        "--two-windows", action="store_true", help="freeze both 19-session research windows"
    )
    for sub in (update, check):
        sub.add_argument(
            "--online", action="store_true", help="permit official public HTTPS reports only"
        )
    args = parser.parse_args(argv)
    if args.action == "reconcile":
        try:
            return reconcile(Archive(ROOT, online=args.online), research=args.two_windows)
        except (
            OSError,
            HTTPException,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            OverflowError,
        ) as exc:
            print(
                json.dumps(
                    {
                        "status": "UNVERIFIED",
                        "reason": type(exc).__name__,
                        "detail": str(exc)[:110] if type(exc) is ValueError else "",
                    }
                )
            )
            return 2
    if (
        (args.refresh and not args.online)
        or (args.reindex and args.online)
        or (args.latest and args.through)
    ):
        parser.error("conflicting sync modes")
    end = args.through or args.start
    if args.latest:
        now = datetime.now(timezone(timedelta(hours=8)))
        end = now.date() - timedelta(days=int(now.hour < 18))
        while end.weekday() >= 5:
            end -= timedelta(days=1)
    if not 0 <= (end - args.start).days <= 366:
        parser.error("select at most one year in chronological order")
    days = [args.start + timedelta(days=i) for i in range((end - args.start).days + 1)]
    return sync(args, [d for d in days if d.weekday() < 5])


if __name__ == "__main__":
    raise SystemExit(main())
