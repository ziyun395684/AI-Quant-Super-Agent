from __future__ import annotations

import json
import subprocess
import time
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from .conftest import DB_NAME, REPORT_DIR, _url, meta, accounts, outbox


def test_db10_business_state_and_outbox_atomicity(engine, unique_prefix):
    # Commit: state and event become visible together.
    agg=f"commit-{unique_prefix}"; ev=f"event-{unique_prefix}"
    with engine.begin() as c:
        c.execute(accounts.insert().values(account_id=agg,balance=10,version=1))
        c.execute(outbox.insert().values(event_id=ev,aggregate_id=agg,aggregate_version=1,event_type="AccountCreated",payload={"synthetic":True}))
    with engine.connect() as c:
        assert c.execute(accounts.select().where(accounts.c.account_id==agg)).first() is not None
        assert c.execute(outbox.select().where(outbox.c.event_id==ev)).first() is not None
    # Rollback and injected mid-transaction fault must leave neither side.
    for suffix in ("rollback","fault"):
        aid=f"{suffix}-{unique_prefix}"; eid=f"{suffix}-event-{unique_prefix}"
        with pytest.raises(RuntimeError):
            with engine.begin() as c:
                c.execute(accounts.insert().values(account_id=aid,balance=0,version=1))
                if suffix=="fault": raise RuntimeError("synthetic failure between business and outbox writes")
                c.execute(outbox.insert().values(event_id=eid,aggregate_id=aid,aggregate_version=1,event_type="Synthetic",payload={}))
                raise RuntimeError("synthetic failure before commit")
        with engine.connect() as c:
            assert c.execute(accounts.select().where(accounts.c.account_id==aid)).first() is None
            assert c.execute(outbox.select().where(outbox.c.event_id==eid)).first() is None
    # Duplicate event ID collision rolls back the corresponding business mutation.
    with pytest.raises(IntegrityError):
        with engine.begin() as c:
            c.execute(accounts.insert().values(account_id=f"dupe-{unique_prefix}",balance=1,version=1))
            c.execute(outbox.insert().values(event_id=ev,aggregate_id=f"dupe-{unique_prefix}",aggregate_version=1,event_type="Collision",payload={}))
    with engine.connect() as c:
        assert c.execute(accounts.select().where(accounts.c.account_id==f"dupe-{unique_prefix}")).first() is None
    # Unique aggregate version conflict likewise atomically rolls back state.
    with pytest.raises(IntegrityError):
        with engine.begin() as c:
            c.execute(accounts.insert().values(account_id=f"version-conflict-{unique_prefix}",balance=2,version=1))
            c.execute(outbox.insert().values(event_id=f"version-event-{unique_prefix}",aggregate_id=agg,aggregate_version=1,event_type="Conflict",payload={}))
    with engine.connect() as c:
        assert c.execute(accounts.select().where(accounts.c.account_id==f"version-conflict-{unique_prefix}")).first() is None


def test_db12_container_stop_restart_preserves_data(engine, unique_prefix):
    key=f"persist-{unique_prefix}"
    with engine.begin() as c: c.execute(accounts.insert().values(account_id=key,balance=412,version=7))
    engine.dispose()
    stopped=subprocess.run(["docker","stop","--time","20","aqs-poc-mysql"],capture_output=True,text=True,timeout=40)
    assert stopped.returncode==0, "authorized PoC MySQL stop failed"
    try:
        started=subprocess.run(["docker","start","aqs-poc-mysql"],capture_output=True,text=True,timeout=40)
        assert started.returncode==0, "authorized PoC MySQL start failed"
        deadline=time.time()+120
        healthy=False
        while time.time()<deadline:
            status=subprocess.run(["docker","inspect","aqs-poc-mysql","--format","{{.State.Health.Status}}"],capture_output=True,text=True,timeout=10)
            if status.returncode==0 and status.stdout.strip()=="healthy": healthy=True; break
            time.sleep(3)
        assert healthy, "MySQL did not return to healthy state"
        with engine.connect() as c:
            assert c.execute(accounts.select().where(accounts.c.account_id==key)).one().balance==412
    finally:
        # Do not stop/delete service here; authorized test ends with it running and healthy.
        pass


def test_db13_logical_backup_and_isolated_restore(engine, unique_prefix, root_password):
    key=f"backup-{unique_prefix}"
    with engine.begin() as c: c.execute(accounts.insert().values(account_id=key,balance=987654,version=3))
    with engine.connect() as c:
        rows=[dict(r._mapping) for r in c.execute(accounts.select().where(accounts.c.account_id==key)).all()]
    backup={"format":"aqs-poc-logical-backup-v1","source_database":DB_NAME,"tables":{"test_accounts":rows}}
    REPORT_DIR.mkdir(parents=True,exist_ok=True)
    backup_path=REPORT_DIR/f"logical-backup-{unique_prefix}.json"
    backup_path.write_text(json.dumps(backup,sort_keys=True),encoding="utf-8")
    restored=json.loads(backup_path.read_text(encoding="utf-8"))
    target=f"aqs_restore_{unique_prefix[:16]}"
    with engine.begin() as c: c.execute(text(f"CREATE DATABASE `{target}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci"))
    restore_engine=create_engine(_url("root",root_password,target),pool_pre_ping=True,echo=False)
    try:
        meta.create_all(restore_engine)
        with restore_engine.begin() as c:
            c.execute(accounts.insert(),restored["tables"]["test_accounts"])
        with restore_engine.connect() as c:
            row=c.execute(accounts.select().where(accounts.c.account_id==key)).one()
            assert (row.balance,row.version)==(987654,3)
        # Verify restored schema is separate from source database.
        assert restore_engine.url.database==target and target!=DB_NAME
    finally:
        restore_engine.dispose()

