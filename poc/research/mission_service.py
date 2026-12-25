"""Trusted host adapter for the bounded, offline LAB Mission engine.

The journal owns research tasks and results. This table binds the new entry
point to its immutable configuration, consumed windows and dispatch ceiling.
It is not another task scheduler. Interrupted ticks are never replayed here.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from time import time
from typing import TYPE_CHECKING

from sqlalchemy import inspect, select, text
from sqlalchemy.engine import Connection

from poc.backtest.lab_stock_evaluation import build_fold_plan, freeze_evaluation_policy
from poc.backtest.outer_study import OuterStudy, study_workload
from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.model_gateway.lab_roles import MockFixture
from poc.research import opportunity_search, opportunity_usage
from poc.research.autonomous_mission import AutonomousMission, round_archive_key
from poc.research.lab_mission import LabMission
from poc.research.mission_spec import MissionLimits, MissionSpec, parse_mission_spec
from poc.scheduler.mission_worker import DispatchLease
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.task_requests import MAX_WORKER_ROUNDS
from poc.security.application import SafetyControlApplication
from poc.security.authz import Action, ServerAuthorizer
from poc.security.control import OperationBlocked, SafetyControl, operation_mode

if TYPE_CHECKING:
    from poc.research.futures_mission import FuturesHost
    from poc.research.stock_graph import StockGraphHost


def graph_workload(study: OuterStudy, limits: MissionLimits) -> dict:
    """Count one graph round, including candidate comparisons and the later assessment."""
    candidate = {"statistical_trials": 1, "comparison_runs": 2, "backtest_runs": 1}
    candidate["compute_runs"] = candidate["comparison_runs"] + candidate["backtest_runs"]
    assessment = study_workload(replace(study, assessment=True))
    trials = candidate["statistical_trials"] + assessment["statistical_trials"]
    runs = candidate["compute_runs"] + assessment["compute_runs"]
    return {
        "candidate": candidate,
        "study": assessment,
        "statistical_trials": trials,
        "compute_runs": runs,
        "over_budget": trials > limits.strategy_trials_per_round or runs > limits.max_compute_runs,
    }


def _archive_usage(result, interrupted, gate):
    archives = [a["archive"] for a in result["archives"]]
    usage = result["usage"]
    if interrupted or any(opportunity_search.legacy_usage_unknown(a) for a in archives):
        # The role ledger counts local reservations. Without complete transport
        # evidence those rows cannot attest sends or settled token totals.
        usage.update(
            transport_evidence="PARTIAL" if interrupted else "LEGACY_USAGE_UNKNOWN",
            reservations=usage.get("model_calls", 0),
            model_calls=None,
            input_tokens=None,
            output_tokens=None,
        )
        return
    if not archives or any(
        a.get("schema") not in (opportunity_search.SCHEMA, opportunity_search.PREVIOUS_SCHEMA)
        for a in archives
    ):
        return
    totals = {}
    for archive in archives:
        stats = opportunity_usage.usage_stats(archive)
        for key, value in stats.items():
            if archive["exploration"]["stats"][key] != value:
                raise ValueError("archive usage differs from transport evidence")
        updates = opportunity_usage.reconcile_usage(archive, stats, gate)
        if updates:
            result.setdefault("reconciliations", []).extend(updates)
        for key, value in stats.items():
            if key != "source":
                totals[key] = totals.get(key, 0) + value
    if (totals["reservations"], totals["reserved_units"]) != (
        usage.get("model_calls", 0), usage.get("reserved_units", 0)
    ):
        raise ValueError("archive usage differs from reservation ledger")
    usage.update(totals, model_calls=None if totals["unknown_dispatches"] else totals["calls"])


class MissionServiceError(ValueError):
    """Unregistered scope, unsupported configuration or unsafe operation."""


@dataclass(frozen=True)
class LabHostScope:
    pool_ref: str
    calendar_ref: str
    clock_policy_ref: str
    execution_ref: str
    evaluation_ref: str
    symbols: tuple[str, ...]
    calendar: tuple[datetime, ...]
    root: Path | None = None
    journal: SyntheticTaskJournal | None = None
    control: SafetyControl | None = None
    store: FrozenOHLCVStore | None = None
    mock: MockFixture | None = None
    memory_database: Path | None = None
    evaluation_config: Path | None = None
    snapshot_path: Path | None = None
    v2_mock: object | None = None
    v2_role_configs: object | None = None
    v2_call_gate: object | None = None
    v2_permit: object | None = None
    explore: bool = False
    reviewed_memory: Path | None = None
    graph: StockGraphHost | None = None
    futures: FuturesHost | None = None

    def search_enabled(self, limits) -> bool:
        return self.explore or len(self.symbols) > min(3, limits.candidate_count)

    @property
    def refs(self) -> tuple[str, ...]:
        return (
            self.pool_ref,
            self.calendar_ref,
            self.clock_policy_ref,
            self.execution_ref,
            self.evaluation_ref,
        )

    @property
    def identity(self) -> str:
        # Only host-resolved data enters this digest; no host paths are disclosed.
        value = [
            self.refs,
            self.symbols,
            [d.astimezone(UTC).isoformat() for d in self.calendar],
            str(self.root.resolve()) if self.root else None,
            str(self.store.path.resolve())
            if self.store
            else (str(self.snapshot_path.resolve()) if self.snapshot_path else None),
            str(self.memory_database.resolve()) if self.memory_database else None,
            freeze_evaluation_policy(self.evaluation_config) if self.evaluation_config else None,
        ]
        if self.futures is not None:
            value.append(self.futures.identity)
        if self.explore:
            value.append("StockScreening.v1")
        if self.reviewed_memory is not None:
            value.append(["ReviewedMemory.v1",str(self.reviewed_memory.resolve())])
        if self.graph is not None:
            value.append(self.graph.identity)
        return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


WorkerGuard = Callable[[Connection, str], None]


class _ModeBoundControl(SafetyControl):
    """Narrow LAB's existing transaction gate, never replace independent control."""

    def __init__(
        self,
        control: SafetyControl,
        revision: int,
        *,
        started: float | None = None,
        wall_seconds: int = 0,
        worker_guard: WorkerGuard | None = None,
        mission_id: str = "",
        expected_mode: str = "AUTONOMOUS",
    ):
        self._expected_mode = expected_mode
        self.engine = control.engine
        self._delegate = control
        self._revision = revision
        self._started = started
        self._wall_seconds = wall_seconds
        self._worker_guard, self._mission_id = worker_guard, mission_id

    def assert_allowed(self, conn: Connection, fencing_token: int) -> None:
        self._delegate.assert_allowed(conn, fencing_token)
        if (
            self._started is not None
            and not self._started <= time() < self._started + self._wall_seconds
        ):
            raise OperationBlocked("mission durable wall deadline expired")
        row = conn.execute(
            select(operation_mode).where(operation_mode.c.singleton_id == "global")
        ).one()
        if (
            row.mode != self._expected_mode
            or row.revision != self._revision
            or row.scope != "global"
        ):
            raise OperationBlocked("mission operation mode changed")
        if self._worker_guard is not None:
            self._worker_guard(conn, self._mission_id)


