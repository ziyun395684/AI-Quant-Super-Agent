"""Local console gateway: real counts from the research register and invalidation WS."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from poc.audit.synthetic_review import ReviewDecision, ReviewRecord, SyntheticReviewLedger
from poc.backtest.synthetic_close_accounting import FixedThreshold
from poc.budget.ledger import BudgetLedger
from poc.dashboard.overview_service import create_app
from poc.data.synthetic_pit import (
    CloseRevision,
    PointKey,
    SnapshotPoint,
    SyntheticBatch,
    SyntheticSnapshot,
)
from poc.data.synthetic_snapshot_store import SyntheticSnapshotStore
from poc.memory.synthetic_store import MemoryType, MemoryVisibility, SyntheticMemoryStore
from poc.replay.synthetic_ledger import SyntheticAccountLedger
from poc.research.local_daily_experiment import run_registered_local_experiment
from poc.research.synthetic_experiment_register import (
    AttemptOutcome,
    OutcomeKind,
    StopReason,
    SyntheticExperimentRegister,
)
from poc.security.control import metadata as safety_metadata

HEADER = "日期,股票代码,开盘,收盘,最高,最低,成交量\n"
ROWS = "".join(
    f"2026-01-{day:02d},600000,{close},{close},{close},{close},1000\n"
    for day, close in enumerate(("6.60", "6.80", "7.00", "7.20"), start=5)
)
CONFIG = FixedThreshold(initial_cash=1_000_000, threshold_ticks=700, fee_per_change=100)


def _csv(tmp_path: Path) -> Path:
    path = tmp_path / "600000.csv"
    path.write_text(HEADER + ROWS, encoding="utf-8")
    return path


def _register(tmp_path: Path) -> tuple[Path, Path]:
    path = _csv(tmp_path)
    database = tmp_path / "research.sqlite"
    run_registered_local_experiment(
        path,
        register_path=database,
        protocol_id="SYNTH-LOCAL-PROTOCOL",
        attempt_id="SYNTH-LOCAL-ATTEMPT",
        config=CONFIG,
    )
    return database, tmp_path


def test_overview_reports_real_persisted_counts_and_empty_state(tmp_path):
    missing = tmp_path / "missing.sqlite"
    with TestClient(create_app(missing)) as client:
        assert client.get("/api/v1/dashboard/overview").json() == {
            "revision": 0,
            "researchProjects": 0,
            "activeExperiments": 0,
        }
    assert not missing.exists()

    database, _ = _register(tmp_path)
    register = SyntheticExperimentRegister(database)
    register.start("SYNTH-ATTEMPT-OPEN", "SYNTH-LOCAL-PROTOCOL", started_at=datetime.now(UTC))
    with TestClient(create_app(database)) as client:
        body = client.get("/api/v1/dashboard/overview").json()
    assert body["researchProjects"] == 1
    assert body["activeExperiments"] == 1
    assert body["revision"] > 0


def test_overview_revision_advances_when_an_attempt_finishes(tmp_path):
    database, _ = _register(tmp_path)
    register = SyntheticExperimentRegister(database)
    started = datetime.now(UTC)
    register.start("SYNTH-ATTEMPT-OPEN", "SYNTH-LOCAL-PROTOCOL", started_at=started)
    with TestClient(create_app(database)) as client:
        first = client.get("/api/v1/dashboard/overview").json()
        assert first["activeExperiments"] == 1
        register.finish(
            "SYNTH-ATTEMPT-OPEN",
            AttemptOutcome(
                finished_at=datetime.now(UTC),
                kind=OutcomeKind.FAILED,
                detail=StopReason.INVALID_INPUT,
            ),
        )
        second = client.get("/api/v1/dashboard/overview").json()
    assert second["activeExperiments"] == 0
    assert second["revision"] > first["revision"]


def test_invalidation_websocket_pushes_changed_revision(tmp_path):
    database, _ = _register(tmp_path)
    with (
        TestClient(create_app(database, poll_seconds=0.02)) as client,
        client.websocket_connect("/api/v1/dashboard/events") as socket,
    ):
        ready = socket.receive_json()
        assert ready["type"] == "overview.invalidated"
        assert ready["revision"] > 0
        SyntheticExperimentRegister(database).start(
            "SYNTH-ATTEMPT-OPEN",
            "SYNTH-LOCAL-PROTOCOL",
            started_at=datetime.now(UTC),
        )
        changed = socket.receive_json()
    assert changed["type"] == "overview.invalidated"
    assert changed["revision"] > ready["revision"]


def test_research_endpoint_lists_persisted_protocols_and_attempts(tmp_path):
    missing = tmp_path / "missing.sqlite"
    with TestClient(create_app(missing)) as client:
        assert client.get("/api/v1/dashboard/research").json() == {"revision": 0, "protocols": []}
    assert not missing.exists()

    database, _ = _register(tmp_path)
    register = SyntheticExperimentRegister(database)
    register.start("SYNTH-ATTEMPT-OPEN", "SYNTH-LOCAL-PROTOCOL", started_at=datetime.now(UTC))
    with TestClient(create_app(database)) as client:
        body = client.get("/api/v1/dashboard/research").json()
    assert body["revision"] > 0
    assert [item["protocolId"] for item in body["protocols"]] == ["SYNTH-LOCAL-PROTOCOL"]
    attempts = body["protocols"][0]["attempts"]
    assert [item["attemptId"] for item in attempts] == ["SYNTH-LOCAL-ATTEMPT", "SYNTH-ATTEMPT-OPEN"]
    assert attempts[0]["outcome"] in {"COMPLETED", "FAILED", "CANCELLED"}
    assert attempts[1]["outcome"] is None
    assert attempts[0]["startedAt"] < attempts[1]["startedAt"]


def test_memory_endpoint_lists_only_verified_shared_memories(tmp_path):
    missing = tmp_path / "memory-missing.sqlite"
    with TestClient(create_app(missing)) as client:
        assert client.get("/api/v1/dashboard/memory").json() == {"revision": 0, "memories": []}
    assert not missing.exists()

    database = tmp_path / "memory.sqlite"
    store = SyntheticMemoryStore(database)
    now = datetime.now(UTC)
    for memory_id, visibility, event_id in (
        ("MEM-1", MemoryVisibility.SHARED, "EVT-1"),
        ("MEM-2", MemoryVisibility.PRIVATE, "EVT-2"),
    ):
        store.add(
            memory_id,
            MemoryType.WORK,
            "A01",
            visibility,
            f"{memory_id} 内容",
            "a" * 64,
            experiment_digest=None,
            created_at=now,
            confidence=0.8,
            event_id=event_id,
        )
    with TestClient(create_app(database)) as client:
        assert client.get("/api/v1/dashboard/memory").json()["memories"] == []

    store.verify("MEM-1", reviewer_agent="A06", verified_at=now, accepted=True, event_id="EVT-3")
    store.verify("MEM-2", reviewer_agent="A06", verified_at=now, accepted=True, event_id="EVT-4")
    with TestClient(create_app(database)) as client:
        body = client.get("/api/v1/dashboard/memory").json()
    assert [item["memoryId"] for item in body["memories"]] == ["MEM-1"]
    assert body["memories"][0]["memoryType"] == "WORK"
    assert body["memories"][0]["status"] == "VALID"


def test_data_endpoint_lists_frozen_snapshots_and_rejects_corruption(tmp_path):
    missing = tmp_path / "data-missing.sqlite"
    with TestClient(create_app(missing)) as client:
        assert client.get("/api/v1/dashboard/data").json() == {"revision": 0, "snapshots": []}
    assert not missing.exists()

    database = tmp_path / "data.sqlite"
    base = datetime(2026, 1, 5, 7, 0, tzinfo=UTC)
    row = CloseRevision(
        PointKey("SYNTH-A", base + timedelta(minutes=1)),
        base + timedelta(minutes=1),
        base + timedelta(minutes=1),
        100,
    )
    batch = SyntheticBatch((row,))
    snapshot = SyntheticSnapshot(
        1, base + timedelta(minutes=2), (SnapshotPoint(row, batch.batch_id),)
    )
    snapshot_id = SyntheticSnapshotStore(database).save(snapshot)
    with TestClient(create_app(database)) as client:
        body = client.get("/api/v1/dashboard/data").json()
    assert body["snapshots"] == [
        {
            "snapshotId": snapshot_id,
            "datasetVersion": 1,
            "asOf": (base + timedelta(minutes=2)).isoformat(timespec="microseconds"),
            "pointCount": 1,
        }
    ]

    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE synthetic_snapshots SET manifest = ? WHERE id = ?", (b"corrupted", snapshot_id)
        )
    with TestClient(create_app(database)) as client:
        response = client.get("/api/v1/dashboard/data")
    assert response.status_code == 503


def test_assets_endpoint_lists_persisted_asset_states(tmp_path):
    missing = tmp_path / "assets-missing.sqlite"
    with TestClient(create_app(missing)) as client:
        assert client.get("/api/v1/dashboard/assets").json() == {"revision": 0, "assets": []}
    assert not missing.exists()

    database = tmp_path / "assets.sqlite"
    with sqlite3.connect(database) as conn:
        conn.execute(
            "CREATE TABLE synthetic_assets (asset_id TEXT PRIMARY KEY, candidate_digest TEXT NOT NULL, "
            "code_digest TEXT NOT NULL, state TEXT NOT NULL, review_id TEXT, review_digest TEXT, "
            "invalidation_reason TEXT, updated_at TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO synthetic_assets VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "SYNTH-ASSET-1",
                "a" * 64,
                "b" * 64,
                "SYNTHETIC_REVIEWED",
                "SYNTH-REVIEW-1",
                "c" * 64,
                None,
                "2026-01-05T00:00:00+00:00",
            ),
        )
    with TestClient(create_app(database)) as client:
        body = client.get("/api/v1/dashboard/assets").json()
    assert body["assets"] == [
        {
            "assetId": "SYNTH-ASSET-1",
            "state": "SYNTHETIC_REVIEWED",
            "candidateDigest": "a" * 64,
            "codeDigest": "b" * 64,
            "reviewId": "SYNTH-REVIEW-1",
            "updatedAt": "2026-01-05T00:00:00+00:00",
        }
    ]


def test_audit_endpoint_lists_chained_reviews_and_rejects_broken_chain(tmp_path):
    missing = tmp_path / "audit-missing.sqlite"
    with TestClient(create_app(missing)) as client:
        assert client.get("/api/v1/dashboard/audit").json() == {"revision": 0, "reviews": []}
    assert not missing.exists()

    database = tmp_path / "audit.sqlite"
    ledger = SyntheticReviewLedger(database)
    now = datetime(2026, 1, 5, tzinfo=UTC)
    ledger.append(
        ReviewRecord(
            review_id="SYNTH-REVIEW-1",
            candidate_id="SYNTH-CANDIDATE-1",
            reviewer_id="SYNTH-AUDITOR-1",
            submission_digest="a" * 64,
            evidence_digest="b" * 64,
            decision=ReviewDecision.PASS,
            hard_failures=(),
            reason_code="SYNTHETIC_PASS",
            created_at=now,
        )
    )
    with TestClient(create_app(database)) as client:
        body = client.get("/api/v1/dashboard/audit").json()
    assert body["reviews"] == [
        {
            "reviewId": "SYNTH-REVIEW-1",
            "candidateId": "SYNTH-CANDIDATE-1",
            "reviewerId": "SYNTH-AUDITOR-1",
            "decision": "PASS",
            "hardFailures": [],
            "reasonCode": "SYNTHETIC_PASS",
            "createdAt": "2026-01-05T00:00:00.000000+00:00",
        }
    ]

    with sqlite3.connect(database) as conn:
        conn.execute("DELETE FROM synthetic_review_chain")
    with TestClient(create_app(database)) as client:
        response = client.get("/api/v1/dashboard/audit")
    assert response.status_code == 200
    assert response.json()["reviews"] == []

    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO synthetic_review_chain (review_id, previous_hash, entry_hash) "
            "VALUES (?, ?, ?)",
            ("SYNTH-REVIEW-1", "f" * 64, "e" * 64),
        )
    with TestClient(create_app(database)) as client:
        assert client.get("/api/v1/dashboard/audit").status_code == 503


def test_replay_endpoint_lists_accounts_and_fills_and_rejects_corruption(tmp_path):
    missing = tmp_path / "replay-missing.sqlite"
    with TestClient(create_app(missing)) as client:
        assert client.get("/api/v1/dashboard/replay").json() == {"revision": 0, "accounts": []}
    assert not missing.exists()

    database = tmp_path / "replay.sqlite"
    SyntheticAccountLedger(database).create_account("SYNTH-ACC-1", "10000")
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO synthetic_fills (fill_id, account_id, payload) VALUES (?, ?, ?)",
            ("SYNTH-FILL-1", "SYNTH-ACC-1", "{}"),
        )
        conn.execute(
            "INSERT INTO synthetic_ledger_entries (fill_id, account_id, instrument, side, "
            "quantity, price, fee, cash_delta, realized_delta) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("SYNTH-FILL-1", "SYNTH-ACC-1", "SYN_A", "BUY", 2, "10", "0.02", "-20.02", "0"),
        )
    with TestClient(create_app(database)) as client:
        body = client.get("/api/v1/dashboard/replay").json()
    assert body["accounts"] == [
        {
            "accountId": "SYNTH-ACC-1",
            "initialCash": "10000.00000000",
            "cash": "10000.00000000",
            "realizedPnl": "0.00000000",
            "fills": [
                {
                    "fillId": "SYNTH-FILL-1",
                    "instrument": "SYN_A",
                    "side": "BUY",
                    "quantity": 2,
                    "price": "10",
                    "fee": "0.02",
                }
            ],
        }
    ]

    with sqlite3.connect(database) as conn:
        conn.execute("UPDATE synthetic_accounts SET cash = 'not-a-number'")
    with TestClient(create_app(database)) as client:
        assert client.get("/api/v1/dashboard/replay").status_code == 503


def test_dashboard_resources_reads_budget_accounts_and_circuits(tmp_path):
    missing = tmp_path / "missing.sqlite"
    with TestClient(create_app(missing)) as client:
        assert client.get("/api/v1/dashboard/resources").json() == {
            "revision": 0,
            "accounts": [],
            "circuits": [],
        }
    assert not missing.exists()

    database = tmp_path / "budget.sqlite"
    BudgetLedger(create_engine(f"sqlite+pysqlite:///{database}")).initialize()
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO aqs_budget_accounts (tier, scope_key, limit_cents, spent_cents, "
            "reserved_cents, version) VALUES (?, ?, ?, ?, ?, ?)",
            ("task", "TASK-1", 500, 120, 30, 2),
        )
        conn.execute(
            "INSERT INTO aqs_budget_circuits (tier, scope_key, opened_at) VALUES (?, ?, ?)",
            ("project", "PROJ-1", "2026-01-05 00:00:00"),
        )
    with TestClient(create_app(database)) as client:
        body = client.get("/api/v1/dashboard/resources").json()
    assert body["accounts"] == [
        {
            "tier": "task",
            "scopeKey": "TASK-1",
            "limitCents": 500,
            "spentCents": 120,
            "reservedCents": 30,
            "version": 2,
        }
    ]
    assert body["circuits"] == [
        {"tier": "project", "scopeKey": "PROJ-1", "openedAt": "2026-01-05 00:00:00"}
    ]

    with sqlite3.connect(database) as conn:
        conn.execute("UPDATE aqs_budget_accounts SET spent_cents = 'not-a-number'")
    with TestClient(create_app(database)) as client:
        assert client.get("/api/v1/dashboard/resources").status_code == 503


def test_dashboard_safety_reads_control_state_mode_and_audits(tmp_path):
    missing = tmp_path / "missing.sqlite"
    with TestClient(create_app(missing)) as client:
        assert client.get("/api/v1/dashboard/safety").json() == {
            "revision": 0,
            "state": None,
            "mode": None,
            "audits": [],
        }
    assert not missing.exists()

    database = tmp_path / "control.sqlite"
    safety_metadata.create_all(create_engine(f"sqlite+pysqlite:///{database}"))
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO safety_control_state (singleton_id, status, fencing_token, updated_at, "
            "actor, reason) VALUES (?, ?, ?, ?, ?, ?)",
            ("global", "STOPPED", 3, "2026-01-05 00:00:00", "operator-1", "manual stop"),
        )
        conn.execute(
            "INSERT INTO safety_operation_mode (singleton_id, mode, scope, revision, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            ("global", "GUIDED", "global", 2, "2026-01-05 00:00:00"),
        )
        conn.execute(
            "INSERT INTO safety_control_audit (audit_id, operation, fencing_token, created_at, "
            "actor, reason) VALUES (?, ?, ?, ?, ?, ?)",
            ("AUDIT-1", "STOP", 3, "2026-01-05 00:00:00", "operator-1", "manual stop"),
        )
    with TestClient(create_app(database)) as client:
        body = client.get("/api/v1/dashboard/safety").json()
    assert body["state"] == {
        "status": "STOPPED",
        "fencingToken": 3,
        "updatedAt": "2026-01-05 00:00:00",
        "actor": "operator-1",
        "reason": "manual stop",
    }
    assert body["mode"] == {
        "mode": "GUIDED",
        "scope": "global",
        "revision": 2,
        "updatedAt": "2026-01-05 00:00:00",
    }
    assert body["audits"] == [
        {
            "auditId": "AUDIT-1",
            "operation": "STOP",
            "fencingToken": 3,
            "actor": "operator-1",
            "reason": "manual stop",
            "createdAt": "2026-01-05 00:00:00",
        }
    ]

    with sqlite3.connect(database) as conn:
        conn.execute("UPDATE safety_control_state SET status = 'BROKEN'")
    with TestClient(create_app(database)) as client:
        assert client.get("/api/v1/dashboard/safety").status_code == 503


def test_dashboard_evaluation_ranks_completed_experiments_by_total_return(tmp_path):
    missing = tmp_path / "missing.sqlite"
    with TestClient(create_app(missing)) as client:
        assert client.get("/api/v1/dashboard/evaluation").json() == {
            "revision": 0,
            "evaluations": [],
        }
    assert not missing.exists()

    database, _ = _register(tmp_path)
    with TestClient(create_app(database)) as client:
        body = client.get("/api/v1/dashboard/evaluation").json()
    assert body["revision"] > 0
    assert len(body["evaluations"]) == 1
    item = body["evaluations"][0]
    assert item["rank"] == 1
    assert item["protocolId"] == "SYNTH-LOCAL-PROTOCOL"
    assert item["attemptId"] == "SYNTH-LOCAL-ATTEMPT"
    assert len(item["evidenceDigest"]) == 64
    assert item["datasetVersion"] == 1
    assert isinstance(item["totalReturn"], float)
    assert isinstance(item["maxDrawdown"], float)
    assert item["totalFees"] >= 0
    assert item["pointCount"] == 4
    assert item["start"] < item["end"]

    with sqlite3.connect(database) as conn:
        conn.execute("UPDATE synthetic_experiment_evidence SET payload = ?", (b"[]",))
    with TestClient(create_app(database)) as client:
        assert client.get("/api/v1/dashboard/evaluation").status_code == 503


def test_console_serves_chat_api_and_built_dist_from_one_origin(tmp_path):
    database, _ = _register(tmp_path)
    chat_database = tmp_path / "chat.sqlite3"
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>console fixture</html>", encoding="utf-8")

    app = create_app(database, chat_database=chat_database, dist=dist)
    with TestClient(app) as client:
        room = client.get("/api/chat/room")
        assert room.status_code == 200
        assert room.json()["room_id"] == "QUANT-PUBLIC"
        posted = client.post("/api/chat/messages", json={"content": "本地控制台"})
        assert posted.status_code == 200
        assert posted.json()["sender_id"] == "HUMAN-LOCAL"
        page = client.get("/")
        assert page.status_code == 200
        assert "console fixture" in page.text


def test_center_invalidation_pushes_safety_digest_changes(tmp_path):
    database = tmp_path / "control.sqlite"
    safety_metadata.create_all(create_engine(f"sqlite+pysqlite:///{database}"))
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO safety_control_state (singleton_id, status, fencing_token, updated_at, "
            "actor, reason) VALUES (?, ?, ?, ?, ?, ?)",
            ("global", "STOPPED", 3, "2026-01-05 00:00:00", "operator-1", "manual stop"),
        )
    with (
        TestClient(create_app(database, poll_seconds=0.02)) as client,
        client.websocket_connect("/api/v1/dashboard/events") as socket,
    ):
        ready = socket.receive_json()
        assert ready == {"type": "overview.invalidated", "revision": 0}
        with sqlite3.connect(database) as conn:
            conn.execute("UPDATE safety_control_state SET status = 'RUNNING', fencing_token = 4")
        changed = socket.receive_json()
        assert changed["type"] == "center.invalidated"
        assert changed["center"] == "safety"
        assert len(changed["digest"]) == 64
        with sqlite3.connect(database) as conn:
            conn.execute("UPDATE safety_control_state SET status = 'BROKEN'")
        broken = socket.receive_json()
    assert broken["type"] == "center.invalidated"
    assert broken["center"] == "safety"
    assert broken["digest"] != changed["digest"]


def test_center_invalidation_pushes_memory_digest_after_verify(tmp_path):
    database = tmp_path / "memory.sqlite"
    store = SyntheticMemoryStore(database)
    now = datetime.now(UTC)
    store.add(
        "MEM-1",
        MemoryType.WORK,
        "A01",
        MemoryVisibility.SHARED,
        "待审核共享记忆",
        "a" * 64,
        experiment_digest=None,
        created_at=now,
        confidence=0.8,
        event_id="EVT-1",
    )
    with (
        TestClient(create_app(database, poll_seconds=0.02)) as client,
        client.websocket_connect("/api/v1/dashboard/events") as socket,
    ):
        ready = socket.receive_json()
        assert ready["type"] == "overview.invalidated"
        store.verify(
            "MEM-1", reviewer_agent="A06", verified_at=now, accepted=True, event_id="EVT-2"
        )
        changed = socket.receive_json()
    assert changed["type"] == "center.invalidated"
    assert changed["center"] == "memory"
    assert len(changed["digest"]) == 64


_MISSIONS = "/api/v1/research/missions"
_ORIGIN = "http://127.0.0.1:8766"


def _client(root, *, access="operator", initialize=False, mode="AUTONOMOUS"):
    from scripts.run_mission_console import application

    return TestClient(
        application(root, access=access, initialize=initialize, mode=mode),
        base_url=_ORIGIN,
        client=("127.0.0.1", 51000),
    )


def _click(client, detail, action, **updates):
    return client.post(
        f"{_MISSIONS}/{detail['id']}/actions",
        headers={"Origin": _ORIGIN},
        json={"action": action, "version": detail["version"], "mode": detail["mode"]} | updates,
    )


def test_v33_t34_same_mission_and_background(tmp_path):
    import json
    import subprocess
    import sys

    root = tmp_path / "alone"
    args = [sys.executable, "-B", "-m", "scripts.run_mission_console", "--workspace", str(root)]
    with _client(root, initialize=True) as ui:
        assert ui.get(_MISSIONS).json()["missions"][0]["id"] == "alpha"
        first = ui.get(_MISSIONS + "/alpha").json()
        assert first["state"] == "WAITING" and not first["evidence"]
        assert first["run"] == "MOCK" and first["market"] == "SYNTHETIC"
        assert _click(ui, first, "START").status_code == 200
        assert _click(ui, first, "START").status_code == 409
    subprocess.run(args + ["worker", "--ticks", "2"], check=True, timeout=90)
    report = json.loads(
        subprocess.check_output(args + ["status", "--mission", "alpha"], timeout=30)
    )
    with _client(root) as reopened:
        current = reopened.get(_MISSIONS + "/alpha").json()
        for field in ("version", "state", "rounds", "budget", "evidence", "events", "decision"):
            assert report[field] == current[field]
        one, two = current["evidence"]
        assert one["digest"] == two["previous"] and one["digest"] != two["digest"]
        assert one["attempt"] and one["hypothesis"] and one["source"]
        assert current["rounds"] == 2 and current["budget"]["requests"] > 0
        assert current["budget"]["cost"] == 0
        assert current["qualification"] == "INELIGIBLE" and current["value"] == "UNPROVEN"
        assert current["mechanism"] == "ARCHIVED" and current["run"] == "MOCK"
        assert len(current["events"]) == len({e["id"] for e in current["events"]})
        assert _click(reopened, first, "STOP").status_code == 409
        assert reopened.get(_MISSIONS + "/alpha").json()["control"]["status"] == "RUNNING"


def test_v33_t34_permissions_missing_feed_and_stop(tmp_path):
    import subprocess
    import sys

    root = tmp_path / "private"
    with _client(root, initialize=True) as admin, _client(root, access="viewer") as viewer:
        info = viewer.get(_MISSIONS + "/alpha").json()
        assert not info["actions"]
        assert _click(viewer, info, "START").status_code == 403
        assert _click(viewer, info, "STOP").status_code == 403
        assert _click(admin, info, "START", role="human_admin").status_code == 422
        assert admin.post(_MISSIONS + "/alpha/actions", json={}).status_code == 403
        assert admin.get(_MISSIONS + "/missing").status_code == 404
        assert admin.get(_MISSIONS + "/alpha", headers={"Host": "other.test"}).status_code == 403
        with _client(root, access="denied") as denied:
            assert denied.get(_MISSIONS).status_code == 403
        assert _click(admin, info, "PAUSE").status_code == 200
        paused = admin.get(_MISSIONS + "/alpha").json()
        assert paused["state"] == "PAUSED"
        assert _click(admin, paused, "START").status_code == 409
        assert _click(admin, paused, "RESUME").status_code == 200
        path = next((root / "alpha/data").glob("*.csv"))
        path.rename(path.with_suffix(".absent"))
        broken = admin.get(_MISSIONS + "/alpha").json()
        assert broken["data"] == "SOURCE_UNAVAILABLE" and "START" not in broken["actions"]
        assert _click(admin, broken, "START").status_code == 409
        accepted = _click(admin, broken, "STOP").json()
        assert accepted["control"]["status"] == "STOPPING"
        assert accepted["control"]["pending"] == ["scheduler"]
        assert _click(admin, broken, "STOP").status_code == 409
        subprocess.run(
            [
                sys.executable,
                "-B",
                "-m",
                "scripts.run_mission_console",
                "--workspace",
                str(root),
                "worker",
                "--ticks",
                "1",
            ],
            check=True,
            timeout=35,
        )
        stopped = admin.get(_MISSIONS + "/alpha").json()
        assert stopped["state"] == "STOPPED" and not stopped["actions"]
        assert stopped["control"]["status"] == "STOPPED" and not stopped["control"]["pending"]
        assert accepted["control"]["fence"] == stopped["control"]["fence"]
        assert not stopped["evidence"]


def test_v33_t34_guidance_bound_to_registered_scope(tmp_path):
    with _client(tmp_path / "guided", initialize=True, mode="GUIDED") as ui:
        info = ui.get(_MISSIONS + "/alpha").json()
        assert info["mode"] == "GUIDED" and info["direction"]
        assert _click(ui, info, "START").status_code == 409
        assert _click(ui, info, "START", direction="foreign").status_code == 409
        assert _click(ui, info, "START", mode="AUTONOMOUS").status_code == 409
        assert _click(ui, info, "START", direction=info["direction"]).status_code == 200
        worker = ui.app.state.missions.worker
        assert worker.tick()["executed"]
        worker.release()
        assert ui.get(_MISSIONS + "/alpha").json()["evidence"][0]["source"] == info["direction"]


def test_v33_t34_limited_approval(tmp_path):
    import pytest

    root = tmp_path / "approval"
    with _client(root, initialize=True, mode="APPROVAL") as ui:
        worker = ui.app.state.missions.worker
        info = ui.get(_MISSIONS + "/alpha").json()
        assert _click(ui, info, "APPROVE").status_code == 409
        proposal = _click(ui, info, "START").json()
        assert proposal["proposal"]["round"] == 1
        with pytest.raises(ValueError):
            worker.signal("alpha", 1)
        assert not worker.tick()["executed"]
        with _client(root, access="viewer") as viewer:
            assert (
                _click(viewer, proposal, "APPROVE", proposal=proposal["proposal"]["id"]).status_code
                == 403
            )
        assert _click(ui, proposal, "APPROVE", proposal="wrong").status_code == 409
        token = proposal["proposal"]["id"]
        assert _click(ui, proposal, "APPROVE", proposal=token).status_code == 200
        assert _click(ui, proposal, "APPROVE", proposal=token).status_code == 409
        assert worker.tick()["executed"] and not worker.tick()["executed"]
        current = ui.get(_MISSIONS + "/alpha").json()
        assert current["rounds"] == 1
        next_round = _click(ui, current, "START").json()
        assert _click(ui, next_round, "APPROVE", proposal=token).status_code == 409
        rejected = _click(ui, next_round, "REJECT", proposal=next_round["proposal"]["id"]).json()
        assert rejected["reason"] == "OPERATOR_REJECTED" and not worker.tick()["executed"]
        expired = _click(ui, rejected, "START").json()
        worker.clock = lambda: expired["proposal"]["until"]
        assert _click(ui, expired, "APPROVE", proposal=expired["proposal"]["id"]).status_code == 409
        assert not worker.tick()["executed"]
        worker.release()


def test_v33_t34_default_gateway_remains_unmounted(tmp_path):
    with TestClient(create_app(tmp_path / "empty.db")) as gateway:
        assert gateway.get(_MISSIONS).status_code == 404
        assert gateway.post(_MISSIONS + "/alpha/actions", json={}).status_code == 404


def test_v33_t34_stock_reference_is_separate_and_verified(tmp_path):
    from scripts.stock_e2e_fixture import prepare_stock_case

    root = tmp_path / "stock"
    with _client(root, initialize=True) as client:
        assert client.get("/api/v1/research/stock-reference").status_code == 404
    service, spec, scope = prepare_stock_case(root / "reference", "fees")
    try:
        projection = service.run_stock(spec)
    finally:
        scope.journal.engine.dispose()
    with _client(root, access="viewer") as client:
        ref = client.get("/api/v1/research/stock-reference").json()
        assert ref["id"] == spec.mission_id
        assert len(ref["rounds"]) == 2
        assert ref["rounds"][0]["graph"] == projection["rounds"][0]["graph_digest"]
        assert ref["rounds"][0]["decision"] == "CHANGE_METHOD"
        assert client.get(_MISSIONS + "/alpha").json()["evidence"] == []
        (root / "reference" / "evaluation.json").rename(root / "reference" / "absent")
        assert client.get("/api/v1/research/stock-reference").status_code == 503


def test_v33_t34_concurrency_rollback_and_mode_switch(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    import pytest

    from poc.scheduler.task_wakeup import MissionWakeups

    with _client(tmp_path / "race", initialize=True) as ui:
        worker = ui.app.state.missions.worker
        initial = ui.get(_MISSIONS + "/alpha").json()

        def broken(*args):
            raise RuntimeError("journal unavailable")

        with monkeypatch.context() as patch:
            patch.setattr(worker, "_save", broken)
            with pytest.raises(RuntimeError, match="journal unavailable"):
                _click(ui, initial, "START")
        assert ui.get(_MISSIONS + "/alpha").json() == initial
        with worker.engine.connect() as conn:
            assert (
                MissionWakeups.read(conn, "alpha", 1, worker.status("alpha")["windows"][0]) is None
            )
        with ThreadPoolExecutor(max_workers=2) as pool:
            codes = list(pool.map(lambda _: _click(ui, initial, "START").status_code, range(2)))
        assert sorted(codes) == [200, 409]
        queued = ui.get(_MISSIONS + "/alpha").json()
        worker.control.set_operation_mode(
            "GUIDED", actor="local", reason="new mandate", human_confirmed=True
        )
        assert _click(ui, queued, "PAUSE").status_code == 409
        assert not worker.tick()["executed"]
        assert worker.status("alpha")["reason"] == "MODE_CHANGED"
        assert not ui.get(_MISSIONS + "/alpha").json()["evidence"]
        worker.release()
