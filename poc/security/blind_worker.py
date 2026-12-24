"""Fixed blind worker and research negative probe; no arbitrary execution or disclosure."""

from __future__ import annotations

import json
import os
import re
import socket
import sqlite3
import sys
from contextlib import closing
from datetime import UTC, datetime
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from poc.backtest.lab_stock_backtest import evaluate_window
from poc.backtest.synthetic_close_accounting import FixedThreshold
from poc.data.synthetic_ohlcv import FrozenOHLCV
from poc.research.local_strategy_forge import ForgeRejected
from poc.security.blind_execution import (
    FAILURE_CATEGORIES,
    RESULT_KEYS,
    RUN_KEYS,
)

BLIND_DB = Path("/aqs-blind/blind.sqlite")
INPUT_DIR = Path("/aqs-input")
OUTPUT_DIR = Path("/aqs-output")
MAX_INPUT = 256 * 1024
MAX_RUN = 8 * 1024
BLIND_KEYS = frozenset({"schema", "blind_set_id", "protocol_id", "symbol", "sessions", "refs"})
PARAMETER_KEYS = frozenset(
    {
        "schema",
        "initial_cash",
        "threshold_ticks",
        "fee_per_change",
        "mode",
        "max_drawdown_pct",
        "min_volume_lots",
        "feature",
        "sell_surcharge",
    }
)
_ID = re.compile(r"SYNTH-[A-Z0-9-]{1,48}")
_HEX = re.compile(r"[0-9a-f]{64}")
_AUTH = re.compile(r"[0-9a-f]{32}")
_SYMBOL = re.compile(r"[A-Z0-9_]{1,20}")


class WorkerReject(Exception):
    def __init__(self, category: str) -> None:
        super().__init__(category)
        self.category = category


def _read(path: Path, limit: int) -> bytes:
    if path.stat().st_size > limit:
        raise WorkerReject("DATA_REJECTED")
    data = path.read_bytes()
    if len(data) > limit:
        raise WorkerReject("DATA_REJECTED")
    return data


def _json(raw: bytes) -> object:
    try:
        return json.loads(
            raw.decode("utf-8"),
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError("non-finite JSON")),
        )
    except (UnicodeError, ValueError):
        raise WorkerReject("DATA_REJECTED") from None


