"""Drive stock selection in an already provisioned, authorized LAB SQLite store."""

import argparse
import json
import os
import sqlite3
import sys
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from pathlib import Path

from sqlalchemy import URL, create_engine, inspect
from sqlalchemy.exc import SQLAlchemyError

from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.model_gateway.offline import Fixture, Outcome, Usage
from poc.research.feedback_semantics import feedback_blocks_selection
from poc.research.lab_mission import VALUE_DIMENSIONS, LabMission
from poc.scheduler.agent_roster import AgentId
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.security.control import OperationBlocked, SafetyControl

_V2_SYMBOLS = ("000001", "000002", "000003")
_V2_FIRST = datetime(2026, 10, 1, 7, tzinfo=UTC)
_V2_CALENDAR = tuple(_V2_FIRST + timedelta(days=i) for i in range(72))
_V2_REFS = {
    "pool_ref": "fixture-stock-v33",
    "calendar_ref": "fixture-calendar-v33",
    "clock_policy_ref": "rolling-split-v2",
    "execution_ref": "next-close-fixture-v2",
    "evaluation_ref": "provisional-v33",
}
_V2_EVALUATION = Path(__file__).resolve().parents[1] / "config/evaluation_defaults.json"


def _v2_mock(request, messages):
    """Explicit V2 fixture: answers only from the request context, never pre-filled trades."""
    role = request.role.value
    refs = tuple(request.refs)
    context = dict(request.context)
    if role == "A01":
        candidates = context["candidates"]
        if len(candidates) == 1:
            candidate, = candidates
            ref = candidate["snapshot_refs"][-1]
            body = {
                "opportunity_id": "OPP-" + candidate["symbol"],
                "market": "STOCK", "pool_ref": context["pool_ref"], "candidate_refs": [ref],
                "as_of": context["decision_time"], "period": "1d",
                "feature_refs": ["volume_lots"],
                "observed_facts": [{"text": "Volume observed", "evidence_refs": [ref]}],
                "regime": "SYNTH", "quality_flags": [],
            }
        else:
            body = {"opportunities": [
                {"topic_ref": item["topic_ref"], "feature": "volume_lots",
                 "fact": "Volume observed", "evidence_ref": item["snapshot_refs"][-1]}
                for item in candidates
            ]}
    elif role == "A00":
        parent = context.get("parent_ref")
        required = context.get("required_actions")
        offers = context["opportunities"]
        topics = [item["topic_ref"] for item in offers]
        # Prefer evidence of rising volume without a large price move.
        preferred = max(
            offers, key=lambda x: (Fraction(x["volume_change"]), -abs(Fraction(x["close_change"])),
                                   x["topic_ref"]),
        )
        selected = context["parent_topic"] if required else preferred["topic_ref"]
        act = "CHANGE_METHOD" if required else "NEW_TOPIC"
        search = context.get("search")
        if search:
            choice = next((row for row in search if row[1] != "ABANDON"
                           and (not required or row[0] == selected)), None)
            if choice is None:
                selected, act = None, "NO_OP"
            else:
                selected = choice[0]
                if not required and choice[1] == "RETEST":
                    act = "REPLICATE"
        memory_refs = [parent] if parent else []
        if selected and not required:
            for lesson in context.get("reviewed_memory", ()):
                if lesson["topic"] == selected:
                    memory_refs.append(lesson["memory_id"])
                    if lesson["cause"] == "SUCCESS":
                        act = "REPLICATE"
                    else:
                        selected, act = None, "WAIT_NEW_DATA"
                    break
        body = {
            "decision_id": f"DEC-V33-R{request.round_no}", "action": act,
            "selected_ref": selected, "alternatives": topics,
            "rejected_reasons": {
                topic: {"code": "LOWER_NOVELTY", "detail": "Keep parent" if required else "Lower volume/price rank"}
                for topic in topics if topic != selected
            },
            "memory_refs": memory_refs,
            "expected_information": 0.5, "cost_ceiling": 0.0,
            "change_from_parent": "Use full holding horizon" if required else None,
        }
        if search:
            if selected is None:
                body["change_from_parent"] = None
            for topic, _, reason, _, _ in search:
                if topic != selected:
                    body["rejected_reasons"][topic] = {
                        "code": "LOWER_TESTABILITY" if reason else "LOWER_NOVELTY",
                        "detail": reason.split("_")[0] if reason else "Rank",
                    }
    elif role == "A02":
        holding = (
            3
            if context.get("require_material_change") or context.get("round_no", 1) > 1
            else 2
        )
        body = {
            "mechanism": "Volume expansion predicts next-close strength.",
            "alternative": "Volume spikes may be noise.",
            "domain": "STOCK",
            "signal_time": "next-close",
            "direction": "LONG",
            "holding": holding,
            "benchmark": "V33-BENCH",
            "prediction": "High volume closes higher next bar.",
            "falsifier": "No entries or negative return.",
            "permitted_features": ["close", "volume_lots"],
            "parameter_space": {"min_volume_lots": 50},
            "negative_control": "Shuffled volume series.",
        }
        if "search" in context:
            price, volume = context["search"]["pattern"]
            if not context.get("require_material_change"):
                body["holding"] = 2
            body.update(
                mechanism=f"Conditional strength on price {price} and volume {volume} prior day.",
                alternative="Price alone predicts the move.",
                prediction="Higher next close after joint signal.",
                parameter_space={"price": price, "volume": volume},
                negative_control="Remove volume gate.",
            )
    elif role == "A04":
        hypothesis = context["hypothesis"]
        exit_after = hypothesis["holding"] if context["action"] in ("CHANGE_METHOD", "REVISE") else 1
        params = hypothesis["parameter_space"]
        if context.get("explore"):
            def move(op, name):
                field = ["field", name]
                return [op, field, ["lag", field, 1]]
            entry = ["and", move(params["price"], "close"), move(params["volume"], "volume_lots")]
        else:
            entry = ["gt", ["field", "volume_lots"], ["int", params["min_volume_lots"]]]
        body = {
            "schema": "StrategySpec.v2",
            "market": "STOCK",
            "period": "1d",
            "entry": entry,
            "exit": [
                "or",
                ["ge", ["held_sessions"], ["int", exit_after]],
                ["lt", ["field", "close"], ["int", 1]],
            ],
            "sizing": {"kind": "target_weight_bps", "value": 5000},
            "execution_ref": "next-close-v2",
            "risk_ref": "host-policy-fixture-v2",
        }
        if context.get("explore"):
            body["exit"] = ["ge", ["held_sessions"], ["int", hypothesis["holding"]]]
    elif role == "A09":
        body = {"ref": refs[0], "disposition": "KEEP", "reason": "Frozen candidate archived"}
    else:
        raise ValueError(f"unexpected V2 mock role {role}")
    return Fixture(Outcome.RESPONSE, "v33-review", json.dumps(body, separators=(",", ":")), Usage(8, 8))


