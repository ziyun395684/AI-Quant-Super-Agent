from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from poc.research.local_research_topic import (
    DuplicateResearchHypothesis,
    LocalResearchTopicStore,
    ResearchTopicRejected,
    check_topic_duplicates,
    register_human_topic,
    render_duplicate_check,
    render_research_topics_markdown,
)
from poc.scheduler.task_journal import SyntheticTaskJournal

ROOT = Path(__file__).resolve().parents[2]
CREATED = datetime(2026, 1, 2, tzinfo=UTC)


def _store(tmp_path: Path) -> LocalResearchTopicStore:
    return LocalResearchTopicStore(tmp_path / "topics.sqlite3")


def test_register_persists_and_is_idempotent(tmp_path):
    store = _store(tmp_path)

    record, created = register_human_topic(
        store,
        topic="  本地动量  策略 ",
        symbol="600000",
        timeframe="1D",
        hypothesis="  收盘价突破  阈值后持有  ",
        rationale="  观察趋势持续  ",
        created_at=CREATED,
    )

    assert created is True
    assert record.topic == "本地动量 策略"
    assert record.symbol == "600000"
    assert record.timeframe == "1d"
    assert record.hypothesis == "收盘价突破 阈值后持有"
    assert record.method == "fixed-threshold"
    assert record.source == "human"
    assert record.hypothesis_id.startswith("HYP-")
    assert len(record.hypothesis_id) == 16
    assert record.created_at == CREATED

    again, created_again = register_human_topic(
        store,
        topic="本地动量 策略",
        symbol="600000",
        timeframe="1d",
        hypothesis="收盘价突破 阈值后持有",
        rationale="观察趋势持续",
        created_at=CREATED + timedelta(days=1),
    )
    assert created_again is False
    assert again == record
    assert store.list_topics() == (record,)
    assert store.get(record.hypothesis_id) == record

    normalized, created_normalized = register_human_topic(
        store,
        topic="本地动量策略！",
        symbol="600000",
        timeframe="1d",
        hypothesis="收盘价突破阈值后持有。",
        rationale="观察趋势持续",
        created_at=CREATED,
    )
    assert created_normalized is False
    assert normalized == record


def test_duplicate_hypothesis_rejected_across_topics_and_checkable(tmp_path):
    store = _store(tmp_path)
    first, _ = register_human_topic(
        store,
        topic="本地动量 策略",
        symbol="600000",
        timeframe="1d",
        hypothesis="收盘价突破阈值后持有",
        created_at=CREATED,
    )

    check = check_topic_duplicates(
        store,
        topic="另一个研究课题",
        symbol="600000",
        timeframe="1d",
        hypothesis="收盘价突破阈值后持有！",
    )
    assert check.ok is False
    assert len(check.duplicates) == 1
    assert check.duplicates[0].record.hypothesis_id == first.hypothesis_id
    assert check.duplicates[0].reason == "same_hypothesis"
    assert check.related == ()

    with pytest.raises(DuplicateResearchHypothesis, match=first.hypothesis_id):
        register_human_topic(
            store,
            topic="另一个研究课题",
            symbol="600000",
            timeframe="1d",
            hypothesis="收盘价突破 阈值后持有",
            created_at=CREATED,
        )
    assert len(store.list_topics()) == 1

    other_symbol = check_topic_duplicates(
        store,
        topic="另一个研究课题",
        symbol="000001",
        timeframe="1d",
        hypothesis="收盘价突破阈值后持有",
    )
    assert other_symbol.ok is True
    _, created = register_human_topic(
        store,
        topic="另一个研究课题",
        symbol="000001",
        timeframe="1d",
        hypothesis="收盘价突破阈值后持有",
        created_at=CREATED,
    )
    assert created is True

    other_timeframe = check_topic_duplicates(
        store,
        topic="另一个研究课题",
        symbol="600000",
        timeframe="1w",
        hypothesis="收盘价突破阈值后持有",
    )
    assert other_timeframe.ok is True
    _, created = register_human_topic(
        store,
        topic="另一个研究课题",
        symbol="600000",
        timeframe="1w",
        hypothesis="收盘价突破阈值后持有",
        created_at=CREATED,
    )
    assert created is True
    assert len(store.list_topics()) == 3


