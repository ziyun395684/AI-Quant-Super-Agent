"""Drive stock selection in an already provisioned, authorized LAB SQLite store."""

import argparse
import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from sqlalchemy import URL, create_engine

from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.model_gateway.offline import Fixture, Outcome, Usage
from poc.research.lab_mission import VALUE_DIMENSIONS, LabMission
from poc.scheduler.agent_roster import AgentId
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.security.control import SafetyControl


def _mock(request, messages):
    """Explicit fixture: nominate the top ranked reference and choose a bounded hypothesis."""
    body = {"ref": request.refs[0]}
    if request.role is AgentId.A00:
        body["decision"] = "SELECT"
        if request.round_no == 2:
            features = json.loads(messages[-1].content)
            oos = features["feedback"]["oos"]
            # Fixture policy: after a traded, unsuccessful result, try a new declining setup.
            ref = next(
                (
                    ref
                    for ref, values in features["opportunities"].items()
                    if values[-1] == "CLOSE_FALL"
                ),
                None,
            )
            body = (
                {"decision": "SELECT", "ref": ref}
                if (
                    oos
                    and oos["fills"] > 0
                    and "CASH_BASELINE_NOT_EXCEEDED" in features["feedback"]["failure_codes"]
                    and ref
                )
                else {"decision": "NO_OP", "ref": None}
            )
    if request.role is AgentId.A02:
        features = json.loads(messages[-1].content)
        opportunity = features["opportunity"] if isinstance(features, dict) else features
        body["method"] = "MOMENTUM" if opportunity[-1] == "CLOSE_RISE" else "REVERSION"
    if request.role is AgentId.A04:
        features = json.loads(messages[-1].content)
        body = {"operator": features["operator"], "window": features["window"]}
    return Fixture(Outcome.RESPONSE, "review", json.dumps(body), Usage(0, 0))


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("run", "start", "tick", "status", "archive"))
    parser.add_argument("--mock", action="store_true", required=True)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--snapshots", type=Path, required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--backup-root", type=Path)
    parser.add_argument("--min-volume-lots", type=int, default=1)
    parser.add_argument("--sell-surcharge-ticks", type=int, default=0)
    parser.add_argument("--evaluation-config", type=Path, help="enable bounded R2 stock evaluation")
    parser.add_argument(
        "--value-weights",
        type=int,
        nargs=4,
        metavar=VALUE_DIMENSIONS,
        help="provisional host ranking weights (each 0–100)",
    )
    parser.add_argument("--session-calendar", type=datetime.fromisoformat, nargs="+")
    parser.add_argument("--embargo-sessions", type=int, default=0)
    parser.add_argument("--blind-sessions", type=datetime.fromisoformat, nargs="+", default=())
    parser.add_argument("--blind-manifest-digest")
    parser.add_argument("--mission", required=True)
    parser.add_argument("--fence", type=int, required=True)
    parser.add_argument("--symbols", nargs="+", required=True)
    parser.add_argument("--sessions", type=datetime.fromisoformat, nargs="+", required=True)
    parser.add_argument("--as-of", type=datetime.fromisoformat, required=True)
    parser.add_argument("--memory", type=Path)
    parser.add_argument("--oos-sessions", type=datetime.fromisoformat, nargs="+", default=())
    parser.add_argument("--second-sessions", type=datetime.fromisoformat, nargs="+", default=())
    parser.add_argument("--second-oos-sessions", type=datetime.fromisoformat, nargs="+", default=())
    args = parser.parse_args(argv)
    if args.action == "run" and not (
        args.oos_sessions and args.second_sessions and args.second_oos_sessions
    ):
        parser.error("run requires --oos-sessions, --second-sessions and --second-oos-sessions")
    if not args.database.is_file() or not args.snapshots.is_file():
        parser.error("pre-provisioned LAB journal and snapshot databases are required")
    engine = create_engine(URL.create("sqlite", database=str(args.database)))
    try:
        runner = LabMission(
            SyntheticTaskJournal(engine),
            SafetyControl(engine, services=("scheduler",)),
            FrozenOHLCVStore(args.snapshots),
            fence=args.fence,
            mission_id=args.mission,
            root=args.root,
            symbols=tuple(args.symbols),
            sessions=tuple(args.sessions),
            as_of=args.as_of,
            mock=_mock,
            memory_database=args.memory,
            oos_sessions=tuple(args.oos_sessions),
            second_sessions=tuple(args.second_sessions),
            second_oos_sessions=tuple(args.second_oos_sessions),
            backup_root=args.backup_root,
            session_calendar=tuple(args.session_calendar) if args.session_calendar else None,
            embargo_sessions=args.embargo_sessions,
            blind_sessions=tuple(args.blind_sessions),
            blind_manifest_digest=args.blind_manifest_digest,
            value_weights=tuple(args.value_weights) if args.value_weights else None,
            min_volume_lots=args.min_volume_lots,
            sell_surcharge_ticks=args.sell_surcharge_ticks,
            evaluation_config=args.evaluation_config,
        )
        if args.action == "run":
            print(json.dumps(runner.run()))
        elif args.action == "archive":
            try:
                print(json.dumps(runner.archive()))
            except KeyError as exc:
                parser.error(str(exc))
        else:
            state = {"start": runner.start, "tick": runner.tick, "status": runner.status}[
                args.action
            ]()
            print(json.dumps(asdict(state)))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
