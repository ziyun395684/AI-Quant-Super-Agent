"""Write digest-verified local experiment results into the local memory store.

This is a local fixture bridge: the A06 fixture reviewer marks the recorded memory
VALID at the attempt's finish time. It is not a production identity provider or a
formal independent review, and keyword search is a local SQLite scan, not a vector
index.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from poc.memory.synthetic_store import (
    MemoryRecord,
    MemoryType,
    MemoryVisibility,
    SyntheticMemoryStore,
)
from poc.research.local_daily_experiment import RESULT_FORMAT
from poc.research.synthetic_experiment_register import (
    OutcomeKind,
    SyntheticExperimentRegister,
)

# ponytail: fixed conservative local confidence; make it configurable only when a
# formal confidence calibration model exists.
LOCAL_CONFIDENCE = 0.5


class ResearchMemoryRejected(ValueError):
    """The experiment register cannot supply a faithful memory record."""


def _key(prefix: str, *parts: str) -> str:
    return prefix + sha256("|".join(parts).encode()).hexdigest()[:12].upper()


def _protocol_digest(protocol) -> str:
    payload = json.dumps(
        [
            protocol.protocol_id,
            protocol.frozen_at.isoformat(timespec="microseconds"),
            protocol.hypothesis_ref,
            protocol.evaluation_ref,
            protocol.strategy_ref,
            protocol.parameters_ref,
            list(protocol.snapshot_ids),
        ],
        separators=(",", ":"),
    )
    return sha256(payload.encode()).hexdigest()


def _percent_text(value: object) -> str:
    if (
        type(value) is not list
        or len(value) != 2
        or any(type(part) is not int for part in value)
        or value[1] == 0
    ):
        raise ResearchMemoryRejected("return fraction is malformed")
    fraction = Fraction(value[0], value[1])
    return f"{float(fraction):.2%} ({fraction.numerator}/{fraction.denominator})"


def _completed_summary(evidence: bytes) -> str:
    try:
        document = json.loads(evidence)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ResearchMemoryRejected("experiment evidence is not JSON") from exc
    if not isinstance(document, list) or len(document) != 7 or document[0] != RESULT_FORMAT:
        raise ResearchMemoryRejected("unsupported experiment evidence format")
    _, dataset_version, config, points, total_fees, total_return, max_drawdown = document
    if (
        type(config) is not list
        or len(config) != 3
        or type(points) is not list
        or not points
        or any(type(point) is not list or len(point) != 8 for point in points)
        or type(dataset_version) is not int
        or type(total_fees) is not int
    ):
        raise ResearchMemoryRejected("experiment evidence fields are malformed")
    return (
        f"本地研究实验完成：数据版本 {dataset_version}，"
        f"收盘价节点 {len(points)}，累计手续费 {total_fees}，"
        f"总收益率 {_percent_text(total_return)}，"
        f"最大回撤 {_percent_text(max_drawdown)}，"
        f"期末权益 {points[-1][7]}。"
    )


def record_local_experiment_memories(
    register_path: Path,
    memory_database: Path,
    protocol_id: str,
    *,
    verify: bool = True,
) -> tuple[MemoryRecord, ...]:
    if type(verify) is not bool:
        raise ResearchMemoryRejected("verify must be a boolean")
    register = SyntheticExperimentRegister(register_path)
    protocol = register.protocol(protocol_id)
    finished = [
        attempt for attempt in register.attempts(protocol_id) if attempt.outcome is not None
    ]
    if not finished:
        raise ResearchMemoryRejected("protocol has no finished attempts to remember")
    source_digest = _protocol_digest(protocol)
    store = SyntheticMemoryStore(memory_database)
    remembered: list[MemoryRecord] = []
    for attempt in finished:
        outcome = attempt.outcome
        if outcome.kind is OutcomeKind.COMPLETED:
            summary = _completed_summary(register.evidence(outcome.detail))
            experiment_digest = outcome.detail
        else:
            summary = f"本地研究实验未完成：结果 {outcome.kind.value}（{outcome.detail}）。"
            reference = json.dumps(
                [protocol.protocol_id, attempt.attempt_id, outcome.kind.value, outcome.detail],
                separators=(",", ":"),
            )
            experiment_digest = sha256(reference.encode()).hexdigest()
        memory_id = _key("MEM-", protocol.protocol_id, attempt.attempt_id)
        record = store.add(
            memory_id,
            MemoryType.EXPERIMENT,
            "A00",
            MemoryVisibility.SHARED,
            f"本地研究实验 {protocol.protocol_id}/{attempt.attempt_id}：{summary}",
            source_digest,
            experiment_digest=experiment_digest,
            created_at=outcome.finished_at,
            confidence=LOCAL_CONFIDENCE,
            event_id=_key("EVT-", memory_id),
        )
        if verify:
            record = store.verify(
                memory_id,
                reviewer_agent="A06",
                verified_at=outcome.finished_at,
                accepted=True,
                event_id=_key("VFY-", memory_id),
            )
        remembered.append(record)
    return tuple(remembered)


def search_local_memories(
    memory_database: Path,
    *,
    query: str,
    actor: str = "A00",
    as_of: datetime | None = None,
    memory_type: MemoryType | None = None,
    limit: int = 50,
) -> tuple[MemoryRecord, ...]:
    return SyntheticMemoryStore(memory_database).search_visible(
        actor=actor,
        as_of=as_of if as_of is not None else datetime.now(UTC),
        query=query,
        memory_type=memory_type,
        limit=limit,
    )


def adopted_memories(archive):
    return tuple(
        key
        for key in (archive["decision"] or {}).get("memory_refs", ())
        if key.startswith("KM") and len(key) == 32
    )


def record_round_memory(memory, archive, source: str, *, parent=None) -> str:
    """Project a committed, replayable round into a pending A09 observation."""
    from datetime import timedelta

    from poc.research.autonomous_mission import replay_frozen_round
    from poc.research.opportunity_search import digest, scope_key

    if archive["scope"] != "LAB_OFFLINE" or digest(archive) != source:
        raise ResearchMemoryRejected("unbound round source")
    if archive["previous_archive_digest"] != (digest(parent) if parent else None):
        raise ResearchMemoryRejected("missing or different parent memory evidence")
    replay_frozen_round(archive, parent=parent)
    ancestors = adopted_memories(parent) if parent else ()
    window = archive["window"]
    result = archive["evaluation"]
    decision = archive["decision"] or {}
    topic = decision.get("selected_ref") or "UNSELECTED"
    reason = archive["reason"]
    consumed = bool(result)
    cause = "INFRASTRUCTURE"
    if (
        archive["terminal_status"] == "BACKTESTED"
        and (archive["disposition"] or {}).get("disposition") == "KEEP"
    ):
        summary = result["summary"]
        net = Fraction(str(summary["net_return"]))
        if not summary["fills"]:
            cause = "NO_FILL"
        elif net <= 0:
            cause = "SIGNAL" if net < 0 else "SAMPLE"
        else:
            cause = "SUCCESS"
    elif reason in {"A09_REJECTED", "RISK_REJECTED", "STRATEGY_REJECTED", "NO_OPPORTUNITY"}:
        # Preserve the replay-verified terminal decision on its private source receipt.
        # ROLE_REJECTED can represent a failed call (including a timeout).
        cause = reason
    elif reason == "BUDGET_EXHAUSTED":
        cause = "BUDGET"
    elif archive["terminal_status"] in ("NO_OP", "CANCELLED"):
        cause = "CANCELLED"

    now = datetime.now(UTC)
    end = datetime.fromisoformat((window["oos"] if consumed else window["train"])[-1])
    return memory.publish(
        source=source,
        kind=MemoryType.EXPERIMENT,
        scope=scope_key(
            archive["pool_ref"], archive["execution_ref"], archive["evaluation_scope_ref"]
        ),
        topic=topic,
        cause=cause,
        start=datetime.fromisoformat(window["train"][0]),
        end=end,
        visible_at=end,
        now=now,
        expires_at=now + timedelta(days=30),
        counterexample="Net loss or no fills in a new window"
        if cause == "SUCCESS"
        else "Evidence in a disjoint window may disagree",
        retest="New unconsumed window with the same execution rules",
        versions=tuple(
            filter(
                None,
                (
                    archive["schema"],
                    archive["hypothesis_key"],
                    (archive["strategy"] or {}).get("artifact_digest"),
                ),
            )
        ),
        consumed_oos=consumed,
        parents=tuple(dict.fromkeys((*ancestors, *adopted_memories(archive)))),
        parent_cutoff=datetime.fromisoformat(window["cutoff"]),
        prior_round=archive["previous_archive_digest"],
    )


def reviewed_context(memory, scope, context, cutoff, max_bytes):
    """Pass one bounded structured lesson per nomination, never the archived text."""
    now = datetime.now(UTC)
    items = []
    for offer in context["opportunities"]:
        for row in memory.search(
            actor="A00", scope=scope, topic=offer["topic_ref"], research_at=cutoff, now=now, limit=1
        ):
            item = {
                k: row[k]
                for k in (
                    "memory_id",
                    "source",
                    "topic",
                    "cause",
                    "counterexample",
                    "retest",
                    "end",
                    "visible_at",
                    "consumed_oos",
                )
            }
            probe = {**context, "reviewed_memory": [*items, item]}
            if len(json.dumps(probe, sort_keys=True, separators=(",", ":")).encode()) <= max_bytes:
                items.append(item)
    if items:
        context["reviewed_memory"] = items
    return tuple(item["memory_id"] for item in items)
