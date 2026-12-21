"""Start and drive one stock-selection round without a chat service."""

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from hashlib import sha256
from itertools import pairwise
from pathlib import Path
from time import time

from sqlalchemy import text
from sqlalchemy.engine import Connection

from poc.backtest.lab_stock_backtest import (
    ENGINE,
    EXECUTION_PROFILE,
    evaluate_backtest,
    validate_min_volume_lots,
)
from poc.backtest.lab_stock_evaluation import (
    build_fold_plan,
    freeze_evaluation_policy,
    verify_fold_plan,
)
from poc.backtest.synthetic_close_accounting import validate_sell_surcharge
from poc.data.research_windows import validate_research_windows
from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.memory.local_research_memory import LOCAL_CONFIDENCE
from poc.memory.synthetic_store import MemoryType, MemoryVisibility, SyntheticMemoryStore
from poc.model_gateway.lab_roles import (
    LabModelRequest,
    LabRoleGateway,
    LookbackMismatch,
    MockFixture,
)
from poc.model_gateway.offline import GatewayError
from poc.research.feedback_semantics import (
    bound_context,
    feedback_blocks_selection,
    legacy_codes,
    normalize_feedback,
)
from poc.research.hypothesis_claim import SIGNAL_BY_METHOD, claim_from_draft
from poc.research.lab_archive import summarize_attempts
from poc.research.lab_spec import FEATURE_SEMANTICS, LAB_SPEC
from poc.research.lab_stock_scan import scan_lab_stocks
from poc.research.lab_strategy import (
    STOCK_FEATURES,
    compile_strategy,
    encode,
    load_lab_strategy,
    read_strategy_input,
    strategy_compiler,
    target_units,
)
from poc.research.local_strategy_registry import LocalStrategyRegistry, register_strategy_version
from poc.research.research_identity import (
    IDENTITY_VERSION,
    experiment_key,
    hypothesis_key,
    legacy_research_identity,
    opportunity_key,
    strategy_digest,
)
from poc.research.synthetic_experiment_register import (
    AttemptOutcome,
    FrozenProtocol,
    OutcomeKind,
    StopReason,
    SyntheticExperimentRegister,
)
from poc.scheduler.agent_dispatcher import AgentDispatch, SyntheticAgentDispatcher
from poc.scheduler.agent_roster import AgentId, WorkType, route_task
from poc.scheduler.discussion import SyntheticDiscussion
from poc.scheduler.task_journal import Action, Command, SyntheticTaskJournal
from poc.scheduler.task_requests import (
    TaskExecutionResult,
    failure_result,
    load_task_request,
    record_task_result,
    save_task_request,
)
from poc.scheduler.task_state import Priority, TaskState, TransitionDenied
from poc.security.control import SafetyControl

_LAB_FEE_TICKS = 7
_LAB_CASH_TICKS = 10_000
_LAB_TRIALS = 1
VALUE_DIMENSIONS = ("novelty", "falsifiable", "coverage", "affordability")


def _child_id(parent: str, kind: str) -> str:
    return "lab-" + sha256(f"{kind}:{parent}".encode()).hexdigest()[:60]


@dataclass(frozen=True, slots=True)
class MissionState:
    status: str
    reason: str
    task_id: str | None