def _workspace_prepare(workspace: Path, *, write: bool, initialize: bool) -> dict:
    """Create only missing temporary synthetic workspace files; never clear existing data."""
    if write:
        if workspace.exists() and not workspace.is_dir():
            raise ValueError("WORKSPACE_NOT_A_DIRECTORY")
        if workspace.is_dir() and any(workspace.iterdir()):
            known = ("tasks.db", "bars.db", "data", "memory.db")
            if not any((workspace / name).exists() for name in known):
                raise ValueError("WORKSPACE_NOT_EMPTY")
        workspace.mkdir(parents=True, exist_ok=True)
    elif not workspace.is_dir():
        raise ValueError("WORKSPACE_NOT_INITIALIZED")
    root = workspace / "data"
    database = workspace / "tasks.db"
    snapshots = workspace / "bars.db"
    memory = workspace / "memory.db"
    if not write:
        if not database.is_file() or not snapshots.is_file():
            raise ValueError("WORKSPACE_NOT_INITIALIZED")
        return {"root": root, "database": database, "snapshots": snapshots, "memory": memory}
    engine = create_engine(URL.create("sqlite", database=str(database)))
    try:
        had_control = inspect(engine).has_table("safety_control_state")
        journal = SyntheticTaskJournal(engine)
        journal.initialize()
        control = SafetyControl(engine, services=("scheduler",), local_fixture=True)
        control.initialize()
        if initialize and not had_control:
            snapshot = control.snapshot()
            control.acknowledge_stopped(
                service_id="scheduler", fencing_token=snapshot.fencing_token
            )
            control.recover(
                actor="v33-cli-fixture",
                reason="temporary offline synthetic workspace",
                human_confirmed=True,
            )
            control.set_operation_mode(
                "AUTONOMOUS",
                actor="v33-cli-fixture",
                reason="temporary offline synthetic workspace",
                human_confirmed=True,
            )
        root.mkdir(exist_ok=True)
        for index, symbol in enumerate(_V2_SYMBOLS):
            csv_path = root / f"{symbol}.csv"
            if csv_path.exists():
                continue
            rows = "".join(
                f"{day.date()},{symbol},{10 + i + index},{10 + i + index},"
                f"{10 + i + index},{10 + i + index},100\n"
                for i, day in enumerate(_V2_CALENDAR)
            )
            csv_path.write_text(
                "日期,股票代码,开盘,收盘,最高,最低,成交量\n" + rows, encoding="utf-8"
            )
        store = FrozenOHLCVStore(snapshots)
        return {
            "root": root,
            "database": database,
            "snapshots": snapshots,
            "memory": memory,
            "journal": journal,
            "control": control,
            "store": store,
        }
    except Exception:
        engine.dispose()
        raise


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