def _file_hash(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _read_run() -> dict[str, object]:
    run = _json(_read(INPUT_DIR / "input_run", MAX_RUN))
    if type(run) is not dict or run.keys() != RUN_KEYS or run.get("schema") != 1:
        raise WorkerReject("DATA_REJECTED")
    for name in ("attempt_id", "blind_set_id", "protocol_id", "candidate_id"):
        value = run[name]
        if type(value) is not str or _ID.fullmatch(value) is None:
            raise WorkerReject("DATA_REJECTED")
    for name in ("authorization_id", "submission_digest", "blind_set_sha256", "code_sha256",
                 "parameters_sha256"):
        value = run[name]
        if type(value) is not str:
            raise WorkerReject("DATA_REJECTED")
        if name == "authorization_id" and _AUTH.fullmatch(value) is None:
            raise WorkerReject("DATA_REJECTED")
        if name != "authorization_id" and _HEX.fullmatch(value) is None:
            raise WorkerReject("DATA_REJECTED")
    return run


def _read_parameters() -> tuple[str, FixedThreshold, int, str, int]:
    raw = _read(INPUT_DIR / "input_parameters", MAX_INPUT)
    params = _json(raw)
    if type(params) is not dict or params.keys() != PARAMETER_KEYS or params.get("schema") != 1:
        raise WorkerReject("DATA_REJECTED")
    for name, low, high in (
        ("initial_cash", 1, 1_000_000_000_000),
        ("threshold_ticks", 1, 10_000),
        ("fee_per_change", 0, 1_000_000),
        ("max_drawdown_pct", 1, 100),
        ("min_volume_lots", 1, 1_000_000),
        ("sell_surcharge", 0, 1_000_000),
    ):
        value = params[name]
        if type(value) is not int or not low <= value <= high:
            raise WorkerReject("DATA_REJECTED")
    if params["mode"] not in ("breakout", "reversion"):
        raise WorkerReject("DATA_REJECTED")
    if params["feature"] not in ("CLOSE_DELTA", "OPEN_DELTA"):
        raise WorkerReject("DATA_REJECTED")
    config = FixedThreshold(
        params["initial_cash"], params["threshold_ticks"], params["fee_per_change"]
    )
    return (
        params["mode"],
        config,
        params["min_volume_lots"],
        params["feature"],
        params["sell_surcharge"],
    )


def _read_blind_set(
    run: dict[str, object],
) -> tuple[str, tuple[FrozenOHLCV, ...]]:
    if _file_hash(BLIND_DB) != run["blind_set_sha256"]:
        raise WorkerReject("DATA_REJECTED")
    with closing(
        sqlite3.connect(f"file:{BLIND_DB.as_posix()}?mode=ro", uri=True, timeout=10)
    ) as conn:
        row = conn.execute(
            "SELECT manifest FROM blind_set WHERE blind_set_id = ?", (run["blind_set_id"],)
        ).fetchone()
        if row is None or type(row[0]) not in (bytes, str):
            raise WorkerReject("DATA_REJECTED")
        try:
            manifest = json.loads(row[0])
        except (TypeError, ValueError):
            raise WorkerReject("DATA_REJECTED") from None
        if (
            type(manifest) is not dict
            or manifest.keys() != BLIND_KEYS
            or manifest.get("schema") != 1
            or manifest.get("blind_set_id") != run["blind_set_id"]
            or manifest.get("protocol_id") != run["protocol_id"]
        ):
            raise WorkerReject("DATA_REJECTED")
        symbol = manifest.get("symbol")
        sessions_raw = manifest.get("sessions")
        refs = manifest.get("refs")
        if (
            type(symbol) is not str
            or _SYMBOL.fullmatch(symbol) is None
            or type(sessions_raw) is not list
            or type(refs) is not list
            or not 3 <= len(sessions_raw) <= 60
            or len(refs) != len(sessions_raw)
        ):
            raise WorkerReject("DATA_REJECTED")
        sessions: list[datetime] = []
        snapshots: list[FrozenOHLCV] = []
        for session_raw, ref in zip(sessions_raw, refs, strict=True):
            if type(session_raw) is not str or type(ref) is not str or _HEX.fullmatch(ref) is None:
                raise WorkerReject("DATA_REJECTED")
            try:
                session = datetime.fromisoformat(session_raw).astimezone(UTC)
            except (ValueError, TypeError):
                raise WorkerReject("DATA_REJECTED") from None
            if sessions and session <= sessions[-1]:
                raise WorkerReject("DATA_REJECTED")
            snapshot = conn.execute(
                "SELECT manifest FROM synthetic_ohlcv WHERE id = ?", (ref,)
            ).fetchone()
            if snapshot is None or type(snapshot[0]) is not bytes:
                raise WorkerReject("DATA_REJECTED")
            raw = snapshot[0]
            if sha256(raw).hexdigest() != ref:
                raise WorkerReject("DATA_REJECTED")
            try:
                frozen = FrozenOHLCV.decode(raw)
            except (TypeError, ValueError):
                raise WorkerReject("DATA_REJECTED") from None
            if frozen.bar.event_time != session:
                raise WorkerReject("DATA_REJECTED")
            sessions.append(session)
            snapshots.append(frozen)
    return symbol, tuple(snapshots)


def _failure_digest(
    run: dict[str, object], category: str, exc: BaseException
) -> str:
    payload = {
        "attempt_id": run["attempt_id"],
        "blind_set_id": run["blind_set_id"],
        "category": category,
        "exception": type(exc).__name__,
        "detail": str(exc)[:2048],
    }
    return sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    ).hexdigest()