def test_related_topic_allows_new_hypothesis_under_same_topic(tmp_path):
    store = _store(tmp_path)
    first, _ = register_human_topic(
        store,
        topic="本地动量 策略",
        symbol="600000",
        timeframe="1d",
        hypothesis="收盘价突破阈值后持有",
        created_at=CREATED,
    )
    check = check_topic_duplicates(
        store,
        topic="本地动量策略",
        symbol="600000",
        timeframe="1d",
        hypothesis="收盘价跌破阈值后空仓",
    )
    assert check.ok is True
    assert check.duplicates == ()
    assert len(check.related) == 1
    assert check.related[0].record.hypothesis_id == first.hypothesis_id
    assert check.related[0].reason == "same_topic"

    second, created = register_human_topic(
        store,
        topic="本地动量策略",
        symbol="600000",
        timeframe="1d",
        hypothesis="收盘价跌破阈值后空仓",
        created_at=CREATED + timedelta(minutes=1),
    )
    assert created is True
    assert second.hypothesis_id != first.hypothesis_id
    assert [record.hypothesis_id for record in store.list_topics()] == [
        first.hypothesis_id,
        second.hypothesis_id,
    ]
    third_check = check_topic_duplicates(
        store,
        topic="本地动量策略",
        symbol="600000",
        timeframe="1d",
        hypothesis="收盘价站上阈值加仓",
    )
    assert len(third_check.related) == 2


@pytest.mark.parametrize(
    "kwargs",
    [
        {"topic": ""},
        {"topic": "x" * 121},
        {"topic": 5},
        {"topic": "topic\x01"},
        {"hypothesis": ""},
        {"hypothesis": "x" * 501},
        {"symbol": "bad symbol!"},
        {"symbol": ""},
        {"timeframe": "1 d"},
        {"timeframe": "x" * 17},
        {"method": "bad method!"},
        {"rationale": 5},
        {"rationale": "x" * 1001},
        {"created_at": datetime(2026, 1, 2)},
        {"created_at": "2026-01-02"},
    ],
)
def test_register_rejects_invalid_fields(tmp_path, kwargs):
    store = _store(tmp_path)
    payload = {
        "topic": "本地动量",
        "symbol": "600000",
        "timeframe": "1d",
        "hypothesis": "收盘价突破阈值后持有",
        "rationale": "",
        "created_at": CREATED,
    }
    payload.update(kwargs)
    with pytest.raises(ResearchTopicRejected):
        register_human_topic(store, **payload)
    assert store.list_topics() == ()


def test_register_rejects_conflicting_payload_for_existing_id(tmp_path):
    store = _store(tmp_path)
    register_human_topic(
        store,
        topic="本地动量",
        symbol="600000",
        hypothesis="收盘价突破阈值后持有",
        rationale="原始理由",
        created_at=CREATED,
    )
    with pytest.raises(ResearchTopicRejected, match="existing research topic differs"):
        register_human_topic(
            store,
            topic="本地动量",
            symbol="600000",
            hypothesis="收盘价突破阈值后持有",
            rationale="不同理由",
            created_at=CREATED,
        )
    with pytest.raises(ResearchTopicRejected):
        LocalResearchTopicStore("not-a-path")  # type: ignore[arg-type]


