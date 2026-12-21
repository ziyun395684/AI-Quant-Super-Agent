"""Drive stock selection in an already provisioned, authorized LAB SQLite store."""

import argparse
import json
import os
import sqlite3
import sys
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import URL, create_engine
from sqlalchemy.exc import SQLAlchemyError

from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.model_gateway.offline import Fixture, Outcome, Usage
from poc.research.feedback_semantics import feedback_blocks_selection
from poc.research.lab_mission import VALUE_DIMENSIONS, LabMission
from poc.scheduler.agent_roster import AgentId
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.security.control import OperationBlocked, SafetyControl


def _mock(request, messages):
    """Explicit fixture: nominate the top ranked reference and choose a bounded hypothesis."""
    body = {"ref": request.refs[0]}
    if request.role is AgentId.A00:
        body["decision"] = "SELECT"
        if request.round_no == 2:
            features = json.loads(messages[-1].content)
            feedback = features["feedback"]
            # Consume the versioned semantics; legacy feedback without it stays fail-closed.
            semantics = feedback.get("failure_semantics")
            if (
                not isinstance(semantics, dict)
                or semantics.get("schema") != "FeedbackV2"
                or feedback_blocks_selection(semantics)
            ):
                return Fixture(
                    Outcome.RESPONSE,
                    "review",
                    json.dumps({"decision": "NO_OP", "ref": None}),
                    Usage(0, 0),
                )
            oos = feedback["oos"]
            causes = semantics["causes"]
            actions = semantics["allowed_actions"]
            # Fixture policy: only when evidence is valid, a round trip closed, actual net return
            # is not above the frozen cash baseline, the cash-baseline cause is present with the
            # matching allowed action, and a legal new declining candidate exists.
            ref = next(
                (
                    ref
                    for ref, values in features["opportunities"].items()
                    if values[-1] == "CLOSE_FALL"
                ),
                None,
            )
            if feedback.get("fixture_mode") == "LEGACY_FIXTURE":
                # Pre-V3.3 three-session routing fixture: keep its decision-chain behaviour as a
                # historical control only. It is never counted as a valid V3.3 two-round result.
                allowed = (
                    oos
                    and oos["fills"] > 0
                    and "CASH_BASELINE_NOT_EXCEEDED" in feedback["failure_codes"]
                    and ref
                )
            else:
                allowed = (
                    oos
                    and oos["fills"] > 0
                    and oos["completed_trades"] > 0
                    and "BELOW_OR_EQUAL_CASH" in causes
                    and "SELECT_NEW_OPPORTUNITY" in actions
                    and "NO_MODEL_RETRY" not in actions
                    and "STOP_NEW_SIDE_EFFECTS" not in actions
                    and ref
                )
            body = (
                {"decision": "SELECT", "ref": ref}
                if allowed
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


def _spec_main(argv: list[str]) -> int:
    """V3.3 entry. The operator registry is separate from untrusted MissionSpec."""
    from poc.research.mission_service import LabHostScope, MissionService, MissionServiceError
    from poc.research.mission_spec import MissionSpecError, load_mission_spec
    from poc.security.authz import Principal, Role, ServerAuthorizer

    class SpecParser(argparse.ArgumentParser):
        def error(self, message):
            raise ValueError("INVALID_CLI_ARGUMENTS")

    parser = SpecParser(description="V3.3 Mission specification entry", allow_abbrev=False)
    parser.add_argument(
        "action",
        choices=("plan", "start", "tick", "run", "status", "archive", "pause", "resume", "stop"),
    )
    parser.add_argument("--spec", type=Path)
    parser.add_argument("--mission")
    parser.add_argument("--mock", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = None
    spec = None
    engine = None
    try:
        args = parser.parse_args(argv)
        if args.spec:
            spec = load_mission_spec(args.spec)
        if args.action in {"plan", "run", "start"} and spec is None:
            raise ValueError("SPEC_REQUIRED")
        if args.action not in {"plan", "run", "start"} and not args.mission:
            raise ValueError("MISSION_REQUIRED")
        if args.dry_run and args.action != "plan":
            raise ValueError("DRY_RUN_PLAN_ONLY")
        if args.action in {"run", "start"} and not args.mock:
            raise ValueError("EXPLICIT_MOCK_REQUIRED")
        if args.mission and spec and args.mission != spec.mission_id:
            raise ValueError("MISSION_ID_MISMATCH")
        refs = {
            "pool_ref": "fixture-stock-v33",
            "calendar_ref": "fixture-calendar-v33",
            "clock_policy_ref": "rolling-split-v2",
            "execution_ref": "next-close-fixture-v2",
            "evaluation_ref": "provisional-v33",
        }
        # The built-in registry has metadata only: plan does not provision a single file.
        first = datetime(2026, 10, 1, 7, tzinfo=UTC)
        scope = LabHostScope(
            **refs,
            symbols=("000001", "000002", "000003"),
            calendar=tuple(first + timedelta(days=i) for i in range(72)),
            evaluation_config=Path(__file__).resolve().parents[1]
            / "config/evaluation_defaults.json",
        )
        authorizer = None
        credential = None
        host_path = os.environ.get("AQS_V33_LAB_HOST")
        if host_path:
            host_file = Path(host_path).resolve(strict=True)
            host = json.loads(host_file.read_text(encoding="utf-8"))
            if (
                not isinstance(host, dict)
                or set(host)
                != {
                    "schema",
                    "symbols",
                    "calendar",
                    "root",
                    "database",
                    "snapshots",
                    "evaluation_config",
                }
                or host["schema"] != "AQS.LocalFixtureHost.v1"
            ):
                raise ValueError("INVALID_LOCAL_FIXTURE_HOST")
            options = dict(refs, symbols=(), calendar=())
            if args.action != "stop":
                options.update(
                    symbols=tuple(host["symbols"]),
                    calendar=tuple(datetime.fromisoformat(day) for day in host["calendar"]),
                    evaluation_config=(host_file.parent / host["evaluation_config"]),
                )
            if args.action == "plan":
                database = (host_file.parent / host["database"]).resolve()
                options.update(
                    root=(host_file.parent / host["root"]).resolve(),
                    snapshot_path=(host_file.parent / host["snapshots"]).resolve(),
                )
                if database.is_file():
                    engine = create_engine(
                        URL.create("sqlite", database=str(database)),
                        creator=lambda: sqlite3.connect(database.as_uri() + "?mode=ro", uri=True),
                    )
                    options["journal"] = SyntheticTaskJournal(engine)
            else:

                def existing(key: str) -> Path:
                    return (host_file.parent / host[key]).resolve(strict=True)

                database = existing("database")
                if not database.is_file():
                    raise ValueError("PREPROVISIONED_FIXTURE_REQUIRED")
                engine = create_engine(URL.create("sqlite", database=str(database)))
                options.update(
                    journal=SyntheticTaskJournal(engine),
                    control=SafetyControl(engine, services=("scheduler",)),
                )
                if args.action != "stop":
                    snapshots = existing("snapshots")
                    root, evaluation = existing("root"), existing("evaluation_config")
                    if not snapshots.is_file() or not root.is_dir() or not evaluation.is_file():
                        raise ValueError("PREPROVISIONED_FIXTURE_REQUIRED")
                    options.update(
                        root=root,
                        store=FrozenOHLCVStore(snapshots),
                        mock=_mock,
                        evaluation_config=evaluation,
                    )
                # Explicit local fixture registration by the trusted CLI operator, not a
                # request-supplied role or production identity. No external transport exists.
                credential = "local-fixture-operator"
                principal = Principal("V33_LOCAL_FIXTURE", Role.HUMAN_ADMIN, "LOCAL_FIXTURE_ONLY")
                authorizer = ServerAuthorizer(
                    lambda token: principal if token == credential else None
                )
            scope = LabHostScope(**options)
        service = MissionService((scope,), authorizer=authorizer, credential=credential)
        result = service.execute(
            args.action, spec=spec, mission_id=args.mission, dry_run=args.dry_run, mock=args.mock
        )
        print(json.dumps(result, ensure_ascii=False))
        return (
            0
            if args.action in {"plan", "status", "stop"}
            or result["state"] not in {"BLOCKED", "REJECTED", "FAILED"}
            else 4
            if result["state"] == "BLOCKED"
            else 2
            if result["state"] == "REJECTED"
            else 3
        )
    except (
        MissionSpecError,
        MissionServiceError,
        ValueError,
        PermissionError,
        OperationBlocked,
    ) as exc:
        print(
            json.dumps(
                {
                    "schema": "MissionResult.v33",
                    "mission_id": spec.mission_id if spec else (args.mission if args else None),
                    "run_id": None,
                    "state": "REJECTED",
                    "reason": str(exc),
                    "model_source": spec.model_source if spec else None,
                    "data_kind": spec.data_kind if spec else None,
                    "round_refs": [],
                    "usage": {},
                    "gate_states": {},
                    "admitted_count": 0,
                    "next_wakeup": None,
                    "evidence_index": [],
                }
            )
        )
        return 2
    except (OSError, RuntimeError, KeyError, TypeError, SQLAlchemyError, sqlite3.Error):
        print(
            json.dumps(
                {
                    "schema": "MissionResult.v33",
                    "mission_id": spec.mission_id if spec else (args.mission if args else None),
                    "run_id": None,
                    "state": "FAILED",
                    "reason": "HOST_OR_RUNTIME_UNAVAILABLE",
                    "model_source": spec.model_source if spec else None,
                    "data_kind": spec.data_kind if spec else None,
                    "round_refs": [],
                    "usage": {},
                    "gate_states": {},
                    "admitted_count": 0,
                    "next_wakeup": None,
                    "evidence_index": [],
                }
            )
        )
        return 3
    finally:
        if engine is not None:
            engine.dispose()


def main(argv=None) -> int | None:
    argv = list(sys.argv[1:] if argv is None else argv)
    # Legacy scripts retain their exact invocation and result semantics.
    if (
        "--spec" in argv
        or any(arg.startswith("--spec=") for arg in argv)
        or (argv and argv[0] in {"plan", "pause", "resume", "stop"})
        or (
            ("--mission" in argv or any(arg.startswith("--mission=") for arg in argv))
            and "--database" not in argv
            and not any(arg.startswith("--database=") for arg in argv)
        )
    ):
        return _spec_main(argv)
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
    sys.exit(main())