class _SpecParser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("INVALID_CLI_ARGUMENTS")


def _stock_main(argv: list[str]) -> int:
    """Run a disposable synthetic T07 mission and print its validated projection."""
    from scripts.stock_e2e_fixture import CASES, prepare_stock_case

    parser = _SpecParser(description="Offline synthetic stock closure", allow_abbrev=False)
    parser.add_argument("--stock-e2e", choices=CASES, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    scope = None
    try:
        args = parser.parse_args(argv)
        service, spec, scope = prepare_stock_case(args.workspace, args.stock_e2e)
        if args.stock_e2e == "veto":
            from scripts.stock_veto_fixture import seed_veto

            seed_veto(service, spec, scope)
        result = service.run_stock(spec)
        report = service.stock_report(spec.mission_id)
        if result != report:
            raise RuntimeError("stock closure readback mismatch")
        print(json.dumps(report, allow_nan=False))
        return 0
    except (ValueError, PermissionError, OperationBlocked) as exc:
        allowed = {
            "INVALID_CLI_ARGUMENTS",
            "WORKSPACE_NOT_EMPTY",
            "LOCAL_WORKSPACE_REQUIRED",
            "LAB_OFFLINE_REQUIRED",
        }
        reason = str(exc) if str(exc) in allowed else "STOCK_CLOSURE_REJECTED"
        print(json.dumps({"state": "REJECTED", "reason": reason}))
        return 2
    except (OSError, RuntimeError, KeyError, TypeError, SQLAlchemyError, sqlite3.Error):
        print(json.dumps({"state": "FAILED", "reason": "STOCK_CLOSURE_UNAVAILABLE"}))
        return 3
    finally:
        if scope is not None:
            scope.journal.engine.dispose()


def _spec_main(argv: list[str]) -> int:
    """V3.3 entry. The operator registry is separate from untrusted MissionSpec."""
    from poc.research.mission_service import LabHostScope, MissionService, MissionServiceError
    from poc.research.mission_spec import MissionSpecError, load_mission_spec
    from poc.security.authz import Principal, Role, ServerAuthorizer

    parser = _SpecParser(description="V3.3 Mission specification entry", allow_abbrev=False)
    parser.add_argument(
        "action",
        choices=("plan", "start", "tick", "run", "status", "archive", "pause", "resume", "stop"),
    )
    parser.add_argument("--spec", type=Path)
    parser.add_argument("--mission")
    parser.add_argument("--mock", action="store_true")
    parser.add_argument("--explore", action="store_true", help="Stratified V2 training comparisons")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--pipeline", choices=("LAB_V1", "AUTONOMOUS_V2"), default="LAB_V1")
    parser.add_argument("--workspace", type=Path)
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
        if args.explore and args.pipeline != "AUTONOMOUS_V2":
            raise ValueError("EXPLORATION_REQUIRES_AUTONOMOUS_V2")
        if args.workspace and args.pipeline != "AUTONOMOUS_V2":
            raise ValueError("WORKSPACE_REQUIRES_AUTONOMOUS_V2")
        refs = dict(_V2_REFS)
        # The built-in registry has metadata only: plan does not provision a single file.
        scope = LabHostScope(
            **refs, explore=args.explore,
            symbols=_V2_SYMBOLS,
            calendar=_V2_CALENDAR,
            evaluation_config=_V2_EVALUATION,
        )
        authorizer = None
        credential = None
        host_path = os.environ.get("AQS_V33_LAB_HOST")
        refs["explore"] = args.explore
        if args.workspace:
            workspace = args.workspace.resolve()
            options = dict(
                refs,
                symbols=_V2_SYMBOLS,
                calendar=_V2_CALENDAR,
                evaluation_config=_V2_EVALUATION,
                root=(workspace / "data").resolve(),
                snapshot_path=(workspace / "bars.db").resolve(),
                memory_database=(workspace / "memory.db").resolve(),
                v2_mock=_v2_mock,
            )
            database = (workspace / "tasks.db").resolve()
            if args.action == "plan":
                if database.is_file():
                    engine = create_engine(
                        URL.create("sqlite", database=str(database)),
                        creator=lambda p=database: sqlite3.connect(
                            p.as_uri() + "?mode=ro", uri=True
                        ),
                    )
                    options["journal"] = SyntheticTaskJournal(engine)
            elif args.action == "stop":
                where = {
                    "symbols": (),
                    "calendar": (),
                    "root": (workspace / "data").resolve(),
                    "snapshot_path": (workspace / "bars.db").resolve(),
                    "memory_database": (workspace / "memory.db").resolve(),
                    "evaluation_config": _V2_EVALUATION,
                }
                if database.is_file():
                    engine = create_engine(URL.create("sqlite", database=str(database)))
                    where.update(
                        journal=SyntheticTaskJournal(engine),
                        control=SafetyControl(engine, services=("scheduler",)),
                    )
                options = dict(refs, **where)
            elif args.action in {"run", "start"}:
                layout = _workspace_prepare(workspace, write=True, initialize=True)
                engine = layout["journal"].engine
                options.update(
                    root=layout["root"].resolve(),
                    store=layout["store"],
                    journal=layout["journal"],
                    control=layout["control"],
                    memory_database=layout["memory"].resolve(),
                )
            else:
                layout = _workspace_prepare(workspace, write=False, initialize=False)
                engine = create_engine(URL.create("sqlite", database=str(layout["database"])))
                options.update(
                    root=layout["root"].resolve(),
                    store=FrozenOHLCVStore(layout["snapshots"]),
                    journal=SyntheticTaskJournal(engine),
                    control=SafetyControl(engine, services=("scheduler",)),
                    memory_database=layout["memory"].resolve(),
                )
            scope = LabHostScope(**options)
            credential = "local-fixture-operator"
            principal = Principal("V33_LOCAL_FIXTURE", Role.HUMAN_ADMIN, "LOCAL_FIXTURE_ONLY")
            authorizer = ServerAuthorizer(
                lambda token: principal if token == credential else None
            )
        elif host_path:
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
                        creator=lambda p=database: sqlite3.connect(
                            p.as_uri() + "?mode=ro", uri=True
                        ),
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
                    if args.pipeline == "AUTONOMOUS_V2":
                        options["v2_mock"] = _v2_mock
                # Explicit local fixture registration by the trusted CLI operator, not a
                # request-supplied role or production identity. No external transport exists.
                credential = "local-fixture-operator"
                principal = Principal("V33_LOCAL_FIXTURE", Role.HUMAN_ADMIN, "LOCAL_FIXTURE_ONLY")
                authorizer = ServerAuthorizer(
                    lambda token: principal if token == credential else None
                )
            scope = LabHostScope(**options)
        service = MissionService(
            (scope,), authorizer=authorizer, credential=credential, pipeline=args.pipeline
        )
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
    if "--stock-e2e" in argv or any(arg.startswith("--stock-e2e=") for arg in argv):
        return _stock_main(argv)
    # Legacy scripts retain their exact invocation and result semantics.
    if (
        "--spec" in argv
        or any(arg.startswith("--spec=") for arg in argv)
        or "--pipeline" in argv
        or any(arg.startswith("--pipeline=") for arg in argv)
        or "--workspace" in argv
        or any(arg.startswith("--workspace=") for arg in argv)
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
