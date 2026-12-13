from datetime import datetime, timezone, timedelta

import pytest
from sqlalchemy import create_engine, select, text

from poc.events.store import Event, LostLease, OutboxStore, VersionGap, dead_letters, outbox


def event(event_id="e1", version=1, aggregate="a1"):
    return Event(event_id, aggregate, version, "Changed", {"value": version}, datetime.now(timezone.utc))


def setup_store():
    engine=create_engine("sqlite+pysqlite:///:memory:")
    store=OutboxStore(engine); store.initialize()
    return engine,store


def test_business_rollback_also_rolls_back_outbox():
    engine,store=setup_store()
    with pytest.raises(RuntimeError):
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE business (id INTEGER PRIMARY KEY)"))
            conn.execute(text("INSERT INTO business VALUES (1)"))
            store.append(conn,event())
            raise RuntimeError("injected rollback")
    with engine.connect() as conn:
        assert conn.execute(select(outbox.c.event_id)).all()==[]
    engine.dispose()


def test_claim_lease_publish_and_expiry():
    engine,store=setup_store(); e=event()
    with engine.begin() as conn: store.append(conn,e)
    first=store.claim("relay-1",now=e.created_at)
    assert [r["event_id"] for r in first]==["e1"]
    assert store.claim("relay-2",now=e.created_at)==[]
    store.mark_published("e1","relay-1","1710000000000-0",now=e.created_at)
    with engine.connect() as conn:
        row=conn.execute(select(outbox)).mappings().one()
        assert row["stream_id"]=="1710000000000-0" and row["published_at"] is not None
    engine.dispose()


def test_lost_lease_cannot_acknowledge():
    engine,store=setup_store(); e=event()
    with engine.begin() as conn: store.append(conn,e)
    store.claim("relay-1",now=e.created_at)
    with pytest.raises(LostLease): store.mark_published("e1","relay-2","1-0",now=e.created_at)
    engine.dispose()


def test_inbox_is_idempotent_and_versions_are_contiguous():
    engine,store=setup_store(); applied=[]
    handler=lambda conn,ev: applied.append(ev.event_id)
    with engine.begin() as conn:
        assert store.consume_once(conn,"consumer",event(),handler)
    with engine.begin() as conn:
        assert not store.consume_once(conn,"consumer",event(),handler)
    with pytest.raises(VersionGap):
        with engine.begin() as conn:
            store.consume_once(conn,"consumer",event("e3",3),handler)
    with engine.begin() as conn:
        assert store.consume_once(conn,"consumer",event("e2",2),handler)
    assert applied==["e1","e2"]
    engine.dispose()


def test_expired_relay_lease_can_be_taken_over_by_replacement():
    engine,store=setup_store(); e=event()
    with engine.begin() as conn: store.append(conn,e)
    store.claim("relay-crashed",lease_seconds=5,now=e.created_at)
    assert store.claim("relay-replacement",now=e.created_at.replace(microsecond=0)+timedelta(seconds=6))
    store.mark_published("e1","relay-replacement","1710000000000-0",
                         now=e.created_at.replace(microsecond=0)+timedelta(seconds=6))
    engine.dispose()


def test_publish_retry_limit_moves_event_to_dead_letter_and_stops_claiming():
    engine,store=setup_store(); e=event()
    with engine.begin() as conn: store.append(conn,e)
    first=store.claim("relay-1",now=e.created_at,max_attempts=2)
    assert len(first)==1 and first[0]["attempts"]==1
    assert not store.retry_later("e1","relay-1","ConnectionError",now=e.created_at,max_attempts=2)
    second=store.claim("relay-2",now=e.created_at.replace(microsecond=0)+timedelta(seconds=2),max_attempts=2)
    assert len(second)==1 and second[0]["attempts"]==2
    assert store.retry_later("e1","relay-2","ConnectionError",now=e.created_at,max_attempts=2)
    with engine.connect() as conn:
        assert conn.execute(select(dead_letters.c.event_id,dead_letters.c.attempts)).one()==("e1",2)
    assert store.claim("relay-3",now=e.created_at+timedelta(days=1),max_attempts=2)==[]
    engine.dispose()
