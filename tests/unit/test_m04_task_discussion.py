"""Local verification of the bounded multi-agent discussion mechanism (M04-01)."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine

from poc.scheduler.agent_roster import AgentId, WorkType
from poc.scheduler.discussion import (
    DiscussionBlocked,
    DiscussionRejected,
    DiscussionStatus,
    SyntheticDiscussion,
)
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.task_state import Priority

NOW = datetime(2026, 12, 14, 4, 0, tzinfo=UTC)
PARTICIPANTS = frozenset({AgentId.A00, AgentId.A01, AgentId.A02, AgentId.A05})


@pytest.fixture()
def discussion(tmp_path):
    store = SyntheticDiscussion(tmp_path / "discussion.sqlite3")
    yield store
    store.engine.dispose()


def open_session(store, *, max_rounds=3, participants=PARTICIPANTS):
    return store.open_session(
        "Cross-sectional momentum in futures",
        "Decide whether the momentum hypothesis deserves a pre-registered experiment",
        "A conclusion or an explicit retained disagreement is recorded",
        participants,
        max_rounds=max_rounds,
        now=NOW,
    )


def test_open_session_rejects_vague_or_unbounded_requests(discussion):
    with pytest.raises(DiscussionRejected, match="goal"):
        discussion.open_session("topic", "  ", "done", PARTICIPANTS, now=NOW)
    with pytest.raises(DiscussionRejected, match="participant"):
        discussion.open_session("topic here", "goal here", "done here", frozenset(), now=NOW)
    with pytest.raises(DiscussionRejected, match="max rounds"):
        discussion.open_session(
            "topic here", "goal here", "done here", PARTICIPANTS, max_rounds=6, now=NOW
        )
    with pytest.raises(DiscussionRejected, match="timezone"):
        discussion.open_session(
            "topic here", "goal here", "done here", PARTICIPANTS, now=datetime(2026, 12, 14, 4, 0)
        )


def test_only_declared_participants_contribute(discussion):
    session = open_session(discussion)
    with pytest.raises(DiscussionRejected, match="participants"):
        discussion.statement(session["session_id"], AgentId.A07, "risk view", now=NOW)
    with pytest.raises(DiscussionRejected, match="evidence"):
        discussion.statement(
            session["session_id"], AgentId.A01, "momentum works", ("a", "a"), now=NOW
        )
    recorded = discussion.statement(
        session["session_id"],
        AgentId.A01,
        "Momentum works in liquid contracts",
        ("artifact:m05-snapshot-1",),
        now=NOW,
    )
    assert recorded["round"] == 1
    assert len(recorded["signature"]) == 16


def test_round_limit_blocks_further_model_calls(discussion):
    session = open_session(discussion, max_rounds=2)
    sid = session["session_id"]
    discussion.statement(sid, AgentId.A01, "Momentum works", ("artifact:a",), now=NOW)
    discussion.close_round(sid, now=NOW)
    discussion.statement(sid, AgentId.A02, "Momentum works", ("artifact:b",), now=NOW)
    blocked = discussion.close_round(sid, now=NOW)
    assert blocked["status"] is DiscussionStatus.BLOCKED
    assert blocked["block_reason"] == "ROUND_LIMIT"
    with pytest.raises(DiscussionBlocked, match="re-evaluate"):
        discussion.statement(sid, AgentId.A02, "One more idea", ("artifact:c",), now=NOW)


def test_round_without_new_evidence_blocks(discussion):
    session = open_session(discussion, max_rounds=4)
    sid = session["session_id"]
    discussion.statement(sid, AgentId.A01, "Momentum works", ("artifact:a",), now=NOW)
    discussion.close_round(sid, now=NOW)
    discussion.statement(sid, AgentId.A02, "Momentum needs a filter", ("artifact:a",), now=NOW)
    blocked = discussion.close_round(sid, now=NOW)
    assert blocked["block_reason"] == "NO_NEW_EVIDENCE"
    assert blocked["status"] is DiscussionStatus.BLOCKED


def test_repeated_conclusion_blocks(discussion):
    session = open_session(discussion, max_rounds=4)
    sid = session["session_id"]
    discussion.statement(sid, AgentId.A01, "Momentum works", ("artifact:a",), now=NOW)
    discussion.close_round(sid, now=NOW)
    discussion.statement(sid, AgentId.A02, "  momentum   WORKS ", ("artifact:b",), now=NOW)
    blocked = discussion.close_round(sid, now=NOW)
    assert blocked["block_reason"] == "REPEATED_CONCLUSION"


def test_close_round_requires_statements(discussion):
    session = open_session(discussion)
    with pytest.raises(DiscussionRejected, match="without statements"):
        discussion.close_round(session["session_id"], now=NOW)


def test_coordinator_concludes_with_structured_task_and_preserves_dissent(discussion):
    session = open_session(discussion, max_rounds=1)
    sid = session["session_id"]
    audit = discussion.statement(
        sid,
        AgentId.A02,
        "Momentum is not identifiable after costs",
        ("artifact:cost-1",),
        now=NOW,
    )
    discussion.close_round(sid, now=NOW)
    with pytest.raises(DiscussionRejected, match="coordinator"):
        discussion.conclude(sid, coordinator=AgentId.A05, conclusion="Ship it", now=NOW)
    with pytest.raises(DiscussionRejected, match="dissent"):
        discussion.conclude(
            sid,
            coordinator=AgentId.A00,
            conclusion="Needs one experiment",
            dissent=("statement-missing",),
            now=NOW,
        )
    closed = discussion.conclude(
        sid,
        coordinator=AgentId.A00,
        conclusion="Pre-register one experiment with an explicit cost model",
        work_type=WorkType.HYPOTHESIS,
        dissent=(audit["statement_id"],),
        now=NOW,
    )
    assert closed["status"] is DiscussionStatus.CONCLUDED
    assert closed["task"]["work_type"] == "HYPOTHESIS"
    assert closed["task"]["owner_agent_id"] == "A02"
    with pytest.raises(DiscussionRejected, match="already closed"):
        discussion.statement(sid, AgentId.A01, "late comment", ("artifact:z",), now=NOW)
    rows = (
        sqlite3.connect(discussion.database)
        .execute("SELECT work_type,owner_agent_id,dissent FROM m04_discussion_tasks")
        .fetchall()
    )
    assert rows[0][:2] == ("HYPOTHESIS", "A02")
    assert json.loads(rows[0][2]) == [audit["statement_id"]]


def test_blocked_session_survives_restart_and_can_be_concluded(discussion, tmp_path):
    session = open_session(discussion, max_rounds=1)
    sid = session["session_id"]
    discussion.statement(sid, AgentId.A01, "Momentum works", ("artifact:a",), now=NOW)
    discussion.close_round(sid, now=NOW)
    discussion.engine.dispose()
    reopened = SyntheticDiscussion(tmp_path / "discussion.sqlite3")
    try:
        loaded = reopened.load(sid)
        assert loaded["status"] is DiscussionStatus.BLOCKED
        assert len(loaded["statements"]) == 1
        closed = reopened.conclude(
            sid, coordinator=AgentId.A00, conclusion="Retain disagreement and stop here", now=NOW
        )
        assert closed["status"] is DiscussionStatus.CONCLUDED
    finally:
        reopened.engine.dispose()


def test_conclusion_creates_a_journal_task_with_priority(tmp_path):
    database = tmp_path / "discussion.sqlite3"
    journal = SyntheticTaskJournal(create_engine(f"sqlite+pysqlite:///{database}"))
    journal.initialize()
    store = SyntheticDiscussion(database, journal=journal)
    session = open_session(store)
    sid = session["session_id"]
    store.statement(sid, AgentId.A01, "Momentum works", ("artifact:a",), now=NOW)
    closed = store.conclude(
        sid,
        coordinator=AgentId.A00,
        conclusion="Pre-register one experiment",
        work_type=WorkType.BACKTEST,
        now=NOW,
    )
    task_id = closed["task"]["task_id"]
    assert closed["task"]["journal_state"] == "ready"
    assert journal.load(task_id).priority is Priority.ACTIVE_RESEARCH
    store.engine.dispose()


def test_transitions_are_published_as_ordered_events(discussion):
    session = open_session(discussion, max_rounds=1)
    sid = session["session_id"]
    discussion.statement(sid, AgentId.A01, "Momentum works", ("artifact:a",), now=NOW)
    discussion.close_round(sid, now=NOW)
    discussion.conclude(sid, coordinator=AgentId.A00, conclusion="One experiment", now=NOW)
    rows = (
        sqlite3.connect(discussion.database)
        .execute(
            "SELECT aggregate_version,event_type FROM aqs_outbox_events"
            " WHERE aggregate_id=? ORDER BY aggregate_version",
            (f"synthetic-discussion:{sid}",),
        )
        .fetchall()
    )
    assert [event for _, event in rows] == [
        "synthetic.discussion.opened",
        "synthetic.discussion.statement",
        "synthetic.discussion.blocked",
        "synthetic.discussion.concluded",
    ]
    assert [version for version, _ in rows] == [1, 2, 3, 4]