class LabMission:
    """A host supplies the authorized fixture scope; model output cannot change it."""

    def __init__(
        self,
        journal: SyntheticTaskJournal,
        control: SafetyControl,
        store: FrozenOHLCVStore,
        *,
        fence: int,
        mission_id: str,
        root: Path,
        symbols: tuple[str, ...],
        sessions: tuple[datetime, ...],
        as_of: datetime,
        mock: MockFixture,
        memory_database: Path | None = None,
        oos_sessions: tuple[datetime, ...] = (),
        second_sessions: tuple[datetime, ...] = (),
        second_oos_sessions: tuple[datetime, ...] = (),
        session_calendar: tuple[datetime, ...] | None = None,
        embargo_sessions: int = 0,
        backup_root: Path | None = None,
        blind_sessions: tuple[datetime, ...] = (),
        blind_manifest_digest: str | None = None,
        value_weights: tuple[int, ...] | None = None,
        min_volume_lots: int = 1,
        sell_surcharge_ticks: int = 0,
        evaluation_config: Path | None = None,
        _parent: "LabMission | None" = None,
    ) -> None:
        if journal.engine is not control.engine or journal.engine.dialect.name != "sqlite":
            raise ValueError("LAB mission requires a shared SQLite engine")
        if not isinstance(mission_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", mission_id):
            raise ValueError("invalid mission identifier")
        if not callable(mock):
            raise TypeError("LAB mission requires an explicit mock")
        if not isinstance(as_of, datetime) or as_of.utcoffset() is None:
            raise ValueError("timezone-aware cutoff required")
        self._journal, self._control, self._store = journal, control, store
        self._fence, self._mission = fence, mission_id
        self._parent = _parent
        self._round = 2 if _parent else 1
        self._id = f"r2:{mission_id}" if _parent else mission_id
        self._root, self._symbols, self._sessions, self._as_of = root, symbols, sessions, as_of
        self._memory = memory_database
        self._gateway = LabRoleGateway(control, fence=fence, mission_id=mission_id, mock=mock)
        scope = [
            str(root.resolve()),
            symbols,
            [s.astimezone(UTC).isoformat() for s in sessions],
            as_of.astimezone(UTC).isoformat(),
            str(store.path.resolve()),
            str(memory_database.resolve()) if memory_database else None,
            fence,
        ]
        self._value_weights = value_weights
        if value_weights is not None:
            if (
                type(value_weights) is not tuple
                or len(value_weights) != len(VALUE_DIMENSIONS)
                or any(type(w) is not int or not 0 <= w <= 100 for w in value_weights)
                or not any(value_weights)
            ):
                raise ValueError("LAB requires four integer value weights in 0–100, not all zero")
            scope.append(["VALUE_V2", value_weights])
        validate_min_volume_lots(min_volume_lots)
        self._min_volume_lots = min_volume_lots
        if min_volume_lots > 1:
            scope.append(["MIN_EXECUTION_VOLUME_LOTS", min_volume_lots])
        validate_sell_surcharge(sell_surcharge_ticks)
        self._sell_surcharge_ticks = sell_surcharge_ticks
        if sell_surcharge_ticks:
            scope.append(["SELL_SURCHARGE_TICKS_PER_UNIT", sell_surcharge_ticks])
        self._backup_root = backup_root
        if backup_root is not None:
            scope.append(["BACKUP", str(backup_root.absolute())])
        self._evaluation_policy = None
        window_limit = 3
        if evaluation_config is not None:
            if (
                session_calendar is None
                or not 8 <= len(sessions) <= 24
                or not 6 <= len(oos_sessions) <= 24
            ):
                raise ValueError(
                    "stock evaluation needs declared calendar, 8–24 train and 6–24 OOS sessions"
                )
            self._evaluation_policy = freeze_evaluation_policy(evaluation_config)
            scope.append(self._evaluation_policy)
            window_limit = 24
        database = journal.engine.url.database
        if oos_sessions:
            if (
                not 3 <= len(oos_sessions) <= window_limit
                or any(
                    not isinstance(day, datetime) or day.utcoffset() is None for day in oos_sessions
                )
                or any(a >= b for a, b in pairwise(oos_sessions))
                or not as_of < oos_sessions[0] <= oos_sessions[-1] <= datetime.now(UTC)
            ):
                raise ValueError(
                    "LAB requires three historical OOS sessions strictly after selection"
                )
            if not database or not Path(database).is_file() or Path(database).samefile(store.path):
                raise ValueError("LAB requires separate provisioned journal and OHLCV files")
            scope.append([day.astimezone(UTC).isoformat() for day in oos_sessions])
        self._split = None
        if session_calendar is not None:
            validate_research_windows(
                session_calendar, sessions, oos_sessions, label_horizon=1, embargo=embargo_sessions
            )
            if self._evaluation_policy is not None:
                positions = {day: i for i, day in enumerate(session_calendar)}
                if any(
                    positions[b] != positions[a] + 1
                    for window in (sessions, oos_sessions)
                    for a, b in pairwise(window)
                ):
                    raise ValueError(
                        "stock evaluation requires complete contiguous session windows"
                    )
            self._split = {
                "calendar_digest": sha256(
                    encode([day.astimezone(UTC).isoformat() for day in session_calendar])
                ).hexdigest(),
                "label_horizon": 1,
                "embargo_sessions": embargo_sessions,
            }
            scope.append(self._split)
        elif embargo_sessions != 0:
            raise ValueError("embargo requires a host session calendar")
        if blind_sessions or blind_manifest_digest is not None:
            if (
                not blind_sessions
                or session_calendar is None
                or self._split is None
                or not isinstance(blind_manifest_digest, str)
                or not re.fullmatch(r"[0-9a-f]{64}", blind_manifest_digest)
            ):
                raise ValueError("blind window requires a host calendar and manifest digest")
            validate_research_windows(
                session_calendar,
                oos_sessions,
                blind_sessions,
                label_horizon=1,
                embargo=embargo_sessions,
            )
            self._split["blind"] = {
                "manifest_digest": blind_manifest_digest,
                "window_digest": sha256(
                    encode([day.astimezone(UTC).isoformat() for day in blind_sessions])
                ).hexdigest(),
                "status": "NOT_RUN",
            }
        self._second = None
        if second_sessions or second_oos_sessions:
            if (
                _parent
                or not oos_sessions
                or not 3 <= len(second_sessions) <= window_limit
                or not 3 <= len(second_oos_sessions) <= window_limit
                or any(day.utcoffset() is None for day in second_sessions)
                or any(a >= b for a, b in pairwise(second_sessions))
                or not oos_sessions[-1] < second_sessions[0]
            ):
                raise ValueError("second round needs new training and OOS strictly after first OOS")
            if session_calendar is not None:
                validate_research_windows(
                    session_calendar,
                    oos_sessions,
                    second_sessions,
                    label_horizon=1,
                    embargo=embargo_sessions,
                )
            if self._evaluation_policy is not None and any(
                not build_fold_plan(n_train=len(window), policy=self._evaluation_policy)[
                    "fold_count"
                ]
                for window in (sessions, second_sessions)
            ):
                raise ValueError("enhanced dual-round Mission requires at least one fold per round")
            self._second = LabMission(
                journal,
                control,
                store,
                fence=fence,
                mission_id=mission_id,
                root=root,
                symbols=symbols,
                sessions=second_sessions,
                as_of=second_sessions[-1],
                mock=mock,
                memory_database=memory_database,
                oos_sessions=second_oos_sessions,
                session_calendar=session_calendar,
                embargo_sessions=embargo_sessions,
                backup_root=backup_root,
                blind_sessions=blind_sessions,
                blind_manifest_digest=blind_manifest_digest,
                value_weights=value_weights,
                min_volume_lots=min_volume_lots,
                sell_surcharge_ticks=sell_surcharge_ticks,
                evaluation_config=evaluation_config,
                _parent=self,
            )
            scope.append(self._second._scope)
        self._scope = sha256(encode(scope)).hexdigest()
        self._oos = oos_sessions
        self._database = database

    @contextmanager
    def _authority(self) -> Iterator[Connection]:
        with self._journal.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            self._control.assert_allowed(conn, self._fence)
            yield conn

    def _state(self, conn: Connection) -> MissionState:
        row = conn.execute(
            text("""
            SELECT scope, status, reason, task_id FROM aqs_lab_selection WHERE mission = :id
        """),
            {"id": self._id},
        ).one_or_none()
        if row is None or row.scope != self._scope:
            raise ValueError("mission not started or scope changed")
        return MissionState(row.status, row.reason, row.task_id)

    def _round_status(self) -> MissionState:
        with self._journal.engine.connect() as conn:
            return self._state(conn)

    def status(self) -> MissionState:
        with self._journal.engine.connect() as conn:
            first = self._state(conn)
            if (
                self._second
                and conn.execute(
                    text("SELECT 1 FROM aqs_lab_selection WHERE mission=:id"),
                    {"id": self._second._id},
                ).scalar()
            ):
                return self._second._state(conn)
            return first

    def legacy_selection_identity(self) -> dict:
        """View an old selection without changing its original fingerprint or archive."""
        with self._journal.engine.connect() as conn:
            self._state(conn)
            row = conn.execute(
                text("SELECT fingerprint, evidence FROM aqs_lab_selection WHERE mission=:id"),
                {"id": self._id},
            ).one()
        if row.fingerprint is None:
            raise ValueError("not a legacy selection")
        return legacy_research_identity(
            {**json.loads(row.evidence), "fingerprint": row.fingerprint}
        )

    def start(self) -> MissionState:
        with self._authority() as conn:
            conn.execute(
                text("""
                CREATE TABLE IF NOT EXISTS aqs_lab_selection (
                  mission TEXT PRIMARY KEY, scope TEXT NOT NULL, status TEXT NOT NULL,
                  reason TEXT NOT NULL, task_id TEXT, fingerprint TEXT UNIQUE, evidence TEXT
                )
            """)
            )
            conn.execute(
                text("""
                INSERT INTO aqs_lab_selection(mission, scope, status, reason)
                VALUES (:id, :scope, 'READY', '') ON CONFLICT(mission) DO NOTHING
            """),
                {"id": self._id, "scope": self._scope},
            )
            return self._state(conn)

    def tick(self) -> MissionState:
        if self._oos:
            status = self._round_status().status
            if status in ("QUEUED", "DRAFTED", "FROZEN", "STRATEGY_READY"):
                return self._advance_research()
            if status in ("BACKTESTED", "FAILED", "NO_OP", "CANCELLED"):
                terminal = self._archive_terminal()
                if self._second and terminal.task_id is not None and status != "CANCELLED":
                    with self._journal.engine.connect() as conn:
                        already_archived = conn.execute(
                            text("SELECT 1 FROM aqs_lab_archives WHERE mission=:id"),
                            {"id": self._second._id},
                        ).scalar()
                    if already_archived:
                        self._second.archive()
                        return self._second._round_status()
                    self._feedback()
                    self._second.start()
                    return self._second.tick()
                return terminal
        with self._authority() as conn:
            state = self._state(conn)
            if state.status != "READY":
                return state
            conn.execute(
                text("UPDATE aqs_lab_selection SET status='SELECTING' WHERE mission=:id"),
                {"id": self._id},
            )
        # ponytail: interrupted SELECTING is not auto-replayed; R3 owns crash recovery.
        feedback = self._parent._feedback() if self._parent else None
        if feedback is not None and feedback_blocks_selection(feedback["failure_semantics"]):
            return self._finish("NO_OP", "FEEDBACK_POLICY_BLOCKED", {"feedback": feedback})
        scan = scan_lab_stocks(
            self._root,
            self._symbols,
            sessions=self._sessions,
            as_of=self._as_of,
            store=self._store,
            backup_root=self._backup_root,
            top_k=16 if self._value_weights is not None else 3,
            max_sessions=24 if self._evaluation_policy is not None else 3,
        )
        evaluation_sessions = len(self._sessions) + len(self._oos)
        if self._evaluation_policy is not None:
            evaluation_sessions += 3 * len(self._sessions) + 66
        max_fee_ticks = (
            evaluation_sessions * _LAB_TRIALS * (_LAB_FEE_TICKS + self._sell_surcharge_ticks)
        )
        evidence = {"excluded": scan.excluded}
        if feedback is not None:
            evidence["feedback"] = feedback
        if not scan.candidates:
            return self._finish("NO_OP", "NO_CANDIDATES", evidence)
        if max_fee_ticks >= _LAB_CASH_TICKS:
            return self._finish("NO_OP", "FIXTURE_COST_LIMIT", evidence)
        eligible = scan.candidates
        prior_by_ref = {}
        if self._value_weights is not None:
            scores = []
            for item in eligible:
                prior = self._prior_experiments(item.symbol)
                prior_by_ref[item.opportunity_id] = prior
                closes = {
                    self._store.get(ref, decision_time=self._as_of).bar.close
                    for ref in item.snapshot_refs
                }
                values = (
                    Fraction(not prior),
                    Fraction(len(closes) > 1),
                    Fraction(item.quality["score"]) / 100,
                    Fraction(_LAB_CASH_TICKS - max_fee_ticks, _LAB_CASH_TICKS),
                )
                score = sum(w * v for w, v in zip(self._value_weights, values, strict=True))
                scores.append((score, item, values, prior))
            # Stable ties retain the scan's movement and symbol order.
            scores.sort(key=lambda row: row[0], reverse=True)
            eligible = tuple(row[1] for row in scores[:3])
            evidence["candidate_ranking"] = {
                "policy": "LAB_VALUE_V2_PROVISIONAL",
                "weights": dict(zip(VALUE_DIMENSIONS, self._value_weights, strict=True)),
                "ranked": [
                    [
                        item.opportunity_id,
                        str(score),
                        dict(zip(VALUE_DIMENSIONS, map(str, values), strict=True)),
                        [entry[0] for entry in prior],
                    ]
                    for score, item, values, prior in scores
                ],
            }
        candidates = {item.opportunity_id: item for item in eligible}
        features = {
            ref: [
                item.symbol,
                str(item.close_change),
                str(item.volume_change),
                str(item.absolute_return_change),
                item.breakout,
                item.reason,
            ]
            for ref, item in candidates.items()
        }
        evidence["candidates"] = features
        prefix = f"r{self._round}"
        try:
            scout = self._gateway.invoke(
                LabModelRequest(
                    f"{prefix}-scout",
                    self._mission,
                    self._round,
                    "selection",
                    AgentId.A01,
                    tuple(candidates),
                ),
                features=json.dumps(features, separators=(",", ":")),
            )
            nominated = str(scout.decision["ref"])
            evidence["scout"] = [scout.request.call_id, scout.response_digest]
            context = {
                "opportunities": features,
                "nominated": nominated,
                "feedback": feedback,
                "rounds_left": 1,
                "resource_limit": {
                    "provider_cost_cents": 0,
                    "max_trials": _LAB_TRIALS,
                    "max_fixture_fee_ticks": max_fee_ticks,
                },
                "new_data": {ref: item.data_digest for ref, item in candidates.items()},
            }
            model_context = bound_context(context) if feedback is not None else features[nominated]
            selection = self._gateway.invoke(
                LabModelRequest(
                    f"{prefix}-select",
                    self._mission,
                    self._round,
                    "selection",
                    AgentId.A00,
                    tuple(candidates) if feedback is not None else (nominated,),
                ),
                features=encode(model_context).decode(),
            )
            evidence["selection"] = [
                selection.request.call_id,
                selection.response_digest,
                selection.prompt_digest,
            ]
        except GatewayError:
            return self._finish("FAILED", "MODEL_REJECTED", evidence)
        if selection.decision["decision"] == "NO_OP":
            return self._finish("NO_OP", "MODEL_DECLINED", evidence)
        if (
            feedback is not None
            and feedback["fixture_mode"] == "V33_ENHANCED"
            and ("SELECT_NEW_OPPORTUNITY" not in feedback["failure_semantics"]["allowed_actions"])
        ):
            return self._finish("NO_OP", "FEEDBACK_POLICY_BLOCKED", evidence)
        chosen = str(selection.decision["ref"])
        item = candidates[chosen]
        prior = (
            prior_by_ref[chosen]
            if self._value_weights is not None
            else self._prior_experiments(item.symbol)
        )
        # Bind the actual bars rather than the scan cutoff or the display label.
        bars = tuple(self._store.get(ref, decision_time=self._as_of) for ref in item.snapshot_refs)
        bar_refs = [replace(frozen, as_of=frozen.ingested_at).snapshot_id for frozen in bars]
        # The scan-slot claim is occupied before any method is chosen; the method belongs to A02.
        opportunity = opportunity_key(
            {
                "schema": IDENTITY_VERSION,
                "market": "STOCK",
                "pool_ref": sha256(
                    encode([item.symbol, "1d", [bar.bar.event_time.isoformat() for bar in bars]])
                ).hexdigest(),
                "candidates": [item.symbol],
                "as_of": self._sessions[-1].astimezone(UTC).isoformat(),
                "period": "1d",
                "feature_refs": list(LAB_SPEC["features"]),
                "regime": item.reason,
                "quality_flags": sorted(
                    flag
                    for flag, on in (
                        ("MIN_VOLUME_LOTS", self._min_volume_lots > 1),
                        ("SELL_SURCHARGE", bool(self._sell_surcharge_ticks)),
                    )
                    if on
                ),
            }
        )
        claim = {
            "opportunity": opportunity,
            "direction": "LONG",
            "logic": "method chosen by A02: trend continuation or mean reversion",
            "holding": (
                self._evaluation_policy["rolling_training"]["max_holding_sessions"]
                if self._evaluation_policy is not None
                else 1
            ),
            "baseline": "FLAT_CASH",
            "falsifier": "net OOS return <= 0",
        }
        evidence["research_value"] = {
            "policy": "LAB_VALUE_V1_PROVISIONAL",
            "falsification": "NET_RETURN_MUST_EXCEED_FLAT_CASH",
            "training_sessions": len(bar_refs),
            "training_close_levels": len({frozen.bar.close for frozen in bars}),
            "planned_oos_sessions": len(self._oos),
            "quality_score": item.quality["score"],
            "max_trials": _LAB_TRIALS,
            "max_fixture_fee_ticks": max_fee_ticks,
            "fixture_cash_ticks": _LAB_CASH_TICKS,
            "provider_cost_cents": 0,
        }
        payload = dict(
            evidence,
            mission_id=self._mission,
            round_no=self._round,
            symbol=item.symbol,
            period="1d",
            reason=item.reason,
            opportunity_id=chosen,
            as_of=item.as_of.isoformat(),
            data_digest=item.data_digest,
            evidence_digest=sha256(encode(bar_refs)).hexdigest(),
            snapshot_refs=item.snapshot_refs,
            training_quality=item.quality,
            prior_memory_ids=[record[0] for record in prior],
            prior_experiments=prior,
            claim=claim,
            keys={
                "opportunity": opportunity,
                "hypothesis_key": None,
                "strategy_digest": None,
                "experiment_key": None,
            },
        )
        return self._finish("QUEUED", "SELECTED", payload, opportunity=opportunity)

    def _prior_experiments(self, symbol: str) -> list[list[str]]:
        if self._memory is None:
            return []
        records = SyntheticMemoryStore(self._memory).search_visible(
            actor=AgentId.A00.value,
            as_of=self._as_of,
            query=symbol,
            memory_type=MemoryType.EXPERIMENT,
            visibility=MemoryVisibility.SHARED,
            limit=3,
        )
        return [[row.memory_id, row.source_digest, row.experiment_digest] for row in records]

    def _advance_research(self) -> MissionState:
        with self._authority() as conn:
            state = self._state(conn)
            stages = {
                "QUEUED": (WorkType.HYPOTHESIS, "lab_hypothesis", "HYPOTHESIS_REJECTED"),
                "DRAFTED": (WorkType.DATA_RESEARCH, "lab_freeze", "DATA_OR_PROTOCOL_REJECTED"),
                "FROZEN": (WorkType.STRATEGY_IMPLEMENTATION, "lab_strategy", "STRATEGY_REJECTED"),
                "STRATEGY_READY": (WorkType.BACKTEST, "lab_backtest", "BACKTEST_REJECTED"),
            }
            if state.task_id is None or state.status not in stages:
                return state
            task = self._journal.load(state.task_id, connection=conn)
            now = int(time())
            if (
                task.state is TaskState.RUNNING
                and task.expires_at is not None
                and now >= task.expires_at
            ):
                task = self._journal.transition(
                    task.task_id, Command(Action.EXPIRE, task.revision, now), connection=conn
                )
            if task.state in (TaskState.FAILED, TaskState.CANCELLED):
                return self._move(conn, task.state.name, task.state.name, task.task_id)
            if task.state not in (TaskState.READY, TaskState.RETRY_WAIT) or now < task.ready_at:
                return state
            work, expected_kind, failure = stages[state.status]
            dispatch = SyntheticAgentDispatcher(self._journal).claim(
                task.task_id, work, revision=task.revision, now=now, connection=conn
            )
        if work is WorkType.BACKTEST:
            return self._backtest(dispatch)
        frozen = None
        strategy = None
        downstream = None
        drafted_keys = None
        try:
            request = load_task_request(self._journal, task.task_id)
            if request is None or request.kind != expected_kind:
                raise ValueError("unexpected LAB stage request")
            if work is WorkType.HYPOTHESIS:
                payload = self._draft(request.payload, task.task_id, dispatch.task.attempts)
                digest = sha256(encode(payload)).hexdigest()
                downstream = ("lab_freeze", {"draft": payload, "parent": task.task_id}, "DRAFTED")
                drafted_keys = payload["keys"]
            elif work is WorkType.DATA_RESEARCH:
                draft = request.payload["draft"]
                if (
                    self._parent_result(
                        task.task_id, expected_kind, request.payload["parent"], WorkType.HYPOTHESIS
                    )
                    != sha256(encode(draft)).hexdigest()
                ):
                    raise ValueError("LAB draft evidence mismatch")
                frozen, parameters = self._protocol(draft)
                digest = frozen.parameters_ref
                downstream = (
                    "lab_strategy",
                    {
                        "protocol_id": frozen.protocol_id,
                        "parameters_ref": digest,
                        "hypothesis_ref": frozen.hypothesis_ref,
                        "method": draft["method"],
                        "train": draft["train"],
                        "keys": draft["keys"],
                        "training_cutoff": self._as_of.isoformat(),
                        "parent": task.task_id,
                    },
                    "FROZEN",
                )
            else:
                strategy, evidence = self._strategy(request.payload, dispatch)
                digest = sha256(encode(evidence)).hexdigest()
                downstream = (
                    "lab_backtest",
                    {"strategy": evidence, "parent": task.task_id},
                    "STRATEGY_READY",
                )
            result = TaskExecutionResult(True, digest, downstream[2], evidence_digest=digest)
        except (GatewayError, KeyError, TypeError, ValueError):
            result = failure_result(failure)
            downstream = None
        register = (
            SyntheticExperimentRegister(Path(self._database)) if downstream and frozen else None
        )
        strategy_registry = (
            LocalStrategyRegistry(Path(self._database)) if downstream and strategy else None
        )
        with self._authority() as conn:
            now = int(time())
            changed = self._journal.transition(
                task.task_id,
                Command(
                    Action.SUCCEED if result.ok else Action.FAIL,
                    dispatch.task.revision,
                    now,
                    lease=dispatch.lease,
                    digest=result.digest,
                ),
                connection=conn,
            )
            record_task_result(self._journal, task.task_id, result, now=now, connection=conn)
            if result.ok and work is WorkType.HYPOTHESIS:
                actual_key = drafted_keys["hypothesis_key"]
                occupied = conn.execute(
                    text("""SELECT task_id FROM aqs_research_index
                            WHERE hypothesis_key=:key AND evidence_digest=(
                                SELECT evidence_digest FROM aqs_research_index WHERE task_id=:task
                            )"""),
                    {"key": actual_key, "task": task.task_id},
                ).scalar_one_or_none()
                if occupied is not None:
                    conn.execute(
                        text(
                            "DELETE FROM aqs_research_index WHERE task_id=:task AND hypothesis_key IS NULL"
                        ),
                        {"task": task.task_id},
                    )
                else:
                    registered = conn.execute(
                        text("""UPDATE aqs_research_index SET hypothesis_key=:key, method=:method
                                WHERE task_id=:task AND hypothesis_key IS NULL"""),
                        {"key": actual_key, "method": payload["method"], "task": task.task_id},
                    )
                    if registered.rowcount != 1:
                        raise ValueError("LAB opportunity reservation missing")
                stored = conn.execute(
                    text("SELECT evidence FROM aqs_lab_selection WHERE mission=:id"),
                    {"id": self._id},
                ).scalar_one()
                evidence_now = json.loads(stored)
                evidence_now["keys"] = drafted_keys
                if occupied is not None:
                    evidence_now["duplicate_task_id"] = occupied
                conn.execute(
                    text("UPDATE aqs_lab_selection SET evidence=:evidence WHERE mission=:id"),
                    {
                        "evidence": json.dumps(evidence_now, sort_keys=True, separators=(",", ":")),
                        "id": self._id,
                    },
                )
                if occupied is not None:
                    return self._move(conn, "NO_OP", "DUPLICATE_RESEARCH", task.task_id)
            if downstream is None:
                return (
                    self._move(conn, "FAILED", result.summary, task.task_id)
                    if changed.state is TaskState.FAILED
                    else state
                )
            if register is not None:
                register.freeze_ohlcv(
                    frozen,
                    parameters=parameters,
                    store=self._store,
                    connection=conn.connection.driver_connection,
                )
            if strategy_registry is not None:
                version, created = register_strategy_version(
                    strategy_registry,
                    evidence["strategy_id"],
                    strategy.code,
                    message=digest,
                    connection=conn.connection.driver_connection,
                )
                if not created or version.version != evidence["version"]:
                    raise ValueError("unexpected existing LAB strategy version")
            kind, payload, status = downstream
            child = _child_id(task.task_id, kind)
            self._journal.create(
                child,
                max_attempts=1,
                lease_duration=60,
                retry_delay=1,
                now=now,
                depends_on=(task.task_id,),
                connection=conn,
            )
            save_task_request(
                self._journal, child, kind=kind, payload=payload, now=now, connection=conn
            )
            return self._move(conn, status, status, child)

    def _draft(self, selection: dict, task_id: str, attempt: int) -> dict:
        ref, symbol = selection["opportunity_id"], selection["symbol"]
        with self._journal.engine.connect() as conn:
            evidence = conn.execute(
                text("SELECT evidence FROM aqs_lab_selection WHERE mission=:id"), {"id": self._id}
            ).scalar_one()
        if (
            json.loads(evidence) != selection
            or symbol not in self._symbols
            or (self._parent is not None and selection.get("feedback") != self._parent._feedback())
        ):
            raise ValueError("LAB selection evidence mismatch")
        features = selection["candidates"][ref]
        prior = selection.get("prior_experiments", [])
        if prior:
            if self._memory is None:
                raise ValueError("LAB prior memory source missing")
            memories = SyntheticMemoryStore(self._memory)
            for memory_id, source, experiment in prior:
                record = memories.get(memory_id, actor="A00", as_of=datetime.now(UTC))
                if (
                    record.memory_type,
                    record.visibility,
                    record.source_digest,
                    record.experiment_digest,
                ) != (MemoryType.EXPERIMENT, MemoryVisibility.SHARED, source, experiment):
                    raise ValueError("LAB prior memory evidence changed")
        reply = self._gateway.invoke(
            LabModelRequest(
                f"r{self._round}-hypothesis-{attempt}",
                self._mission,
                self._round,
                task_id,
                AgentId.A02,
                (ref,),
            ),
            features=encode(
                {"opportunity": features, "prior_experiments": prior} if prior else features
            ).decode(),
        )
        method = reply.decision["method"]
        stored = selection.get("claim")
        if not isinstance(stored, dict):
            raise TypeError("LAB selection carries no frozen claim")
        claim = {
            **stored,
            "direction": "LONG" if method == "MOMENTUM" else "LONG_OR_FLAT",
            "logic": "trend continuation: close change versus prior reference persists"
            if method == "MOMENTUM"
            else "mean reversion: close change versus prior reference reverts",
            "holding": (
                self._evaluation_policy["rolling_training"]["max_holding_sessions"]
                if self._evaluation_policy is not None
                else 1
            ),
            "method": method,
        }
        keys = dict(selection["keys"])
        keys["hypothesis_key"] = hypothesis_key(claim)
        return {
            "symbol": symbol,
            "opportunity": ref,
            "selection_calls": {key: selection[key] for key in ("scout", "selection")},
            "method": method,
            "call": [
                reply.request.call_id,
                reply.model_id,
                reply.prompt_digest,
                reply.response_digest,
            ],
            "keys": keys,
            "claim": claim,
            "train": selection["snapshot_refs"],
            "evidence_digest": selection["evidence_digest"],
            **({"prior_experiments": prior} if prior else {}),
            **{
                key: selection[key]
                for key in ("research_value", "parent_research", "viability_review")
                if key in selection
            },
            **(
                {"training_quality": selection["training_quality"]}
                if "training_quality" in selection
                else {}
            ),
            "lookback": list(LAB_SPEC["windows"]),
            "allowed_features": list(STOCK_FEATURES),
            "max_trials": _LAB_TRIALS,
            **(
                {
                    "evaluation_policy": self._evaluation_policy,
                    "max_holding_sessions": claim["holding"],
                }
                if self._evaluation_policy is not None
                else {}
            ),
            "horizon": 1,  # label horizon, separate from observed holding intervals
            "direction": claim["direction"],
            "max_position_units": 1,
            "signal": SIGNAL_BY_METHOD[method],
            "test": "net OOS return > flat cash return",
            "falsified_if": "net OOS return <= 0",
            "baseline": "FLAT_CASH",
            "cost": {
                "fee_ticks_per_unit_change": _LAB_FEE_TICKS,
                **(
                    {"sell_surcharge_ticks_per_unit": self._sell_surcharge_ticks}
                    if self._sell_surcharge_ticks
                    else {}
                ),
            },
            **({"min_volume_lots": self._min_volume_lots} if self._min_volume_lots > 1 else {}),
            "strategy_config": {
                "threshold_ticks": 1,
                "initial_cash": _LAB_CASH_TICKS,
                "max_drawdown_pct": 20,
            },
        }

    def _protocol(self, draft: dict) -> tuple[FrozenProtocol, bytes]:
        symbol = draft["symbol"]
        if symbol not in self._symbols:
            raise ValueError("LAB data outside authorized scope")
        train = tuple(draft["train"])
        bars = [self._store.get(ref, decision_time=self._as_of).bar for ref in train]
        if tuple(bar.event_time for bar in bars) != self._sessions or any(
            bar.instrument != f"SYN_{symbol}" for bar in bars
        ):
            raise ValueError("LAB training window mismatch")
        oos = scan_lab_stocks(
            self._root,
            (symbol,),
            sessions=self._oos,
            as_of=self._oos[-1],
            store=self._store,
            backup_root=self._backup_root,
            max_sessions=24 if self._evaluation_policy is not None else 3,
        )
        if not oos.candidates:
            raise ValueError("LAB OOS window unavailable")
        refs = oos.candidates[0].snapshot_refs
        params = encode(
            {
                "format": "LAB_PROTOCOL_V1",
                "draft": draft,
                "oos": refs,
                "oos_quality": oos.candidates[0].quality,
                "oos_cutoff": self._oos[-1].isoformat(),
                "train_cutoff": self._as_of.isoformat(),
                "engine": ENGINE,
                "execution_profile": EXECUTION_PROFILE,
                "g6": "NOT_RUN",
                "admission": "INELIGIBLE",
                "max_oos_evaluations": 1,
                **({"split_policy": self._split} if self._split is not None else {}),
            }
        )
        digest = sha256(params).hexdigest()
        return FrozenProtocol(
            "SYNTH-LAB-" + digest[:40].upper(),
            self._oos[-1],
            sha256(encode(draft)).hexdigest(),
            sha256(b"lab-nonblind-oos-v1").hexdigest(),
            sha256(b"lab-strategy-pending-v1").hexdigest(),
            digest,
            train + refs,
        ), params

    def _parent_result(self, child: str, kind: str, parent_id: str, work: WorkType) -> str:
        if _child_id(parent_id, kind) != child:
            raise ValueError("LAB task does not belong to the supplied parent")
        parent = self._journal.load(parent_id)
        binding = self._journal.assignment(parent_id)
        if (
            parent.state is not TaskState.SUCCEEDED
            or not parent.result
            or binding is None
            or binding["work_type"] != work.value
            or binding["agent_id"] != route_task(parent_id, work).agent_id.value
        ):
            raise ValueError(
                "LAB task requires a successful result from its assigned upstream role"
            )
        return parent.result

    def _record_strategy_attempt(self, dispatch: AgentDispatch, attempt: dict) -> None:
        with self._authority() as conn:
            task = self._journal.load(dispatch.task.task_id, connection=conn)
            if (
                task.state is not TaskState.RUNNING
                or task.revision != dispatch.task.revision
                or task.lease != dispatch.lease
                or task.expires_at is None
                or int(time()) >= task.expires_at
            ):
                raise ValueError("stale LAB strategy lease")
            conn.exec_driver_sql("""
                CREATE TABLE IF NOT EXISTS aqs_lab_strategy_attempts (
                    task TEXT NOT NULL, ordinal INTEGER NOT NULL CHECK (ordinal IN (1, 2)),
                    payload BLOB NOT NULL, PRIMARY KEY(task, ordinal)
                )
            """)
            conn.exec_driver_sql(
                "INSERT INTO aqs_lab_strategy_attempts VALUES (?, ?, ?)",
                (task.task_id, attempt["ordinal"], encode(attempt)),
            )

    def _strategy(self, payload: dict, dispatch: AgentDispatch):
        task_id = dispatch.task.task_id
        digest = self._parent_result(
            task_id, "lab_strategy", payload["parent"], WorkType.DATA_RESEARCH
        )
        if (
            digest != payload["parameters_ref"]
            or datetime.fromisoformat(payload["training_cutoff"]) != self._as_of
        ):
            raise ValueError("LAB strategy requires its own successful freeze task")
        register = SyntheticExperimentRegister(Path(self._database))
        source = read_strategy_input(register, payload["protocol_id"], digest)
        draft = source.draft
        if (
            payload["hypothesis_ref"] != source.hypothesis_ref
            or payload["train"] != draft["train"]
            or payload["method"] != draft["method"]
            or draft["symbol"] not in self._symbols
            or hypothesis_key(claim_from_draft(draft)) != payload["keys"]["hypothesis_key"]
            or hypothesis_key(draft.get("claim", {})) != payload["keys"]["hypothesis_key"]
        ):
            raise ValueError("LAB strategy input differs from frozen hypothesis")
        bars = tuple(self._store.get(ref, decision_time=self._as_of).bar for ref in draft["train"])
        if tuple(bar.event_time for bar in bars) != self._sessions or any(
            bar.instrument != f"SYN_{draft['symbol']}" for bar in bars
        ):
            raise ValueError("LAB strategy training window mismatch")
        features = {
            "operator": draft["method"],
            "window": draft["lookback"][0],
            "training_closes": [str(bar.close) for bar in bars],
            **(
                {
                    "allowed_features": draft["allowed_features"],
                    "training_opens": [str(bar.open) for bar in bars],
                }
                if "allowed_features" in draft
                else {}
            ),
        }
        attempts = []
        for ordinal in (1, 2):
            call_id = f"r{self._round}-strategy" + ("-repair" if ordinal == 2 else "")
            attempt = {"ordinal": ordinal, "call_id": call_id}
            try:
                reply = self._gateway.invoke(
                    LabModelRequest(
                        call_id,
                        self._mission,
                        self._round,
                        task_id,
                        AgentId.A04,
                        (source.parameters_ref,),
                    ),
                    features=encode(features).decode(),
                )
            except LookbackMismatch as exc:
                if exc.operator != draft["method"] or exc.feature not in draft.get(
                    "allowed_features", ["CLOSE_DELTA"]
                ):
                    self._record_strategy_attempt(
                        dispatch, {**attempt, "status": "GATEWAY_REJECTED"}
                    )
                    raise
                attempt["response_digest"] = exc.response_digest
                status = "LOOKBACK_MISMATCH" if ordinal == 1 else "REPAIR_EXHAUSTED"
                self._record_strategy_attempt(dispatch, {**attempt, "status": status})
                if ordinal == 2:
                    raise ValueError("LAB strategy repair exhausted") from exc
                attempts.append({**attempt, "status": status})
                features["repair_reason"] = status
                continue
            except GatewayError:
                self._record_strategy_attempt(dispatch, {**attempt, "status": "GATEWAY_REJECTED"})
                raise
            spec = reply.decision
            attempt["response_digest"] = reply.response_digest
            try:
                forged = compile_strategy(source, spec)
            except (KeyError, TypeError, ValueError):
                self._record_strategy_attempt(dispatch, {**attempt, "status": "SPEC_REJECTED"})
                raise
            attempts.append({**attempt, "status": "SELF_TEST_PASSED"})
            self._record_strategy_attempt(dispatch, attempts[-1])
            break
        units = 0
        targets = []
        feature = spec.get("feature", "CLOSE_DELTA")
        for prev, bar in pairwise(bars):
            units = target_units(
                forged.code,
                (prev, bar),
                decision_time=bar.available_at,
                units=units,
                drawdown_pct=0,
                feature=feature,
            )
            targets.append(units)
        keys = dict(payload["keys"])
        keys["strategy_digest"] = strategy_digest(forged.code_digest, strategy_compiler(spec))
        frozen_params = json.loads(register.evidence(source.parameters_ref))
        keys["experiment_key"] = experiment_key(
            keys["strategy_digest"],
            {
                "data_ref": sha256(
                    encode([draft["evidence_digest"], frozen_params["oos"]])
                ).hexdigest(),
                "cost_ref": sha256(encode(draft["cost"])).hexdigest(),
                "execution_ref": sha256(
                    encode(
                        {
                            "feature": feature,
                            "lookback": draft["lookback"],
                            "max_trials": draft["max_trials"],
                            "engine": frozen_params["engine"],
                            "execution_profile": frozen_params["execution_profile"],
                            "min_volume_lots": draft.get("min_volume_lots", 1),
                            "evaluation_policy": draft.get("evaluation_policy"),
                            "split_policy": frozen_params.get("split_policy"),
                        }
                    )
                ).hexdigest(),
            },
        )
        if keys["hypothesis_key"] != hypothesis_key(claim_from_draft(draft)):
            raise ValueError("LAB strategy hypothesis key mismatch")
        return forged, {
            "protocol_id": source.protocol_id,
            "parameters_ref": source.parameters_ref,
            "strategy_id": "LAB-" + sha256(task_id.encode()).hexdigest()[:40].upper(),
            "version": 1,
            "compiler": strategy_compiler(spec),
            "spec": {**spec, "feature": feature},
            "feature_meaning": FEATURE_SEMANTICS[feature],
            "code_digest": forged.code_digest,
            "keys": keys,
            "call": [
                reply.request.call_id,
                reply.model_id,
                reply.prompt_digest,
                reply.response_digest,
            ],
            "tests": [item.name for item in forged.tests],
            "strategy_attempts": attempts,
            "training_targets": targets,
        }

    def _backtest(self, dispatch: AgentDispatch) -> MissionState:
        task = dispatch.task
        database = Path(self._database)
        register = SyntheticExperimentRegister(database)
        attempt_id = None
        claimed = False
        evidence = None
        try:
            request = load_task_request(self._journal, task.task_id)
            if request is None or request.kind != "lab_backtest":
                raise ValueError("unexpected backtest request")
            digest = self._parent_result(
                task.task_id,
                "lab_backtest",
                request.payload["parent"],
                WorkType.STRATEGY_IMPLEMENTATION,
            )
            strategy = request.payload["strategy"]
            code = load_lab_strategy(
                LocalStrategyRegistry(database), register, strategy, expected_digest=digest
            )
            protocol = register.protocol(strategy["protocol_id"])
            attempt_id = "SYNTH-LAB-RUN-" + protocol.parameters_ref[:32].upper()
            with self._authority() as conn:
                current = self._journal.load(task.task_id, connection=conn)
                if current != task or task.expires_at is None or time() >= task.expires_at:
                    raise TransitionDenied("backtest lease no longer valid")
                claimed = register.claim_start(
                    attempt_id,
                    protocol.protocol_id,
                    started_at=datetime.now(UTC),
                    connection=conn.connection.driver_connection,
                )
            if not claimed:
                raise ValueError("LAB protocol already consumed its one evaluation")
            params = json.loads(register.evidence(protocol.parameters_ref))

            def record_run(kind, refs, compute):
                manifest = encode(
                    {
                        "parent": protocol.protocol_id,
                        "kind": kind,
                        "refs": refs,
                        "strategy_digest": digest,
                    }
                )
                ref = sha256(manifest).hexdigest()
                child = FrozenProtocol(
                    "SYNTH-WF-" + ref[:40].upper(),
                    protocol.frozen_at,
                    protocol.hypothesis_ref,
                    protocol.evaluation_ref,
                    digest,
                    ref,
                    tuple(refs),
                )
                sub_id = "SYNTH-WF-RUN-" + ref[:40].upper()
                with self._authority() as conn:
                    if (
                        self._journal.load(task.task_id, connection=conn) != task
                        or time() >= task.expires_at
                    ):
                        raise TransitionDenied("diagnostic lease no longer valid")
                    connection = conn.connection.driver_connection
                    register.freeze_ohlcv(
                        child, parameters=manifest, store=self._store, connection=connection
                    )
                    if not register.claim_start(
                        sub_id,
                        child.protocol_id,
                        started_at=datetime.now(UTC),
                        connection=connection,
                    ):
                        raise TransitionDenied("diagnostic already consumed")
                outcome = compute()
                payload = encode(outcome) if outcome["status"] == "COMPLETED" else None
                with self._authority() as conn:
                    if (
                        self._journal.load(task.task_id, connection=conn) != task
                        or time() >= task.expires_at
                    ):
                        raise TransitionDenied("diagnostic lease no longer valid")
                    register.finish(
                        sub_id,
                        AttemptOutcome(
                            datetime.now(UTC),
                            OutcomeKind.COMPLETED if payload is not None else OutcomeKind.FAILED,
                            sha256(payload).hexdigest()
                            if payload is not None
                            else StopReason.INVALID_INPUT,
                        ),
                        evidence=payload,
                        connection=conn.connection.driver_connection,
                    )
                return {**outcome, "attempt_id": sub_id, "protocol_id": child.protocol_id}

            evidence = evaluate_backtest(
                code,
                params,
                strategy,
                store=self._store,
                train_sessions=self._sessions,
                oos_sessions=self._oos,
                **(
                    {"record_run": record_run}
                    if "rolling_training" in params["draft"].get("evaluation_policy", {})
                    else {}
                ),
            )
            digest = sha256(evidence).hexdigest()
            result = TaskExecutionResult(
                True, digest, "LAB_BACKTEST_COMPLETED", evidence_digest=digest
            )
        except TransitionDenied:
            raise
        except (KeyError, TypeError, ValueError):
            result = failure_result("BACKTEST_REJECTED")
        with self._authority() as conn:
            now = int(time())
            self._journal.transition(
                task.task_id,
                Command(
                    Action.SUCCEED if result.ok else Action.FAIL,
                    task.revision,
                    now,
                    lease=dispatch.lease,
                    digest=result.digest,
                ),
                connection=conn,
            )
            if claimed:
                register.finish(
                    attempt_id,
                    AttemptOutcome(
                        datetime.now(UTC),
                        OutcomeKind.COMPLETED if result.ok else OutcomeKind.FAILED,
                        result.digest if result.ok else StopReason.INVALID_INPUT,
                    ),
                    evidence=evidence if result.ok else None,
                    connection=conn.connection.driver_connection,
                )
            record_task_result(self._journal, task.task_id, result, now=now, connection=conn)
            return self._move(
                conn, "BACKTESTED" if result.ok else "FAILED", result.summary, task.task_id
            )

    def archive(self) -> dict:
        """Read this mission's stored archive, not the shared verified-memory view."""
        with self._journal.engine.connect() as conn:
            self._state(conn)
            if not conn.exec_driver_sql(
                "SELECT 1 FROM sqlite_master WHERE name='aqs_lab_archives' AND type='table'"
            ).scalar():
                raise KeyError("LAB archive not published")
            row = conn.execute(
                text("SELECT digest, payload FROM aqs_lab_archives WHERE mission=:id"),
                {"id": self._id},
            ).one_or_none()
        if row is None:
            raise KeyError("LAB archive not published")
        if sha256(row.payload).hexdigest() != row.digest:
            raise ValueError("LAB archive evidence mismatch")
        return {"digest": row.digest, "archive": json.loads(row.payload)}

    def _feedback(self) -> dict:
        stored = self.archive()
        archive = stored["archive"]
        state = self._round_status()
        if (
            archive["mission_id"] != self._mission
            or archive["round_no"] != 1
            or archive["scope"] != "LAB_OFFLINE"
            or archive["terminal_status"] != state.status
            or archive["task_id"] != state.task_id
            or archive["admission"] != "INELIGIBLE"
        ):
            raise ValueError("LAB feedback scope mismatch")
        now = datetime.now(UTC)
        created = SyntheticMemoryStore(Path(self._database)).private_experiment_created_at(
            archive["memory_id"], actor="A00", source_digest=stored["digest"], as_of=now
        )
        expires = created + timedelta(days=7)  # LAB execution clock, not historical market time.
        if now >= expires:
            raise ValueError("LAB feedback expired; new evidence required")
        evaluation = archive["evaluation"]
        if evaluation is not None:
            (attempt,) = archive["attempts"]
            if self._journal.load(state.task_id).result != attempt["evidence_digest"]:
                raise ValueError("LAB feedback result mismatch")
            ledger = json.loads(
                SyntheticExperimentRegister(Path(self._database)).evidence(
                    attempt["evidence_digest"]
                )
            )
        feedback = {
            "archive_digest": stored["digest"],
            "memory_ref": archive["memory_id"],
            "experience_level": "L1_ONLY",
            "market": "STOCK",
            "evidence_kind": "LAB_OFFLINE_OUTCOME_NOT_MARKET_FACT",
            "expires_at": expires.isoformat(),
            "market_cutoff": self._oos[-1].isoformat(),
            "protocol_id": archive["protocol_id"],
            "task_id": archive["task_id"],
            "status": archive["terminal_status"],
            "failure_codes": archive["failure_codes"],
            "method": archive.get("method"),
            "oos": evaluation["oos"] if evaluation is not None else None,
            # The pre-V3.3 three-session fixture keeps its routing behaviour only when this
            # marker says so; it is never counted as a valid V3.3 two-round result.
            "fixture_mode": (
                "V33_ENHANCED" if self._evaluation_policy is not None else "LEGACY_FIXTURE"
            ),
        }
        # Archive bytes stay unchanged; the versioned semantics are derived on read.
        state = (
            "VALID"
            if evaluation is not None and archive["failure_codes"] == legacy_codes(evaluation)
            else "MISSING"
            if evaluation is None
            else "INVALID"
        )
        if state == "VALID" and self._evaluation_policy is not None:
            # Historical enhanced archives remain readable, but their superseded sample
            # contract cannot authorize new work. Never update or re-sign the archive.
            try:
                stock = evaluation["stock_evaluation"]
                plan = verify_fold_plan(ledger["fold_plan"])
                sample = stock["sample_sufficiency"]
                if (
                    stock["fold_plan"]["plan_digest"] != plan["plan_digest"]
                    or not {"valid_rolling_folds", "oos_completed_trades"} <= sample.keys()
                ):
                    state = "INVALID"
            except (KeyError, TypeError, ValueError, AttributeError):
                state = "INVALID"
        try:
            feedback["failure_semantics"] = normalize_feedback(
                evaluation,
                legacy_codes(evaluation) if evaluation is not None else archive["failure_codes"],
                state,
                context={
                    "source_digest": "archive:" + stored["digest"][:12],
                    "terminal_status": archive["terminal_status"],
                    "evidence_refs": ["forward:" + stored["digest"][:12]],
                    "eligible_after": None,
                },
            )
        except ValueError:
            feedback["failure_semantics"] = normalize_feedback(
                None,
                archive["failure_codes"],
                "INVALID",
                context={
                    "source_digest": "archive:" + stored["digest"][:12],
                    "terminal_status": archive["terminal_status"],
                    "evidence_refs": ["forward:" + stored["digest"][:12]],
                    "eligible_after": None,
                },
            )
        return feedback

    def run(self) -> dict:
        """One bounded LAB launch. No network, chat, or unbounded event loop."""
        if self._second is None:
            raise ValueError("dual-round run requires both authorized windows")
        self.start()
        for _ in range(16):
            state = self.tick()
            try:
                archives = [self.archive()]
            except KeyError:
                continue
            if (
                self._round_status().task_id is not None
                and self._round_status().status != "CANCELLED"
            ):
                try:
                    archives.append(self._second.archive())
                except KeyError:
                    continue
            return {
                "mission_id": self._mission,
                "status": state.status,
                "reason": state.reason,
                "model_source": "MOCK",
                "assets_admitted": 0,
                "archives": archives,
                **(
                    {
                        "round_evidence": [
                            {
                                "round_no": entry["archive"]["round_no"],
                                "archive_digest": entry["digest"],
                                "previous_archive_digest": entry["archive"][
                                    "previous_archive_digest"
                                ],
                                "task_id": entry["archive"]["task_id"],
                                "protocol_id": entry["archive"]["protocol_id"],
                                "memory_id": entry["archive"]["memory_id"],
                                "attempts": entry["archive"]["attempts"],
                                "oos": entry["archive"]["evaluation"]["oos"]
                                if entry["archive"]["evaluation"]
                                else None,
                                "terminal_status": entry["archive"]["terminal_status"],
                                "failure_codes": entry["archive"]["failure_codes"],
                            }
                            for entry in archives
                        ]
                    }
                    if self._evaluation_policy is not None
                    else {}
                ),
            }
        return {"mission_id": self._mission, "status": "INCOMPLETE", "reason": "TICK_LIMIT"}

    def _archive_terminal(self) -> MissionState:
        register = SyntheticExperimentRegister(Path(self._database))
        memories = SyntheticMemoryStore(Path(self._database))
        with self._authority() as conn:
            state = self._state(conn)
            if state.status not in ("BACKTESTED", "FAILED", "NO_OP", "CANCELLED"):
                return state
            conn.exec_driver_sql("""
                CREATE TABLE IF NOT EXISTS aqs_lab_archives (
                  mission TEXT PRIMARY KEY, digest TEXT NOT NULL, payload BLOB NOT NULL
                )
            """)
            if conn.execute(
                text("SELECT 1 FROM aqs_lab_archives WHERE mission=:id"), {"id": self._id}
            ).scalar():
                return state
            attempts, attempt_count, evaluation = [], 0, None
            strategy_attempts = []
            failed_strategy_task_id = None
            protocol_id = experiment_digest = method = None
            keys = None
            feature_meaning = None
            selected = json.loads(
                conn.execute(
                    text("SELECT evidence FROM aqs_lab_selection WHERE mission=:id"),
                    {"id": self._id},
                ).scalar_one()
                or "{}"
            )
            if state.task_id is not None:
                task = self._journal.load(state.task_id, connection=conn)
                try:
                    request = load_task_request(self._journal, task.task_id)
                    if request is not None and request.kind in ("lab_strategy", "lab_backtest"):
                        parent = self._journal.load(request.payload["parent"], connection=conn)
                        strategy = (
                            request.payload["strategy"] if request.kind == "lab_backtest" else None
                        )
                        source = strategy if strategy is not None else request.payload
                        expected = (
                            sha256(encode(strategy)).hexdigest()
                            if strategy is not None
                            else source["parameters_ref"]
                        )
                        if (
                            _child_id(parent.task_id, request.kind) != task.task_id
                            or parent.state is not TaskState.SUCCEEDED
                            or parent.result != expected
                        ):
                            raise ValueError("LAB archive parent evidence mismatch")
                        protocol = register.protocol(source["protocol_id"])
                        if protocol.parameters_ref != source["parameters_ref"]:
                            raise ValueError("LAB archive protocol evidence mismatch")
                        protocol_id = protocol.protocol_id
                        if strategy is not None:
                            strategy_attempts = strategy.get("strategy_attempts", [])
                        else:
                            failed_strategy_task_id = task.task_id
                        attempts, attempt_count, evaluation = summarize_attempts(
                            register, protocol_id, result_digest=task.result, strategy=strategy
                        )
                        keys = source.get("keys")
                        if evaluation is not None:
                            experiment_digest = task.result
                            method = strategy["spec"]["operator"]
                            feature_meaning = strategy.get("feature_meaning")
                except (KeyError, TypeError, ValueError):
                    pass  # Missing or invalid linked evidence never becomes a positive evaluation.
            if attempt_count > 1:
                failures = ["ATTEMPT_LIMIT_EXCEEDED"]
            elif evaluation is not None:
                failures = evaluation["failure_codes"]
            else:
                failures = [
                    "EVIDENCE_MISSING_OR_INVALID" if state.status == "BACKTESTED" else state.reason
                ]
            if (
                failed_strategy_task_id
                and conn.exec_driver_sql(
                    "SELECT 1 FROM sqlite_master WHERE name='aqs_lab_strategy_attempts' AND type='table'"
                ).scalar()
            ):
                strategy_attempts = [
                    json.loads(row[0])
                    for row in conn.exec_driver_sql(
                        "SELECT payload FROM aqs_lab_strategy_attempts WHERE task=? ORDER BY ordinal",
                        (failed_strategy_task_id,),
                    )
                ]
            # Pending experience is not promoted to VALID or included in shared memory search.
            memory_id = "LAB-" + sha256(self._id.encode()).hexdigest()[:28].upper()
            payload = encode(
                {
                    "format": "LAB_ARCHIVE_V1",
                    "scope": "LAB_OFFLINE",
                    "mission_id": self._mission,
                    "round_no": self._round,
                    "method": method,
                    **({"feature_meaning": feature_meaning} if feature_meaning is not None else {}),
                    **({"keys": keys} if keys is not None else {}),
                    "selection": selected.get("selection"),
                    "previous_archive_digest": selected.get("feedback", {}).get("archive_digest"),
                    "terminal_status": state.status,
                    "task_id": state.task_id,
                    "protocol_id": protocol_id,
                    "attempts": attempts,
                    **({"strategy_attempts": strategy_attempts} if strategy_attempts else {}),
                    "evaluation": evaluation,
                    "attempt_count": attempt_count,
                    "excluded_count": attempt_count - len(attempts),
                    "failure_codes": failures,
                    "memory_id": memory_id,
                    "memory_status": "PENDING",
                    "experience": {
                        "market": "STOCK",
                        "tier": "L1_ONLY",
                        "retest": "NEW_AUTHORIZED_WINDOW_ONLY",
                        "market_cutoff": self._oos[-1].isoformat(),
                        "validity_days": 7,
                    },
                    "statistics": "NOT_RUN",
                    "audit": "NOT_RUN",
                    "g6": "NOT_RUN",
                    "replay": "NOT_RUN",
                    "admission": "INELIGIBLE",
                }
            )
            digest = sha256(payload).hexdigest()
            memories.add(
                memory_id,
                MemoryType.EXPERIMENT,
                "A00",
                MemoryVisibility.PRIVATE,
                payload.decode(),
                digest,
                experiment_digest=experiment_digest,
                created_at=datetime.now(UTC),
                confidence=LOCAL_CONFIDENCE,
                event_id=memory_id,
                connection=conn.connection.driver_connection,
            )
            conn.execute(
                text("INSERT INTO aqs_lab_archives VALUES (:id, :digest, :payload)"),
                {"id": self._id, "digest": digest, "payload": payload},
            )
            return state

    def _move(self, conn: Connection, status: str, reason: str, task: str) -> MissionState:
        conn.execute(
            text(
                "UPDATE aqs_lab_selection SET status=:status, reason=:reason, task_id=:task WHERE mission=:id"
            ),
            {"status": status, "reason": reason, "task": task, "id": self._id},
        )
        return self._state(conn)

    @staticmethod
    def _review_viability(
        discussion: SyntheticDiscussion, conn: Connection, evidence: dict
    ) -> bool:
        viable = evidence["research_value"]["training_close_levels"] > 1
        session = discussion.open_session(
            "LAB signal viability",
            "Check whether a directional rule can be exercised on the frozen training sample",
            "One deterministic data check and coordinator decision",
            frozenset({AgentId.A00, AgentId.A03}),
            max_rounds=1,
            connection=conn,
        )
        session_id = session["session_id"]
        statement = discussion.statement(
            session_id,
            AgentId.A03,
            "Training close prices vary" if viable else "All training close prices are equal",
            evidence_refs=tuple(evidence["snapshot_refs"]),
            connection=conn,
        )
        discussion.conclude(
            session_id,
            coordinator=AgentId.A00,
            conclusion="Proceed to hypothesis"
            if viable
            else "Reject uninformative training sample",
            dissent=() if viable else (statement["statement_id"],),
            connection=conn,
        )
        evidence["viability_review"] = {
            "source": "DETERMINISTIC_LAB_CHECK",
            "session_id": session_id,
            "statement_id": statement["statement_id"],
            "decision": "PROCEED" if viable else "REJECT",
        }
        return viable

    def _finish(
        self,
        status: str,
        reason: str,
        evidence: dict,
        *,
        opportunity: str | None = None,
        claim: dict | None = None,
    ) -> MissionState:
        claim = claim if claim is not None else evidence.get("claim")
        discussion = (
            SyntheticDiscussion(Path(self._database))
            if opportunity is not None and claim is not None and self._oos
            else None
        )
        with self._authority() as conn:
            conn.exec_driver_sql("""
                CREATE TABLE IF NOT EXISTS aqs_research_index (
                  hypothesis_key TEXT,
                  task_id TEXT PRIMARY KEY,
                  opportunity_key TEXT NOT NULL,
                  method TEXT NOT NULL,
                  evidence_digest TEXT NOT NULL,
                  created_at INTEGER NOT NULL,
                  UNIQUE(hypothesis_key, evidence_digest)
                )
            """)
            conn.exec_driver_sql("""
                CREATE UNIQUE INDEX IF NOT EXISTS aqs_pending_opportunity
                ON aqs_research_index(opportunity_key, evidence_digest)
                WHERE hypothesis_key IS NULL
            """)
            task_id = None
            if opportunity is not None and claim is not None:
                if discussion is not None and not self._review_viability(
                    discussion, conn, evidence
                ):
                    status, reason, claim = "NO_OP", "UNINFORMATIVE_TRAINING", None
                if claim is not None:
                    duplicate = conn.execute(
                        text("""SELECT task_id FROM aqs_research_index
                            WHERE opportunity_key=:key AND evidence_digest=:evidence
                            AND hypothesis_key IS NULL"""),
                        {"key": opportunity, "evidence": evidence["evidence_digest"]},
                    ).scalar_one_or_none()
                    if duplicate is not None:
                        evidence["duplicate_task_id"] = duplicate
                        status, reason, claim = "NO_OP", "DUPLICATE_RESEARCH", None
                evidence_digest = evidence["evidence_digest"]
                if claim is not None:
                    evidence["keys"] = {
                        "opportunity": opportunity,
                        "hypothesis_key": None,
                        "strategy_digest": None,
                        "experiment_key": None,
                    }
                    evidence["claim"] = claim
                    prior = conn.execute(
                        text("""
                        SELECT task_id, hypothesis_key, method, evidence_digest
                        FROM aqs_research_index
                        WHERE opportunity_key = :opportunity
                        ORDER BY created_at, rowid LIMIT 1
                        """),
                        {"opportunity": opportunity},
                    ).one_or_none()
                    priority = Priority.NEW_OPPORTUNITY
                    if prior is not None:
                        changed = prior[3] != evidence_digest
                        evidence["parent_research"] = {
                            "task_id": prior[0],
                            "hypothesis_key": prior[1],
                            "method": prior[2],
                            "change": "DATA" if changed else "NONE",
                        }
                        evidence["prior"] = {
                            "task_id": prior[0],
                            "experiment_key": None,
                            "reason": "NEW_EVIDENCE" if changed else "SAME_EVIDENCE",
                            "evidence_digest": evidence_digest,
                        }
                        priority = Priority.ACTIVE_RESEARCH
                    evidence["research_value"]["novelty"] = (
                        "REVISION" if prior is not None else "NEW_SCOPE"
                    )
                    evidence["research_value"]["priority"] = priority.name
                    now = int(time())
                    task_id = (
                        "lab-"
                        + sha256(encode([self._id, opportunity, evidence_digest])).hexdigest()[:60]
                    )
                    self._journal.create(
                        task_id,
                        max_attempts=2,
                        lease_duration=60,
                        retry_delay=1,
                        now=now,
                        priority=priority,
                        connection=conn,
                    )
                    save_task_request(
                        self._journal,
                        task_id,
                        kind="lab_hypothesis",
                        payload=evidence,
                        now=now,
                        connection=conn,
                    )
                    conn.execute(
                        text("""
                        INSERT INTO aqs_research_index
                          (hypothesis_key, task_id, opportunity_key, method, evidence_digest, created_at)
                        VALUES (:key, :task, :opportunity, :method, :evidence, :now)
                    """),
                        {
                            "key": None,
                            "task": task_id,
                            "opportunity": opportunity,
                            "method": "",
                            "evidence": evidence_digest,
                            "now": now,
                        },
                    )
            conn.execute(
                text("""
                UPDATE aqs_lab_selection SET status=:status, reason=:reason, task_id=:task,
                  evidence=:evidence WHERE mission=:id
            """),
                {
                    "status": status,
                    "reason": reason,
                    "task": task_id,
                    "evidence": json.dumps(evidence, sort_keys=True, separators=(",", ":")),
                    "id": self._id,
                },
            )
            return self._state(conn)