def _write_result(
    attempt_id: str,
    status: str,
    outcome: str | None,
    failure_category: str | None,
    evidence_digest: str,
) -> None:
    result = {
        "schema": 1,
        "attempt_id": attempt_id,
        "status": status,
        "outcome": outcome,
        "failure_category": failure_category,
        "evidence_digest": evidence_digest,
    }
    if result.keys() != RESULT_KEYS:
        raise RuntimeError("worker result schema drift")
    raw = json.dumps(
        result, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("ascii")
    if len(raw) > 2048:
        raise RuntimeError("worker result exceeds disclosure ceiling")
    with (OUTPUT_DIR / "output_result").open("xb") as stream:
        stream.write(raw)


def _run_worker() -> None:
    run = _read_run()
    attempt_id = str(run["attempt_id"])
    try:
        code = _read(INPUT_DIR / "input_code", MAX_INPUT)
        parameters_raw = _read(INPUT_DIR / "input_parameters", MAX_INPUT)
        if (
            sha256(code).hexdigest() != run["code_sha256"]
            or sha256(parameters_raw).hexdigest() != run["parameters_sha256"]
        ):
            raise WorkerReject("DATA_REJECTED")
        try:
            code_text = code.decode("utf-8")
        except UnicodeError:
            raise WorkerReject("CODE_REJECTED") from None
        _, config, min_volume_lots, feature, sell_surcharge = _read_parameters()
        symbol, snapshots = _read_blind_set(run)
        result = evaluate_window(
            code_text,
            snapshots,
            symbol=symbol,
            config=config,
            min_volume_lots=min_volume_lots,
            feature=feature,
            sell_surcharge=sell_surcharge,
        )
        outcome = (
            "SUPPORTED_ON_FIXTURE"
            if Fraction(result["net_return"]) > 0
            else "FALSIFIED_ON_FIXTURE"
        )
        evidence = {
            "attempt_id": attempt_id,
            "blind_set_id": run["blind_set_id"],
            "code_sha256": run["code_sha256"],
            "parameters_sha256": run["parameters_sha256"],
            "result": result,
        }
        digest = sha256(
            json.dumps(
                evidence, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str
            ).encode("ascii")
        ).hexdigest()
        _write_result(attempt_id, "COMPLETED", outcome, None, digest)
    except Exception as exc:  # noqa: BLE001 - every failure must become a fixed category
        if isinstance(exc, WorkerReject):
            category = exc.category
        elif isinstance(exc, ForgeRejected):
            category = "CODE_REJECTED"
        elif isinstance(exc, (sqlite3.Error, OSError)):
            category = "DATA_REJECTED"
        elif isinstance(exc, (ValueError, KeyError, TypeError, ArithmeticError)):
            category = "EVAL_REJECTED"
        else:
            category = "EXECUTION_FAILED"
        if category not in FAILURE_CATEGORIES:
            category = "EXECUTION_FAILED"
        _write_result(
            attempt_id, "NOT_EVALUATED", None, category, _failure_digest(run, category, exc)
        )


def _probe_main() -> int:
    checks = {
        "blind_dir_absent": not Path("/aqs-blind").exists(),
        "blind_file_absent": not Path("/aqs-blind/blind.sqlite").exists(),
        "input_dir_absent": not INPUT_DIR.exists(),
        "output_dir_absent": not OUTPUT_DIR.exists(),
        "docker_socket_absent": not Path("/var/run/docker.sock").exists(),
    }
    try:
        connection = socket.create_connection(("1.1.1.1", 80), timeout=1)
    except OSError:
        checks["network_blocked"] = True
    else:
        connection.close()
        checks["network_blocked"] = False
    print(json.dumps(checks, sort_keys=True, separators=(",", ":"), ensure_ascii=True), flush=True)
    return 0 if all(checks.values()) else 1


def _run_v2(*, interrupt_after_compute=False) -> None:
    from poc.security.blind_v2 import interpret

    run = _read_run()
    # One output directory per durable host reservation. Claim it before
    # reading any blind snapshots, even for a process restarted without a result.
    with (OUTPUT_DIR / "consumed").open("xb") as handle:
        handle.write(b"one")
        handle.flush()
        os.fsync(handle.fileno())
    attempt = str(run["attempt_id"])
    try:
        result = interpret(
            run,
            _read(INPUT_DIR / "input_code", MAX_INPUT),
            _read(INPUT_DIR / "input_parameters", MAX_RUN),
            _read_blind_set,
        )
    except Exception as exc:  # noqa: BLE001 - only categories leave the blind process
        category = exc.category if isinstance(exc, WorkerReject) else "EVAL_REJECTED"
        _write_result(attempt, "NOT_EVALUATED", None, category, _failure_digest(run, category, exc))
        return
    if interrupt_after_compute:
        os._exit(74)
    _write_result(attempt, result.status, result.outcome, None, result.evidence_digest)


def main() -> int:
    args = sys.argv[1:]
    try:
        if args == ["v2"]:
            _run_v2()
            return 0
        if args == ["worker"]:
            _run_worker()
            return 0
        if args == ["probe"]:
            return _probe_main()
    except Exception:  # noqa: BLE001 - fixed worker must not expose a traceback
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
