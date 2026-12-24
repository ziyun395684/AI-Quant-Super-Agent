"""Offline stock V2 interpreter for fixed synthetic blind fixtures. No provider or G6."""

import json
from dataclasses import asdict
from fractions import Fraction
from hashlib import sha256

from poc.research import strategy_spec_v2 as spec
from poc.research.local_strategy_registry import _artifact_digest
from poc.research.strategy_runtime import (
    ReplayConfig,
    _self_test_digest,
    _verify_stored_artifact,
    replay_strategy,
)
from poc.security.blind_execution import BlindResult, parse_blind_result
from poc.security.synthetic_audit_submission import SubmissionArtifacts


def _encode(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode()


def _metadata(strategy, version, compiled):
    tests = _self_test_digest(compiled)
    return _encode(
        {
            "strategy": strategy,
            "version": version,
            "compiler": compiled.compiler,
            "tests": tests,
            "artifact": _artifact_digest(
                strategy, version, compiled.digest, compiled.compiler, tests
            ),
        }
    )


def package(registry, artifact):
    """Only export an immutable, compiled registry version. No model content or paths."""
    compiled = _verify_stored_artifact(registry, artifact)
    return artifact.spec_json.encode(), _metadata(artifact.strategy_id, artifact.version, compiled)


def submission(code, parameters):
    """Reconstruct the exact host submission from bounded bytes, never Python code."""
    if (
        type(code) is not bytes
        or type(parameters) is not bytes
        or not (0 < len(code) <= 262144 and 0 < len(parameters) <= 8192)
    ):
        raise ValueError("invalid V2 input size")
    doc = json.loads(code)
    meta = json.loads(parameters)
    if (
        not isinstance(meta, dict)
        or not isinstance(meta.get("strategy"), str)
        or not 1 <= len(meta["strategy"]) <= 128
        or type(meta.get("version")) is not int
        or meta["version"] < 1
    ):
        raise ValueError("invalid V2 metadata")
    compiled = spec.compile_strategy_spec(doc)
    if (
        compiled.spec["market"] != "STOCK"
        or compiled.spec["period"] != "1d"
        or code != spec.canonical_json(doc).encode()
        or parameters != _metadata(meta["strategy"], meta["version"], compiled)
    ):
        raise ValueError("V2 artifact changed")
    candidate = "SYNTH-V2-" + meta["artifact"][:40].upper()
    artifacts = SubmissionArtifacts(
        code, parameters, compiled.compiler.encode(), b"T29-SYNTHETIC-STOCK-NO-G6-v1"
    )
    return candidate, artifacts, compiled


def _bars(symbol, snapshots):
    bars = []
    for index, snap in enumerate(snapshots):
        bar = snap.bar
        if bar.instrument != "SYN_" + symbol or snap.tick_size != snapshots[0].tick_size:
            raise ValueError("fixture instrument mismatch")
        row = {"session": index, "volume_lots": bar.volume_lots}
        for field in ("open", "high", "low", "close"):
            count = Fraction(getattr(bar, field)) / Fraction(snap.tick_size)
            if count.denominator != 1:
                raise ValueError("non-integral tick")
            row[field] = count.numerator
        bars.append(row)
    return bars


def interpret(run, code, parameters, load):
    if (
        sha256(code).hexdigest() != run["code_sha256"]
        or sha256(parameters).hexdigest() != run["parameters_sha256"]
    ):
        raise ValueError("invalid frozen inputs")
    candidate, artifacts, compiled = submission(code, parameters)
    binding = artifacts._manifest(run["protocol_id"], candidate)
    if (
        run["candidate_id"] != candidate
        or sha256(binding.encode("ascii")).hexdigest() != run["submission_digest"]
    ):
        raise ValueError("unbound submission")
    symbol, snapshots = load(run)
    replay = replay_strategy(compiled, _bars(symbol, snapshots), ReplayConfig(initial_cash=1000000))
    outcome = (
        "SUPPORTED_ON_FIXTURE"
        if Fraction(replay.summary["net_return"]) > 0
        else "FALSIFIED_ON_FIXTURE"
    )
    evidence = sha256(_encode([run, replay.ledger_digest, outcome])).hexdigest()
    return BlindResult(run["attempt_id"], "COMPLETED", outcome, None, evidence)


def disclose(result):
    """Independent audit retains the attempt, failure category and evidence digest."""
    if type(result) is not BlindResult:
        raise ValueError("typed blind result required")
    checked = parse_blind_result(
        _encode({"schema": 1, **asdict(result)}), expected_attempt_id=result.attempt_id
    )
    return {"status": checked.status, "outcome": checked.outcome}
