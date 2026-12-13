from __future__ import annotations

import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.engine import URL

from .conftest import DB_NAME, _url, accounts, tasks, audit


def test_db01_valid_and_invalid_authentication(app_db):
    assert app_db.connect().execute(text("SELECT 1")).scalar_one() == 1
    bad = create_engine(_url("aqs_poc", "deliberately-invalid-credential", DB_NAME), pool_pre_ping=True)
    try:
        with pytest.raises(OperationalError):
            bad.connect()
    finally:
        bad.dispose()


def test_db02_commit_and_db03_rollback(engine, unique_prefix):
    key = unique_prefix
    with engine.begin() as conn:
        conn.execute(accounts.insert().values(account_id=f"commit-{key}", balance=1000, version=0))
    assert engine.connect().execute(accounts.select().where(accounts.c.account_id == f"commit-{key}")).one().balance == 1000
    with pytest.raises(RuntimeError):
        with engine.begin() as conn:
            conn.execute(accounts.insert().values(account_id=f"rollback-{key}", balance=500, version=0))
            raise RuntimeError("synthetic fault before commit")
    assert engine.connect().execute(accounts.select().where(accounts.c.account_id == f"rollback-{key}")).first() is None


def test_db04_optimistic_concurrency_no_lost_updates(engine, unique_prefix):
    key = f"concurrency-{unique_prefix}"
    with engine.begin() as conn:
        conn.execute(accounts.insert().values(account_id=key, balance=0, version=0))
    def increment(_):
        for _ in range(25):
            while True:
                with engine.begin() as conn:
                    row = conn.execute(accounts.select().where(accounts.c.account_id == key)).one()
                    changed = conn.execute(accounts.update().where(
                        accounts.c.account_id == key, accounts.c.version == row.version
                    ).values(balance=row.balance + 1, version=row.version + 1))
                    if changed.rowcount == 1:
                        break
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(increment, range(4)))
    row = engine.connect().execute(accounts.select().where(accounts.c.account_id == key)).one()
    assert (row.balance, row.version) == (100, 100)


def test_db05_row_lock_wait_and_release(engine, unique_prefix):
    key = f"lock-{unique_prefix}"
    with engine.begin() as conn:
        conn.execute(accounts.insert().values(account_id=key, balance=0, version=0))
    locked = threading.Event(); release = threading.Event(); finished = threading.Event(); waits=[]
    def holder():
        with engine.begin() as conn:
            conn.execute(accounts.select().where(accounts.c.account_id == key).with_for_update()).one()
            locked.set(); release.wait(10)
    def waiter():
        assert locked.wait(5)
        start=time.monotonic()
        with engine.begin() as conn:
            conn.execute(accounts.update().where(accounts.c.account_id == key).values(balance=1))
        waits.append(time.monotonic()-start); finished.set()
    a=threading.Thread(target=holder); b=threading.Thread(target=waiter)
    a.start(); assert locked.wait(5); b.start(); time.sleep(.5)
    try:
        assert not finished.is_set(), "row lock did not block competing writer"
    finally:
        release.set(); a.join(10); b.join(10)
    assert finished.is_set() and waits[0] >= .4


def test_db06_unique_constraint_and_idempotency(engine, unique_prefix):
    key = f"unique-{unique_prefix}"
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO test_idempotency_records VALUES (:k, 'hash1', JSON_OBJECT('ok', true))"), {"k":key})
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO test_idempotency_records VALUES (:k, 'hash1', JSON_OBJECT('ok', true))"), {"k":key})


def test_db07_deadlock_detection_and_bounded_retry(engine, unique_prefix):
    left=f"deadlock-a-{unique_prefix}"; right=f"deadlock-b-{unique_prefix}"
    with engine.begin() as c:
        c.execute(accounts.insert(), [{"account_id":left,"balance":0,"version":0},{"account_id":right,"balance":0,"version":0}])
    barrier=threading.Barrier(2); deadlocks=[]
    def tx(first, second):
        for attempt in range(3):
            try:
                with engine.begin() as c:
                    c.execute(accounts.select().where(accounts.c.account_id==first).with_for_update()).one()
                    barrier.wait(timeout=5)
                    c.execute(accounts.update().where(accounts.c.account_id==second).values(balance=accounts.c.balance+1))
                return
            except OperationalError as exc:
                if getattr(exc.orig, "args", [None])[0] == 1213:
                    deadlocks.append(attempt+1)
                    # Bounded retry without barrier on retry, so the victim can finish.
                    for _ in range(2):
                        try:
                            with engine.begin() as c:
                                c.execute(accounts.update().where(accounts.c.account_id==second).values(balance=accounts.c.balance+1))
                            return
                        except OperationalError:
                            continue
                    raise
                raise
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda pair: tx(*pair), [(left,right),(right,left)]))
    assert deadlocks, "expected InnoDB deadlock victim was not reported"
    assert all(1 <= n <= 3 for n in deadlocks)


def test_db08_json_roundtrip(engine, unique_prefix):
    key=f"json-{unique_prefix}"; payload={"synthetic":True,"nested":{"n":3},"items":[1,"x"]}
    with engine.begin() as c:
        c.execute(tasks.insert().values(task_id=key,status="queued",version=1,payload=payload))
    row=engine.connect().execute(tasks.select().where(tasks.c.task_id==key)).one()
    assert row.payload == payload


def test_db11_regular_user_cannot_change_protected_audit_record(unique_prefix, regular_password):
    # Authenticate first so an authentication failure cannot falsely satisfy the denial assertion.
    password = regular_password.reveal()
    url=URL.create("mysql+pymysql",username="aqs_poc_regular",password=password,host="127.0.0.1",port=13306,database=DB_NAME,query={"charset":"utf8mb4","connect_timeout":"5"})
    user_engine=create_engine(url,pool_pre_ping=True,echo=False)
    try:
        with user_engine.connect() as c:
            assert c.execute(text("SELECT CURRENT_USER()")).scalar_one().startswith("aqs_poc_regular@")
        with pytest.raises(OperationalError) as denied:
            with user_engine.begin() as c:
                c.execute(audit.update().where(audit.c.audit_id=="protected-seed").values(contents="unauthorized"))
        assert denied.value.orig.args[0] in (1142, 1143), "expected a privilege-denied error after successful authentication"
    finally:
        user_engine.dispose()
