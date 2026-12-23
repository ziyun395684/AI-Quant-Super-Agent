"""Validate local evidence and replay the selected market in a new synthetic store."""

import argparse
import json
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from tools.aqs_v33 import acceptance as audit
from tools.aqs_v33 import verification_replay as lab
from tools.aqs_v33 import verification_report as summary
from tools.aqs_v33.check_plan import parse


def exit_code(status, errors, *, strict):
    if errors:
        return 2
    return int(strict and status != "PASS")


def _save(path, data):
    with path.open("x", encoding="utf8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)


def _local(path):
    lab.require(
        not str(path).startswith(("//", "\\\\")) and not path.is_symlink(), "local storage only"
    )
    result = path.absolute()
    lab.require(result.resolve() == result, "indirect path")
    return result


def collect(root, store, out, markets, strict, *, mission=None):
    lab.offline()
    errors = []
    gaps = []
    report = {
        "schema": "AQS.Verification.1",
        "status": "PARTIAL",
        "at": datetime.now(UTC).isoformat(),
        "markets": {},
        "strict": strict,
        "errors": errors,
        "external_calls": 0,
        "cost_minor": 0,
        "profile": "LAB_OFFLINE",
        "mission": mission,
        "scope": "FRESH_SYNTHETIC_ONLY",
        "grants": [],
    }
    try:
        pins = audit.load(audit.file(root, audit.INPUTS))
        table, _, _ = parse(audit.file(root, "MASTER_TODO_V3_3.md").read_text(encoding="utf8"))
        lab.require(isinstance(pins["inventory"], str), "missing input inventory")
        source = audit.source_digest(root, inventory=pins["inventory"])
        report["source"] = source
        lab.require(
            pins["schema"] == "AQS.T41.Baseline.1" and pins["source"] == source,
            "unreviewed code or configuration",
        )
        lab.require(pins["engineering"]["source"] == source, "expired engineering evidence")
        tasks = summary.observations(store, table, pins, markets)
        report["tasks"] = tasks
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError):
        errors.append("SOURCE_PLAN_OR_BASELINE_INVALID")
        tasks = {}
    trace = {}
    engineering = {}
    if tasks:
        try:
            observed = audit.trace(root)
            lab.require(audit.digest(observed) == pins["trace"], "mapping changed")
            trace = observed
            report["trace"] = trace
            report["legacy_coverage"] = {
                key: {
                    task: tasks[task]["state"] if task in tasks else "OUT_OF_SCOPE" for task in ids
                }
                for key, ids in trace["migration"].items()
            }
            gaps.extend(
                {"column": "original_requirements", "item": key, "state": item["status"]}
                for key, item in trace["requirements"].items()
                if item["status"] != audit.STATUS[0]
            )
            gaps.extend(
                {"column": "openspec", "item": key, "remaining": n}
                for key, n in trace["open_changes"].items()
                if n
            )
        except (OSError, ValueError, IndexError, TypeError, KeyError):
            errors.append("TRACE_INVALID")
        try:
            engineering = summary.checks(store, pins["engineering"])
            report["engineering"] = engineering
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            errors.append("ENGINEERING_EVIDENCE_INVALID")
    for market in markets:
        proof = None
        missing = []
        if tasks:
            try:
                proof = lab.replay(market, out, mission=mission)
                _save(out / (market + ".json"), proof)
            except (
                ArithmeticError,
                ImportError,
                LookupError,
                OSError,
                RuntimeError,
                TypeError,
                ValueError,
                sqlite3.Error,
            ) as exc:
                # Do not echo host paths or exception bodies. Fail the checked scope.
                errors.append(market + ":REPLAY_FAILED:" + type(exc).__name__)
                proof = None
            columns, missing, invalid = summary.columns(market, tasks, proof, engineering, trace)
            errors.extend(task for task in invalid if task not in errors)
            gaps.extend(missing)
        else:
            columns = {
                name: {"state": "NOT_VERIFIED", "gaps": ["BASELINE"]} for name in summary.COLUMNS
            }
            gaps.append({"market": market, "item": "BASELINE", "column": "engineering"})
        item = {
            "columns": columns,
            "status": "PARTIAL" if not proof or not tasks or missing else "PASS",
        }
        if proof:
            item.update(replay=market + ".json", digest=audit.hash_file(out / (market + ".json")))
        report["markets"][market] = item
    if not gaps and not errors:
        report["status"] = "PASS"
    report["gap_count"] = len(gaps)
    report["exit_code"] = exit_code(report["status"], errors, strict=strict)
    _save(out / "gaps.json", gaps)
    report["gaps_digest"] = audit.hash_file(out / "gaps.json")
    _save(out / "report.json", report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, help="new local directory (default: unique local artifacts folder)"
    )
    parser.add_argument("--mission", help="new synthetic Mission ID for one market only")
    parser.add_argument("--require", choices=("mechanism", "complete"), default="mechanism")
    parser.add_argument("--market", type=str.upper, choices=(*audit.MARKETS, "ALL"), default="ALL")
    parser.add_argument("--evidence-root", type=Path, default=ROOT / "artifacts/v33")
    parser.add_argument("--strict", "--require-complete", action="store_true")
    args = parser.parse_args(argv)
    try:
        lab.offline()
        store = _local(args.evidence_root)
        if args.mission is not None:
            lab.require(args.market != "ALL", "one market per named mission")
        out = _local(args.output or ROOT / "artifacts/v33" / ("verification-" + uuid4().hex))
        out.mkdir(parents=True, exist_ok=False)
        report = collect(
            ROOT,
            store,
            out,
            audit.MARKETS if args.market == "ALL" else [args.market],
            args.strict or args.require == "complete",
            mission=args.mission,
        )
    except (ValueError, OSError, RuntimeError) as exc:
        print("Verification unavailable:", type(exc).__name__, file=sys.stderr)
        return 2
    if not args.output:
        print(out.relative_to(ROOT).as_posix())
    print(
        json.dumps(
            {k: report[k] for k in ("status", "gap_count", "exit_code", "errors", "cost_minor")}
        )
    )
    return report["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