def test_duplicate_check_validates_inputs_and_render(tmp_path):
    store = _store(tmp_path)
    with pytest.raises(ResearchTopicRejected):
        check_topic_duplicates(
            store,
            topic="",
            symbol="600000",
            timeframe="1d",
            hypothesis="假设",
        )
    with pytest.raises(KeyError):
        store.get("HYP-MISSING")

    empty = render_research_topics_markdown(())
    assert "尚无研究课题" in empty
    record, _ = register_human_topic(
        store,
        topic="本地动量",
        symbol="600000",
        hypothesis="收盘价突破阈值后持有",
        rationale="观察趋势",
        created_at=CREATED,
    )
    text = render_research_topics_markdown(store.list_topics())
    assert record.hypothesis_id in text
    assert "本地动量" in text
    assert "观察趋势" in text
    assert CREATED.isoformat() in text

    check = check_topic_duplicates(
        store,
        topic="另一个课题",
        symbol="600000",
        timeframe="1d",
        hypothesis="收盘价突破阈值后持有",
    )
    rendered = render_duplicate_check(check)
    assert "重复检查：不通过（重复假设 1 条 / 相关课题 0 条）" in rendered
    assert f"重复假设：{record.hypothesis_id}" in rendered
    related_check = check_topic_duplicates(
        store,
        topic="本地动量",
        symbol="600000",
        timeframe="1d",
        hypothesis="另一个假设",
    )
    assert "重复检查：通过（重复假设 0 条 / 相关课题 1 条）" in render_duplicate_check(
        related_check
    )


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [sys.executable, "-X", "utf8", str(ROOT / "scripts" / "run_local_topic.py"), *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def test_cli_register_list_check_and_duplicate(tmp_path):
    database = tmp_path / "topics.sqlite3"
    base = [
        "--database",
        str(database),
        "--topic",
        "本地动量策略",
        "--symbol",
        "600000",
        "--hypothesis",
        "收盘价突破阈值后持有",
        "--rationale",
        "观察趋势",
    ]
    first = _cli(*base)
    assert first.returncode == 0, first.stderr
    assert "已登记研究课题：HYP-" in first.stdout
    assert "课题：本地动量策略；标的：600000" in first.stdout

    second = _cli(*base)
    assert second.returncode == 0, second.stderr
    assert "已存在相同研究课题：HYP-" in second.stdout

    listed = _cli("--database", str(database), "--list")
    assert listed.returncode == 0, listed.stderr
    assert "# 本地研究课题与假设登记" in listed.stdout
    assert "本地动量策略" in listed.stdout
    assert "收盘价突破阈值后持有" in listed.stdout

    check = _cli(
        "--database",
        str(database),
        "--topic",
        "另一个课题",
        "--symbol",
        "600000",
        "--hypothesis",
        "收盘价突破阈值后持有！",
        "--check-only",
    )
    assert check.returncode == 0, check.stderr
    assert "重复检查：不通过（重复假设 1 条 / 相关课题 0 条）" in check.stdout

    duplicate = _cli(
        "--database",
        str(database),
        "--topic",
        "另一个课题",
        "--symbol",
        "600000",
        "--hypothesis",
        "收盘价突破阈值后持有",
    )
    assert duplicate.returncode == 2
    assert "错误：same hypothesis already registered" in duplicate.stderr


def test_cli_list_empty_and_required_arguments(tmp_path):
    database = tmp_path / "empty.sqlite3"
    listed = _cli("--database", str(database), "--list")
    assert listed.returncode == 0, listed.stderr
    assert "尚无研究课题。" in listed.stdout

    missing = _cli("--database", str(database))
    assert missing.returncode == 2
    assert "--topic" in missing.stderr

    invalid = _cli(
        "--database",
        str(database),
        "--topic",
        "本地动量",
        "--symbol",
        "600000",
        "--hypothesis",
        "",
    )
    assert invalid.returncode == 2
    assert "错误：" in invalid.stderr


def test_cli_with_plan_database_updates_plan_idempotently(tmp_path):
    database = tmp_path / "topics.sqlite3"
    plan_database = tmp_path / "tasks" / "journal.sqlite3"
    args = [
        "--database",
        str(database),
        "--topic",
        "本地动量策略",
        "--symbol",
        "600000",
        "--hypothesis",
        "收盘价突破阈值后持有",
        "--plan-database",
        str(plan_database),
        "--now",
        "1000",
    ]
    first = _cli(*args)
    assert first.returncode == 0, first.stderr
    assert "已登记研究课题：HYP-" in first.stdout
    assert "研究计划：本地动量策略" in first.stdout
    assert "任务数：7" in first.stdout
    journal = SyntheticTaskJournal(create_engine(f"sqlite+pysqlite:///{plan_database}"))
    journal.initialize()
    assert len(journal.list_tasks()) == 7

    second = _cli(*args)
    assert second.returncode == 0, second.stderr
    assert "已存在相同研究课题：HYP-" in second.stdout
    assert "任务数：7" in second.stdout
    assert len(journal.list_tasks()) == 7
