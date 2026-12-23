"""Isolated negative control for the offline stock CLI, never a production executor."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

from poc.assets.synthetic_registry import SyntheticAssetRegistry
from poc.audit.synthetic_review import SyntheticReviewLedger
from poc.memory.synthetic_store import MemoryType, ReviewedMemory
from poc.research.lab_strategy import encode
from poc.research.synthetic_experiment_register import (
    AttemptOutcome,
    OutcomeKind,
    StopReason,
    SyntheticExperimentRegister,
)
from poc.research.synthetic_invalidation_bridge import ResearchQueue


def seed_veto(service, spec, scope):
    """Create genuine prior dependents, then register a failed attempt missing from the archive."""
    if spec.limits.rounds != 1 or spec.model_source != "MOCK" or spec.data_kind != "SYNTHETIC":
        raise ValueError("isolated one-round MOCK required")
    source = Path(scope.journal.engine.url.database)
    (entry,) = service.run(spec)["archives"]
    archive = entry["archive"]
    register = SyntheticExperimentRegister(source)
    parent = register.protocol(archive["protocol_id"])
    now = datetime.now(UTC)
    db = scope.memory_database
    reviews = SyntheticReviewLedger(source.with_name("stock-audit.db"), research_database=db)
    registry = SyntheticAssetRegistry(db, reviews)
    ledger = register.evidence(archive["attempts"][0]["evidence_digest"])
    registry.register(
        "SYNTH-PREVIOUS",
        entry["digest"],
        json.loads(ledger)["code_digest"],
        event_id="SYNTH-REG",
        now=now,
    )
    memory = ReviewedMemory(db)
    days = service._windows(spec, scope, 0)[0][1]
    start, end = days[0], days[-1]
    key = memory.publish(
        source=entry["digest"],
        kind=MemoryType.EXPERIMENT,
        scope="STOCK",
        topic="PRICE",
        cause="COST",
        start=start,
        end=end,
        visible_at=end,
        now=now,
        expires_at=now + timedelta(days=1),
        counterexample="SMALL_FEE",
        retest="FRESH_WINDOW",
        versions=("DATA_V1", "STRATEGY_V1"),
        consumed_oos=True,
    )
    memory.approve(key, now=now)
    queue = ResearchQueue(db, memory)
    for name in ("pending", "claimed"):
        queue.enqueue(
            task_id=name,
            candidate_id="candidate-" + name,
            memory_ids=(key,),
            scope="STOCK",
            research_at=end + timedelta(days=1),
            now=now,
        )
    queue.claim("claimed", now=now)
    raw = encode({"parent": parent.protocol_id, "kind": "OMITTED-LOSS"})
    child = replace(
        parent, protocol_id="SYNTH-OMITTED-LOSS", parameters_ref=sha256(raw).hexdigest()
    )
    fence = scope.control.snapshot().fencing_token
    with scope.journal.engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        scope.control.assert_allowed(conn, fence)
        register.freeze_ohlcv(
            child, parameters=raw, store=scope.store, connection=conn.connection.driver_connection
        )
    register.start("SYNTH-FAILED-CHILD", child.protocol_id, started_at=now)
    register.finish(
        "SYNTH-FAILED-CHILD", AttemptOutcome(now, OutcomeKind.FAILED, StopReason.INVALID_INPUT)
    )