_TABLE = "aqs_v33_mission_binding"
_DDL = """CREATE TABLE IF NOT EXISTS aqs_v33_mission_binding (
 mission TEXT PRIMARY KEY, spec TEXT NOT NULL, digest TEXT NOT NULL, scope TEXT NOT NULL,
 pool TEXT NOT NULL, end_session TEXT NOT NULL, offset INTEGER NOT NULL, fence INTEGER NOT NULL,
 mode_revision INTEGER NOT NULL, started REAL NOT NULL, ticks INTEGER NOT NULL DEFAULT 0,
 busy INTEGER NOT NULL DEFAULT 0, paused INTEGER NOT NULL DEFAULT 0, reason TEXT NOT NULL DEFAULT '',
 pipeline TEXT NOT NULL DEFAULT 'LAB_V1', worker_bound INTEGER NOT NULL DEFAULT 0
)"""
_TERMINAL = ("BACKTESTED", "FAILED", "NO_OP", "CANCELLED")


class MissionService:
    def __init__(
        self,
        scopes: tuple[LabHostScope, ...],
        authorizer: ServerAuthorizer | None = None,
        credential: str | None = None,
        pipeline: str = "LAB_V1",
        worker_guard: WorkerGuard | None = None,
        *,
        stock_experiment=None,
    ):
        if pipeline not in ("LAB_V1", "AUTONOMOUS_V2"):
            raise MissionServiceError("unsupported mission pipeline")
        self._scopes = scopes
        self._authorizer, self._credential = authorizer, credential
        self._pipeline = pipeline
        if worker_guard is not None and (
            pipeline != "AUTONOMOUS_V2" or not callable(worker_guard)
        ):
            raise MissionServiceError("worker requires a guarded autonomous V2 service")
        self._worker_guard = worker_guard
        self._stock_experiment = stock_experiment
        if stock_experiment is not None:
            from poc.research.t18_mission import StockExperiment
            from poc.research.t35_mission import EnhancedExperiment

            if (type(stock_experiment) not in (StockExperiment, EnhancedExperiment) or scopes
                    or worker_guard is not None or pipeline != "AUTONOMOUS_V2"):
                raise MissionServiceError("invalid stock host")
        if len({scope.refs for scope in scopes}) != len(scopes):
            raise MissionServiceError("ambiguous host registry")

    def for_worker(self, guard: WorkerGuard) -> MissionService:
        """Bind a host-side lease check. No caller-controlled spec grants this authority."""
        if not callable(guard):
            raise MissionServiceError("worker lease guard required")
        return MissionService(
            self._scopes, self._authorizer, self._credential, self._pipeline, worker_guard=guard
        )

    def _assert_dispatch_owner(self, row):
        # A registered scheduler Mission is reserved before the first signal.
        # An ordinary host callback can only own an unregistered native run.
        owner = 2 if isinstance(self._worker_guard, DispatchLease) else int(self._worker_guard is not None)
        if row._mapping.get("worker_bound", 0) != owner:
            raise MissionServiceError("mission dispatch owner mismatch")

    def _require(self, action: Action):
        if self._authorizer is None:
            raise PermissionError("host authorizer required")
        return self._authorizer.require(self._credential, action)

    def _resolve(self, spec: MissionSpec) -> LabHostScope:
        refs = (
            spec.pool_ref,
            spec.calendar_ref,
            spec.clock_policy_ref,
            spec.execution_ref,
            spec.evaluation_ref,
        )
        scope = next((item for item in self._scopes if item.refs == refs), None)
        if scope is None:
            raise MissionServiceError("unregistered host scope")
        if scope.futures is not None:
            from poc.research.futures_mission import FuturesHost

            if type(scope.futures) is not FuturesHost:
                raise MissionServiceError("invalid futures host")
            scope.futures.validate(scope, spec)
            return scope
        if (
            not scope.symbols
            or len(set(scope.symbols)) != len(scope.symbols)
            or any(not re.fullmatch(r"[0-9]{6}", symbol) for symbol in scope.symbols)
            or any(d.utcoffset() is None or d > datetime.now(UTC) for d in scope.calendar)
            or any(a >= b for a, b in pairwise(scope.calendar))
        ):
            raise MissionServiceError("invalid authorized calendar or pool")
        return scope

    @staticmethod
    def _windows(spec, scope, offset):
        train, oos = (12, 10) if scope.evaluation_config else (3, 3)
        result = []
        for _ in range(min(spec.limits.rounds, MAX_WORKER_ROUNDS)):
            a = scope.calendar[offset : offset + train]
            b = scope.calendar[offset + train + 1 : offset + train + 1 + oos]
            if len(a) != train or len(b) != oos:
                break
            result.append((a, b))
            offset += train + oos + 2
        return result

    def _plan(self, spec, scope, offset=0, *, reservation=False):
        if scope.futures is not None:
            return scope.futures.plan(self, spec, offset)
        limits = spec.limits
        windows = self._windows(spec, scope, offset)
        if self._worker_guard is None:
            windows = windows[:2]
        folds = 0
        if scope.evaluation_config:
            policy = freeze_evaluation_policy(scope.evaluation_config)
            folds = build_fold_plan(n_train=12, policy=policy)["fold_count"]
        # Includes train/OOS, two stress checks, three evaluations per fold,
        # and reserve the same amount for any independent recomputation.
        compute = 2 * (4 + 3 * folds) * limits.rounds
        autonomous = self._pipeline == "AUTONOMOUS_V2"
        allowed_sources = ("MOCK", "TEST_TRANSPORT") if autonomous else ("MOCK",)
        compute_min = limits.rounds if autonomous else compute
        calls_min = 1 if autonomous else 12
        tokens_min = 1 if autonomous else 9000
        reason = ""
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", spec.mission_id):
            reason = "UNSUPPORTED_LAB_IDENTIFIER"
        elif spec.mode != "AUTONOMOUS" and not (
            reservation and autonomous and self._worker_guard is not None
        ):
            reason = "MODE_NOT_IMPLEMENTED"
        elif (
            spec.model_source not in allowed_sources
            or (self._worker_guard is not None and (
                spec.model_source != "MOCK" or limits.cost_minor != 0 or scope.graph is not None
            ))
            or spec.market != "STOCK"
            or spec.data_kind != "SYNTHETIC"
            or spec.allow_real_transport
            or spec.allow_blind
            or spec.allow_live_orders
        ):
            reason = "UNSUPPORTED_TRANSPORT_OR_DATA"
        elif (
            limits.rounds > (MAX_WORKER_ROUNDS if self._worker_guard is not None else 2)
            or len(scope.symbols) > (16 if autonomous else min(3, limits.candidate_count))
            or (scope.explore and not autonomous)
            or limits.concurrency != 1
        ):
            reason = "UNSUPPORTED_LAB_CAPACITY"
        elif len(windows) != limits.rounds or (scope.evaluation_config and not folds):
            reason = "INSUFFICIENT_AUTHORIZED_WINDOWS"
        elif (
            limits.max_compute_runs < compute_min
            or limits.model_calls_per_round < calls_min
            or limits.tokens_per_round < tokens_min
            or limits.repair_per_artifact < 1
            or limits.wall_seconds < 60 * limits.rounds
        ):
            reason = "INSUFFICIENT_RESOURCE_LIMITS"
        result = self._output(spec, "BLOCKED" if reason else "PLANNED", reason)
        result["plan"] = {
            "windows": [
                {
                    "train": [d.isoformat() for d in a],
                    "oos": [d.isoformat() for d in b],
                    "cutoff": a[-1].isoformat(),
                }
                for a, b in windows
            ],
            "scan_ceiling": len(scope.symbols),
            "candidate_ceiling": min(len(scope.symbols), 3, limits.candidate_count),
            "strategy_trials_per_round": 1,
            "folds_per_round": folds,
            "stress_per_round": 2 if scope.evaluation_config else 0,
            "compute_runs_upper": limits.max_compute_runs if autonomous else compute,
            "model_calls_per_round_upper": min(5, limits.model_calls_per_round) if autonomous else 12,
            "tokens_per_round_upper": limits.tokens_per_round if autonomous else 9000,
            "cost_minor_upper": limits.cost_minor if autonomous else 0,
            "wall_deadline": "dispatch boundary, trusted fixture only",
            "evaluation": "V2" if scope.evaluation_config else "LEGACY_DEV",
        }
        if autonomous:
            result["plan"]["pipeline"] = self._pipeline
            if scope.search_enabled(limits):
                result["plan"].update(explore=True, comparison_runs_per_round=2)
        return result

    def plan(self, spec: MissionSpec) -> dict:
        scope = self._resolve(spec)
        offset = 0
        # Metadata-only plans never open a database. Provisioned plans only read.
        if scope.journal is not None and Path(scope.journal.engine.url.database or "").is_file():
            with scope.journal.engine.connect() as conn:
                if inspect(conn).has_table(_TABLE):
                    existing = self._row(conn, spec.mission_id)
                    if existing:
                        self._match(existing, spec, scope)
                        offset = existing.offset
                    else:
                        offset = self._offset(conn, scope)
        result = self._plan(spec, scope, offset)
        if scope.graph is None or self._pipeline != "AUTONOMOUS_V2" or result["state"] == "BLOCKED":
            return result

        # Binding only registers the mission. The graph checks this same demand
        # before dispatch so a refusal can still be journaled and archived.
        from poc.research.stock_graph import StockGraphHost

        if type(scope.graph) is not StockGraphHost:
            raise MissionServiceError("missing registered graph host")
        try:
            scope.graph.validate(spec, scope)
            workload = graph_workload(scope.graph.study, spec.limits)
        except ValueError:
            return self._output(spec, "BLOCKED", "STUDY_UNAVAILABLE")
        study = workload["study"]
        result["plan"].update(
            workload=workload,
            strategy_trials_per_round=workload["statistical_trials"],
            compute_runs_upper=workload["compute_runs"],
            comparison_runs_per_round=workload["candidate"]["comparison_runs"],
            folds_per_round=study["folds"],
            stress_per_round=study["stress_runs"],
        )
        if study["over_family_limit"]:
            result.update(state="BLOCKED", reason="STUDY_UNAVAILABLE")
        elif workload["over_budget"]:
            result.update(state="BLOCKED", reason="BUDGET_EXHAUSTED")
        return result

    @staticmethod
    def _row(conn, mission_id):
        return conn.execute(
            text(f"SELECT * FROM {_TABLE} WHERE mission=:id"), {"id": mission_id}
        ).one_or_none()

    @staticmethod
    def _offset(conn, scope):
        last = conn.execute(
            text(f"SELECT MAX(end_session) FROM {_TABLE} WHERE pool=:pool"),
            {"pool": scope.pool_ref},
        ).scalar()
        return next(
            (
                i
                for i, d in enumerate(scope.calendar)
                if last is None or d.astimezone(UTC).isoformat() > last
            ),
            len(scope.calendar),
        ) + (1 if last else 0)

    @staticmethod
    def _row_pipeline(row):
        mapping = row._mapping if hasattr(row, "_mapping") else row
        value = mapping.get("pipeline", "LAB_V1") if hasattr(mapping, "get") else None
        return value or "LAB_V1"

    @staticmethod
    def _ensure_pipeline_column(conn):
        columns = {column["name"] for column in inspect(conn).get_columns(_TABLE)}
        if "pipeline" not in columns:
            conn.exec_driver_sql(
                f"ALTER TABLE {_TABLE} ADD COLUMN pipeline TEXT NOT NULL DEFAULT 'LAB_V1'"
            )
        if "worker_bound" not in columns:
            conn.exec_driver_sql(
                f"ALTER TABLE {_TABLE} ADD COLUMN worker_bound INTEGER NOT NULL DEFAULT 0"
            )

    def _match(self, row, spec, scope):
        if row.digest != spec.digest or row.scope != scope.identity:
            raise MissionServiceError(
                "mission ID already binds another configuration or host scope"
            )
        if self._row_pipeline(row) != self._pipeline:
            raise MissionServiceError("mission ID already binds another pipeline")

    def _provision(self, scope, spec=None):
        if scope.futures is not None:
            if self._pipeline != "LAB_V1" or self._worker_guard is not None or spec is None:
                raise MissionServiceError("native LAB futures host required")
            return scope.futures.provision(scope, spec)
        autonomous = self._pipeline == "AUTONOMOUS_V2"
        if (
            scope.journal is None
            or scope.control is None
            or scope.root is None
            or scope.store is None
            or (not autonomous and not callable(scope.mock))
            or scope.journal.engine is not scope.control.engine
            or scope.journal.engine.dialect.name != "sqlite"
            or not Path(scope.journal.engine.url.database or "").is_file()
            or not scope.store.path.is_file()
            or not scope.root.is_dir()
        ):
            raise MissionServiceError("preprovisioned isolated LAB host required")
        if not autonomous:
            return
        source = "MOCK" if spec is None else spec.model_source
        if source == "MOCK":
            if not callable(scope.v2_mock):
                raise MissionServiceError("explicit V2 MOCK fixture required")
            return
        from poc.model_gateway.research_roles import FixtureRoleTransport

        if (
            scope.v2_role_configs is None
            or scope.v2_call_gate is None
            or type(getattr(scope.v2_call_gate, "transport", None)) is not FixtureRoleTransport
            or not callable(scope.v2_permit)
        ):
            raise MissionServiceError("controlled V2 TEST_TRANSPORT host required")

    def _runner(self, spec, scope, row):
        windows = self._windows(spec, scope, row.offset)
        first = windows[0]
        second = windows[1] if len(windows) == 2 else ((), ())
        if self._pipeline == "AUTONOMOUS_V2":
            return self._runner_v2(spec, scope, row, windows)
        return LabMission(
            scope.journal,
            _ModeBoundControl(
                scope.control,
                row.mode_revision,
                started=row.started,
                wall_seconds=spec.limits.wall_seconds,
            ),
            scope.store,
            fence=row.fence,
            mission_id=spec.mission_id,
            root=scope.root,
            symbols=scope.symbols,
            sessions=first[0],
            oos_sessions=first[1],
            as_of=first[0][-1],
            mock=scope.mock,
            second_sessions=second[0],
            second_oos_sessions=second[1],
            session_calendar=scope.calendar,
            memory_database=scope.memory_database,
            evaluation_config=scope.evaluation_config,
        )

    def _runner_v2(self, spec, scope, row, windows):
        from poc.model_gateway.research_roles_v2 import (
            ControlledResearchRolesV2,
            MockResearchRolesV2,
        )

        mode_control = _ModeBoundControl(
            scope.control,
            row.mode_revision,
            started=row.started,
            wall_seconds=spec.limits.wall_seconds,
            worker_guard=self._worker_guard,
            mission_id=spec.mission_id,
            expected_mode=spec.mode,
        )
        if spec.model_source == "MOCK":
            roles = MockResearchRolesV2(
                mode_control, fence=row.fence, mission_id=spec.mission_id,
                limits=spec.limits, mock=scope.v2_mock, explore=scope.search_enabled(spec.limits),
                guard=(lambda: runner._check_dispatch())
                if scope.graph is not None or self._worker_guard is not None else None,
                worker_bound=self._worker_guard is not None,
            )
            call_role = roles.invoke
        else:
            roles = ControlledResearchRolesV2(
                scope.v2_role_configs, scope.v2_call_gate, control=mode_control,
                fence=row.fence, mission_id=spec.mission_id, limits=spec.limits,
                explore=scope.search_enabled(spec.limits),
            )
            call_role = lambda request: roles.invoke(request, permit=scope.v2_permit)
        runner = AutonomousMission(
            scope.journal, mode_control, scope.store, fence=row.fence,
            mission_id=spec.mission_id, root=scope.root, symbols=scope.symbols,
            windows=tuple(windows), limits=spec.limits, model_source=spec.model_source,
            call_role=call_role, memory_database=scope.memory_database,
            pool_ref=scope.pool_ref, execution_ref=scope.execution_ref,
            evaluation_ref=scope.evaluation_ref, explore=scope.search_enabled(spec.limits),
            reviewed_memory=scope.reviewed_memory,
            worker_bound=bool(row._mapping.get("worker_bound", 0)),
        )
        return runner

    def open_graph(self, spec: MissionSpec):
        """Only a host provisioned for the restricted graph can use this entry."""
        from poc.research.stock_graph import StockGraph, StockGraphHost

        self._require(Action.CREATE_RESEARCH_PROJECT)
        self._require(Action.ASSIGN_RESEARCH_TASK)
        scope = self._resolve(spec)
        if self._pipeline != "AUTONOMOUS_V2" or type(scope.graph) is not StockGraphHost:
            raise MissionServiceError("missing registered graph host")
        scope.graph.validate(spec, scope)
        scope, row, _ = self._bind(spec)
        return StockGraph(self, spec, scope, row, self._runner(spec, scope, row))

    def reserve_worker(self, spec: MissionSpec, record):
        """Atomically freeze the window allocation and scheduler approval, without starting work."""
        self._require(Action.APPROVE_AUTHORIZATION)
        if self._pipeline != "AUTONOMOUS_V2" or self._worker_guard is None:
            raise MissionServiceError("native worker required")
        self._bind(spec, reserve=record)

    def _bind(self, spec: MissionSpec, *, reserve=None):
        self._require(Action.CREATE_RESEARCH_PROJECT)
        scope = self._resolve(spec)
        self._provision(scope, spec)
        control = scope.control
        snapshot, mode = control.snapshot(), control.operation_mode()
        if (
            mode.mode != spec.mode
            or mode.scope != "global"
            or (
                spec.mode != "AUTONOMOUS"
                and reserve is None
                and not isinstance(self._worker_guard, DispatchLease)
            )
        ):
            raise MissionServiceError("global autonomous mode is not authorized")
        with scope.journal.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            _ModeBoundControl(
                control,
                mode.revision,
                worker_guard=self._worker_guard,
                mission_id=spec.mission_id,
                expected_mode=spec.mode,
            ).assert_allowed(conn, snapshot.fencing_token)
            conn.exec_driver_sql(_DDL)
            self._ensure_pipeline_column(conn)
            row = self._row(conn, spec.mission_id)
            already_bound = row is not None
            if row is not None:
                if reserve is not None:
                    raise MissionServiceError("mission already bound")
                self._match(row, spec, scope)
                self._assert_dispatch_owner(row)
            else:
                if (
                    inspect(conn).has_table("aqs_lab_selection")
                    and conn.execute(
                        text("SELECT 1 FROM aqs_lab_selection WHERE mission=:id"),
                        {"id": spec.mission_id},
                    ).scalar()
                ):
                    raise MissionServiceError("legacy mission ID already exists")
                offset = self._offset(conn, scope)
                plan = self._plan(spec, scope, offset, reservation=reserve is not None)
                if plan["state"] == "BLOCKED":
                    raise MissionServiceError(plan["reason"])
                final = (
                    scope.calendar[-1]
                    if scope.futures is not None
                    else self._windows(spec, scope, offset)[-1][1][-1]
                )
                end = final.astimezone(UTC).isoformat()
                conn.execute(
                    text(f"""INSERT INTO {_TABLE}(mission,spec,digest,scope,pool,end_session,offset,fence,mode_revision,started,pipeline,worker_bound)
                    VALUES(:id,:spec,:digest,:scope,:pool,:end,:offset,:fence,:revision,:started,:pipeline,:worker)"""),
                    {
                        "id": spec.mission_id,
                        "spec": json.dumps(spec.to_dict()),
                        "digest": spec.digest,
                        "scope": scope.identity,
                        "pool": scope.pool_ref,
                        "end": end,
                        "offset": offset,
                        "fence": snapshot.fencing_token,
                        "revision": mode.revision,
                        "started": time(),
                        "pipeline": self._pipeline,
                        "worker": 2 if reserve is not None else int(self._worker_guard is not None),
                    },
                )
                row = self._row(conn, spec.mission_id)
                if reserve is not None:
                    if row is None or row.worker_bound != 2:
                        raise MissionServiceError("worker reservation missing")
                    reserve(conn, plan, row)
        return scope,row,already_bound

    def start(self, spec: MissionSpec) -> dict:
        if self._stock_experiment is not None:
            self._require(Action.CREATE_RESEARCH_PROJECT)
            self._require(Action.ASSIGN_RESEARCH_TASK)
            principal = self._require(Action.APPROVE_AUTHORIZATION)
            return self._stock_experiment.start(spec, principal)
        if self._resolve(spec).graph is not None:
            raise MissionServiceError("restricted graph requires open_graph")
        scope,row,already_bound=self._bind(spec)
        if scope.futures is not None or row.paused or row.busy or row.reason:
            return self.status(spec.mission_id)
        if (
            already_bound
            and self._pipeline == "AUTONOMOUS_V2"
            and inspect(scope.journal.engine).has_table("aqs_v33_rounds")
        ):
            return self.status(spec.mission_id)
        self._runner(spec, scope, row).start()
        return self.status(spec.mission_id)

    def _load(self, mission_id):
        matches = []
        for scope in self._scopes:
            if scope.journal is None or not Path(scope.journal.engine.url.database or "").is_file():
                continue
            with scope.journal.engine.connect() as conn:
                if not inspect(conn).has_table(_TABLE):
                    continue
                row = self._row(conn, mission_id)
            if row is not None:
                spec = parse_mission_spec(row.spec)
                if self._resolve(spec) is scope:
                    self._match(row, spec, scope)
                    if scope.graph is not None:
                        raise MissionServiceError("use the restricted graph controller")
                    matches.append((spec, scope, row))
        if len(matches) != 1:
            raise MissionServiceError("unknown or ambiguous mission")
        return matches[0]

    @staticmethod
    def _output(spec, state, reason=""):
        return MissionService._result(
            spec.mission_id, spec.digest, state, reason, spec.model_source, spec.data_kind
        )

    @staticmethod
    def _result(mission_id, digest, state, reason, model_source, data_kind):
        return {
            "schema": "MissionResult.v33",
            "mission_id": mission_id,
            "run_id": digest,
            "config_digest": digest,
            "state": state,
            "reason": reason,
            "model_source": model_source,
            "data_kind": data_kind,
            "round_refs": [],
            "usage": {"cost_minor": 0},
            "gate_states": {"G6": "NOT_RUN", "G7": "NOT_RUN"},
            "admitted_count": 0,
            "next_wakeup": None,
            "evidence_index": [],
        }

    def status(self, mission_id: str) -> dict:
        self._require(Action.VIEW_AUTHORIZED_PROGRESS)
        result = self._status(mission_id)
        result.pop("archives")
        return result

    def _status(self, mission_id):
        spec, scope, row = self._load(mission_id)
        if scope.futures is not None:
            from poc.research.futures_mission import report

            return report(self, spec, scope, row)
        result = self._output(spec, "READY")
        result["archives"] = []
        if row.reason or row.paused or row.busy:
            result.update(
                state="BLOCKED" if row.reason or row.busy else "PAUSED",
                reason=row.reason
                or ("INTERRUPTED_OR_ACTIVE_TICK" if row.busy else "OPERATOR_PAUSE"),
            )
        elif (
            scope.control.snapshot().fencing_token != row.fence
            or scope.control.snapshot().status != "RUNNING"
            or scope.control.operation_mode().revision != row.mode_revision
        ):
            result.update(state="BLOCKED", reason="INDEPENDENT_CONTROL_CHANGED")
        elif not row.started <= time() < row.started + spec.limits.wall_seconds:
            result.update(state="BLOCKED", reason="MISSION_DEADLINE")
        else:
            with scope.journal.engine.connect() as conn:
                initialized = inspect(conn).has_table(
                    "aqs_v33_rounds"
                    if self._pipeline == "AUTONOMOUS_V2"
                    else "aqs_lab_selection"
                )
            if initialized:
                try:
                    state = self._runner(spec, scope, row).status()
                    result.update(state=state.status, reason=state.reason)
                except (ValueError, KeyError):
                    result.update(state="BLOCKED", reason="MISSION_NOT_STARTED")
            else:
                result.update(state="BLOCKED", reason="MISSION_NOT_STARTED")
        result["usage"]["dispatch_ticks"] = row.ticks
        with scope.journal.engine.connect() as conn:
            if inspect(conn).has_table("aqs_lab_model_calls"):
                count, reserved, inputs, outputs = conn.execute(
                    text("""SELECT COUNT(*), COALESCE(SUM(reserved_units),0),
                    COALESCE(SUM(input_tokens),0), COALESCE(SUM(output_tokens),0)
                    FROM aqs_lab_model_calls WHERE mission=:id"""),
                    {"id": mission_id},
                ).one()
                result["usage"].update(
                    model_calls=count,
                    reserved_units=reserved,
                    input_tokens=inputs,
                    output_tokens=outputs,
                )
            if self._pipeline == "AUTONOMOUS_V2" and inspect(conn).has_table("aqs_v33_role_calls"):
                count, reserved, inputs, outputs, cost = conn.execute(
                    text("""SELECT COUNT(*), COALESCE(SUM(reserved_units),0),
                    COALESCE(SUM(input_tokens),0), COALESCE(SUM(output_tokens),0),
                    COALESCE(SUM(cost_minor),0)
                    FROM aqs_v33_role_calls WHERE mission=:id"""),
                    {"id": mission_id},
                ).one()
                result["usage"].update(
                    model_calls=count,
                    reserved_units=reserved,
                    input_tokens=inputs,
                    output_tokens=outputs,
                    cost_minor=cost,
                )
            if inspect(conn).has_table("aqs_lab_archives"):
                keys = [
                    round_archive_key(mission_id, n)
                    for n in range(1, MAX_WORKER_ROUNDS + 1)
                ]
                stored = conn.exec_driver_sql(
                    "SELECT mission, digest, payload FROM aqs_lab_archives WHERE mission IN ("
                    + ",".join("?" for _ in keys) + ")",
                    tuple(keys),
                ).all()
                stored.sort(key=lambda entry: keys.index(entry.mission))
                for index, entry in enumerate(stored):
                    try:
                        expected = keys[index]
                        if (
                            entry.mission != expected
                            or index >= spec.limits.rounds
                            or hashlib.sha256(entry.payload).hexdigest() != entry.digest
                        ):
                            raise ValueError("LAB archive evidence mismatch")
                        if self._pipeline == "AUTONOMOUS_V2":
                            receipt = conn.execute(
                                text("SELECT archive_digest FROM aqs_v33_rounds "
                                     "WHERE mission=:id AND round_no=:number"),
                                {"id": mission_id, "number": index + 1},
                            ).scalar_one_or_none()
                            if receipt != entry.digest:
                                raise ValueError("LAB archive differs from the round receipt")
                        archive = json.loads(entry.payload)
                        if (
                            archive["mission_id"] != mission_id
                            or archive["round_no"] != index + 1
                            or archive["scope"] != "LAB_OFFLINE"
                            or archive.get("worker_bound", False) is not bool(
                                row._mapping.get("worker_bound", 0)
                            )
                            or archive["terminal_status"] not in _TERMINAL
                            or (archive.get("pipeline") or "LAB_V1") != self._pipeline
                            or "task_id" not in archive
                            or archive["previous_archive_digest"]
                            != (result["archives"][-1]["digest"] if index else None)
                        ):
                            raise ValueError("LAB archive identity mismatch")
                        result["archives"].append({"digest": entry.digest, "archive": archive})
                    except (ValueError, KeyError, TypeError):
                        result.update(state="BLOCKED", reason="ARCHIVE_EVIDENCE_MISMATCH")
                        break
        if self._pipeline == "AUTONOMOUS_V2" and scope.search_enabled(spec.limits):
            try:
                _archive_usage(
                    result, row.busy or row.reason == "TICK_INTERRUPTED", scope.v2_call_gate
                )
            except (ValueError, KeyError, TypeError):
                result.update(state="BLOCKED", reason="ARCHIVE_EVIDENCE_MISMATCH", archives=[])
        result["round_refs"] = [a["digest"] for a in result["archives"]]
        result["evidence_index"] = result["round_refs"]
        if (
            row.ticks >= 8 * spec.limits.rounds
            and not self._archives_complete(result, spec.limits.rounds)
            and result["state"] not in ("BLOCKED", "PAUSED")
        ):
            result.update(state="BLOCKED", reason="MISSION_DISPATCH_LIMIT")
        return result

    def tick(self, mission_id: str) -> dict:
        return self._tick(mission_id, stock=False)

    def _tick(self, mission_id: str, *, stock: bool) -> dict:
        self._require(Action.ASSIGN_RESEARCH_TASK)
        spec, scope, row = self._load(mission_id)
        if scope.futures is not None:
            from poc.research.futures_mission import advance

            if stock:
                raise MissionServiceError("stock dispatch cannot own a futures mission")
            self._require(Action.VIEW_AUTHORIZED_PROGRESS)
            advance(self, spec, scope, row, single=True)
            return self.status(mission_id)
        with scope.journal.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            row = self._row(conn, mission_id)
            self._assert_dispatch_owner(row)
            if (
                not stock
                and inspect(conn).has_table("aqs_stock_runs")
                and conn.exec_driver_sql(
                    "SELECT 1 FROM aqs_stock_runs WHERE mission=?", (mission_id,)
                ).first()
            ):
                raise MissionServiceError("stock closure owns further dispatch")
            if row.paused or row.busy or row.reason:
                raise MissionServiceError("mission paused or interrupted")
            _ModeBoundControl(
                scope.control,
                row.mode_revision,
                worker_guard=self._worker_guard,
                mission_id=mission_id,
                expected_mode=spec.mode,
            ).assert_allowed(conn, row.fence)
            if (
                time() >= row.started + spec.limits.wall_seconds
                or row.ticks >= 8 * spec.limits.rounds
            ):
                raise MissionServiceError("mission dispatch limit exhausted")
            conn.execute(
                text(f"UPDATE {_TABLE} SET busy=1,ticks=ticks+1 WHERE mission=:id"),
                {"id": mission_id},
            )
        # A crash leaves busy=1; do not automatically replay a possibly consumed tick.
        try:
            self._runner(spec, scope, row).tick()
            with scope.journal.engine.begin() as conn:
                if self._worker_guard is not None:
                    conn.exec_driver_sql("BEGIN IMMEDIATE")
                    _ModeBoundControl(
                        scope.control,
                        row.mode_revision,
                        worker_guard=self._worker_guard,
                        mission_id=mission_id,
                        started=row.started,
                        expected_mode=spec.mode,
                        wall_seconds=spec.limits.wall_seconds,
                    ).assert_allowed(conn, row.fence)
                conn.execute(
                    text(f"UPDATE {_TABLE} SET busy=0 WHERE mission=:id"), {"id": mission_id}
                )
        except Exception:
            with scope.journal.engine.begin() as conn:
                conn.execute(
                    text(f"UPDATE {_TABLE} SET reason='TICK_INTERRUPTED',busy=0 WHERE mission=:id"),
                    {"id": mission_id},
                )
            raise
        return self.status(mission_id)

    def archive(self, mission_id: str) -> dict:
        self._require(Action.VIEW_AUTHORIZED_PROGRESS)
        return self._status(mission_id)

    @staticmethod
    def _archives_complete(result, rounds):
        archives = result["archives"]
        return len(archives) == rounds or bool(
            archives
            and (
                archives[0]["archive"]["task_id"] is None
                or archives[0]["archive"]["terminal_status"] == "CANCELLED"
            )
        )

    def run_stock(self, spec: MissionSpec) -> dict:
        """Complete the nonblind stock path using the registered LAB host only."""
        from poc.research.stock_closure import run_stock

        self._require(Action.CREATE_RESEARCH_PROJECT)
        self._require(Action.ASSIGN_RESEARCH_TASK)
        self._require(Action.VIEW_AUTHORIZED_PROGRESS)
        return run_stock(self, spec)

    def stock_report(self, mission_id: str) -> dict:
        """Verify the versioned projection against its authoritative stores."""
        from poc.research.stock_closure import stock_report

        self._require(Action.VIEW_AUTHORIZED_PROGRESS)
        return stock_report(self, mission_id)

    def futures_report(self, mission_id: str) -> dict:
        result = self.archive(mission_id)
        if result.get("market") != "FUTURES":
            raise MissionServiceError("expected a futures Mission")
        return result

    def run_futures(self, spec: MissionSpec) -> dict:
        """Run the bounded offline delivery route through the same Mission binding."""
        from poc.research.futures_mission import advance

        if spec.market != "FUTURES" or self._resolve(spec).futures is None:
            raise MissionServiceError("registered futures host required")
        self._require(Action.ASSIGN_RESEARCH_TASK)
        self._require(Action.VIEW_AUTHORIZED_PROGRESS)
        scope, row, _ = self._bind(spec)
        if not (row.paused or row.busy or row.reason):
            advance(self, spec, scope, row)
        return self.futures_report(spec.mission_id)

    def run(self, spec: MissionSpec) -> dict:
        if spec.market == "FUTURES":
            return self.run_futures(spec)
        if self._worker_guard is not None:
            raise MissionServiceError("worker requires one leased tick per wakeup")
        self.start(spec)
        for _ in range(8 * spec.limits.rounds):
            result = self.archive(spec.mission_id)
            if (
                result["state"] in ("BLOCKED", "PAUSED")
                or (
                    self._pipeline == "AUTONOMOUS_V2"
                    and result["state"] in ("COMPLETED", "FAILED", "STOPPED", "WAITING")
                )
                or self._archives_complete(result, spec.limits.rounds)
            ):
                return result
            self.tick(spec.mission_id)
        return self.archive(spec.mission_id)

    def _pause(self, mission_id, paused):
        self._require(Action.PAUSE_ABNORMAL_TASK if paused else Action.ASSIGN_RESEARCH_TASK)
        _, scope, _ = self._load(mission_id)
        with scope.journal.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            row = self._row(conn, mission_id)
            self._assert_dispatch_owner(row)
            if row.busy or row.reason:
                raise MissionServiceError("cannot change an active or interrupted tick")
            _ModeBoundControl(scope.control, row.mode_revision).assert_allowed(conn, row.fence)
            conn.execute(
                text(f"UPDATE {_TABLE} SET paused=:paused WHERE mission=:id"),
                {"id": mission_id, "paused": int(paused)},
            )
        return self.status(mission_id)

    def pause(self, mission_id):
        return self._pause(mission_id, True)

    def resume(self, mission_id):
        return self._pause(mission_id, False)

    def stop(self, mission_id):
        self._require(Action.EMERGENCY_STOP)
        # Emergency stop identifies a registered control domain by its durable mission
        # key, not by research configuration, calendar, fixture or archive integrity.
        domains = {}
        for scope in self._scopes:
            if scope.journal is None or scope.control is None:
                continue
            engine = scope.journal.engine
            if (
                engine is not scope.control.engine
                or engine.dialect.name != "sqlite"
                or not Path(engine.url.database or "").is_file()
            ):
                continue
            with engine.connect() as conn:
                if inspect(conn).has_table(_TABLE):
                    row = self._row(conn, mission_id)
                    if row is not None:
                        domains[engine] = (scope.control, row)
        if len(domains) != 1:
            raise MissionServiceError("unknown or ambiguous mission control domain")
        control, row = next(iter(domains.values()))
        SafetyControlApplication(control, self._authorizer).request_emergency_stop(
            self._credential, reason="LAB mission emergency stop"
        )
        # Do not call status: the stop has succeeded even if research metadata is unreadable.
        digest = (
            row.digest
            if isinstance(row.digest, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", row.digest)
            else None
        )
        return self._result(
            mission_id, digest, "BLOCKED", "INDEPENDENT_CONTROL_CHANGED", "MOCK", "SYNTHETIC"
        )

    def execute(self, action, *, spec=None, mission_id=None, dry_run=False, mock=False):
        if action == "plan" and dry_run and spec is not None:
            return self.plan(spec)
        if action in ("start", "run") and mock and spec is not None and not dry_run:
            return self.start(spec) if action == "start" else self.run(spec)
        if (
            action in ("status", "archive", "tick", "pause", "resume", "stop")
            and mission_id is not None
            and not dry_run
        ):
            return getattr(self, action)(mission_id)
        raise MissionServiceError("invalid mission operation")
