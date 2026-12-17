from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from poc.backtest.synthetic_close_accounting import FixedThreshold
from poc.memory.local_research_memory import (
    ResearchMemoryRejected,
    record_local_experiment_memories,
    search_local_memories,
)
from poc.memory.synthetic_store import (
    MemoryRejected,
    MemoryStatus,
    MemoryType,
    MemoryVisibility,
    SyntheticMemoryStore,
)
from poc.research.local_daily_experiment import run_registered_local_experiment
from poc.research.synthetic_experiment_register import (
    AttemptOutcome,
    OutcomeKind,
    StopReason,
    SyntheticExperimentRegister,
)

ROOT = Path(__file__).resolve().parents[2]
HEADER = "日期,股票代码,开盘,收盘,最高,最低,成交量\n"
ROWS = (
    "2021-01-04,600000,7.28,7.30,7.37,7.19,629069\n"
    "2021-01-05,600000,7.28,7.23,7.30,7.19,653438\n"
    "2021-01-06,600000,7.21,7.17,7.22,7.12,912542\n"
    "2021-01-07,600000,7.18,7.12,7.21,7.08,1186876\n"
)
CONFIG = FixedThreshold(initial_cash=1_000_000, threshold_ticks=20, fee_per_change=100)
PROTOCOL = "SYNTH-MEMORY-1"


def _experiment(tmp_path: Path) -> tuple[Path, str]:
    path = tmp_path / "600000.csv"
    path.write_text(HEADER + ROWS, encoding="utf-8")
    register_path = tmp_path / "register.sqlite"
    _, digest = run_registered_local_experiment(
        path,
        register_path=register_path,
        protocol_id=PROTOCOL,
        attempt_id="SYNTH-MEMORY-ATTEMPT-1",
        config=CONFIG,
    )
    assert digest is not None and len(digest) == 64
    return register_path, digest


def test_records_completed_attempt_with_lineage_and_metrics(tmp_path: Path) -> None:
    register_path, digest = _experiment(tmp_path)
    memory_db = tmp_path / "memory.sqlite"
    records = record_local_experiment_memories(register_path, memory_db, PROTOCOL)
    assert len(records) == 1
    record = records[0]
    assert record.memory_id.startswith("MEM-")
    assert record.memory_type is MemoryType.EXPERIMENT
    assert record.owner_agent == "A00"
    assert record.visibility is MemoryVisibility.SHARED
    assert record.status is MemoryStatus.VALID
    assert record.experiment_digest == digest
    assert len(record.source_digest) == 64
    assert "SYNTH-MEMORY-ATTEMPT-1" in record.content
    assert "总收益率" in record.content and "最大回撤" in record.content
    found = search_local_memories(memory_db, query="总收益率", as_of=record.created_at)
    assert found == (record,)


def test_repeated_recording_is_idempotent(tmp_path: Path) -> None:
    register_path, _ = _experiment(tmp_path)
    memory_db = tmp_path / "memory.sqlite"
    first = record_local_experiment_memories(register_path, memory_db, PROTOCOL)
    second = record_local_experiment_memories(register_path, memory_db, PROTOCOL)
    assert first == second
    visible = SyntheticMemoryStore(memory_db).list_visible(actor="A00", as_of=first[0].created_at)
    assert len(visible) == 1


def test_records_failed_attempt_without_metrics_and_skips_unfinished(tmp_path: Path) -> None:
    register_path, _ = _experiment(tmp_path)
    register = SyntheticExperimentRegister(register_path)
    frozen_at = register.protocol(PROTOCOL).frozen_at
    register.claim_start("SYNTH-MEMORY-FAILED", PROTOCOL, started_at=frozen_at)
    register.finish(
        "SYNTH-MEMORY-FAILED",
        AttemptOutcome(
            frozen_at + timedelta(minutes=1), OutcomeKind.FAILED, StopReason.INVALID_INPUT
        ),
    )
    register.claim_start("SYNTH-MEMORY-OPEN", PROTOCOL, started_at=frozen_at + timedelta(minutes=2))
    records = record_local_experiment_memories(register_path, tmp_path / "memory.sqlite", PROTOCOL)
    assert len(records) == 2
    failed = [record for record in records if "SYNTH-MEMORY-FAILED" in record.content]
    assert len(failed) == 1
    assert "FAILED" in failed[0].content and "INVALID_INPUT" in failed[0].content
    assert "总收益率" not in failed[0].content
    assert len(failed[0].experiment_digest or "") == 64
    assert all("SYNTH-MEMORY-OPEN" not in record.content for record in records)


def test_unverified_memory_is_not_searchable(tmp_path: Path) -> None:
    register_path, _ = _experiment(tmp_path)
    memory_db = tmp_path / "memory.sqlite"
    records = record_local_experiment_memories(register_path, memory_db, PROTOCOL, verify=False)
    assert records[0].status is MemoryStatus.PENDING
    assert (
        search_local_memories(
            memory_db, query="本地研究实验", as_of=datetime(2030, 1, 1, tzinfo=UTC)
        )
        == ()
    )
    with pytest.raises(ResearchMemoryRejected):
        record_local_experiment_memories(register_path, memory_db, PROTOCOL, verify="yes")


def test_search_respects_visibility_time_invalidation_and_input_rules(tmp_path: Path) -> None:
    register_path, _ = _experiment(tmp_path)
    memory_db = tmp_path / "memory.sqlite"
    record = record_local_experiment_memories(register_path, memory_db, PROTOCOL)[0]
    created = record.created_at
    store = SyntheticMemoryStore(memory_db)
    assert (
        search_local_memories(
            memory_db, query="本地研究实验", as_of=created - timedelta(microseconds=1)
        )
        == ()
    )
    assert search_local_memories(memory_db, query="synth-memory-1", as_of=created) == (record,)
    store.add(
        "PRIV-1",
        MemoryType.WORK,
        "A01",
        MemoryVisibility.PRIVATE,
        "私密总收益率",
        "0" * 64,
        experiment_digest=None,
        created_at=created,
        confidence=0.5,
        event_id="EVT-PRIV-1",
    )
    store.verify(
        "PRIV-1",
        reviewer_agent="A06",
        verified_at=created,
        accepted=True,
        event_id="VFY-PRIV-1",
    )
    assert all(
        item.memory_id != "PRIV-1"
        for item in search_local_memories(memory_db, query="总收益率", actor="A00", as_of=created)
    )
    assert any(
        item.memory_id == "PRIV-1"
        for item in search_local_memories(memory_db, query="总收益率", actor="A01", as_of=created)
    )
    store.invalidate(
        record.memory_id,
        reason_digest="a" * 64,
        at=created + timedelta(microseconds=2),
        event_id="EVT-INV-1",
    )
    assert search_local_memories(
        memory_db, query="总收益率", as_of=created + timedelta(microseconds=1)
    ) == (record,)
    assert (
        search_local_memories(
            memory_db, query="总收益率", as_of=created + timedelta(microseconds=3)
        )
        == ()
    )
    for kwargs in (
        {"query": "  "},
        {"query": "x" * 201},
        {"query": "x", "limit": 0},
        {"query": "x", "limit": True},
        {"query": "x", "memory_type": "EXPERIMENT"},
    ):
        with pytest.raises(MemoryRejected):
            store.search_visible(actor="A00", as_of=created, **kwargs)


def test_cli_remembers_and_searches(tmp_path: Path) -> None:
    register_path, digest = _experiment(tmp_path)
    assert len(digest) == 64
    memory_db = tmp_path / "memory.sqlite"
    env = os.environ | {"PYTHONIOENCODING": "utf-8"}
    remembered = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "run_local_memory.py"),
            "remember",
            "--register",
            str(register_path),
            "--protocol-id",
            PROTOCOL,
            "--database",
            str(memory_db),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )
    assert remembered.returncode == 0, remembered.stderr
    assert "记忆记录数：1" in remembered.stdout and "VALID" in remembered.stdout
    searched = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "run_local_memory.py"),
            "search",
            "--database",
            str(memory_db),
            "--query",
            "总收益率",
            "--as-of",
            "2030-01-01T00:00:00Z",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )
    assert searched.returncode == 0, searched.stderr
    assert "MEM-" in searched.stdout and "总收益率" in searched.stdout
    missing = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "run_local_memory.py"),
            "search",
            "--database",
            str(memory_db),
            "--query",
            "不存在的关键词",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )
    assert missing.returncode == 0 and "无匹配记忆" in missing.stdout
    bad = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "run_local_memory.py"),
            "search",
            "--database",
            str(memory_db),
            "--query",
            "",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )
    assert bad.returncode == 2
