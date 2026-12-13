"""Live synthetic end-to-end checks; run only against the dedicated aqs-poc services."""
from datetime import datetime, timezone
from multiprocessing import get_context
from pathlib import Path
from uuid import uuid4

import pytest
import redis
from sqlalchemy import Column, MetaData, String, Table, insert, select, text

from poc.events.redis_relay import RedisStreamRelay
from poc.events.store import Event, OutboxStore, outbox

ROOT=Path(__file__).resolve().parents[2]


def _claim_target_then_wait(event_id, connection):
    """Child helper: take one short lease, then wait to be killed by the test."""
    from sqlalchemy import create_engine
    from .conftest import _secret, _url
    from poc.events.store import OutboxStore

    engine=create_engine(_url("root",_secret("mysql_root_password"),"aqs_poc_test"),pool_pre_ping=True)
    try:
        claimed=OutboxStore(engine).claim("crash-injected-relay",limit=1,lease_seconds=2,event_id=event_id)
        connection.send(len(claimed)==1 and claimed[0]["event_id"]==event_id)
        connection.recv()
    finally:
        engine.dispose()


def test_outbox_redis_stream_inbox_duplicate_is_one_side_effect(engine):
    secret=(ROOT/".secrets"/"redis_password").read_text(encoding="ascii").strip()
    client=redis.Redis(host="127.0.0.1",port=16379,password=secret,
                       decode_responses=True,socket_connect_timeout=3,socket_timeout=3)
    assert client.ping()
    store=OutboxStore(engine);store.initialize()
    prefix=uuid4().hex
    event=Event(prefix,prefix,1,"M01.SyntheticVerification",{"synthetic":True},datetime.now(timezone.utc))

    # The business row and authoritative Outbox entry share one transaction.
    with pytest.raises(RuntimeError):
        with engine.begin() as conn:
            store.append(conn,event)
            raise RuntimeError("injected rollback")
    with engine.connect() as conn:
        assert conn.execute(select(outbox.c.event_id).where(outbox.c.event_id==prefix)).first() is None
    with engine.begin() as conn:
        store.append(conn,event)
        conn.execute(text("CREATE TABLE IF NOT EXISTS aqs_m01_effects (event_id VARCHAR(64) PRIMARY KEY)"))

    stream=f"aqs:m01:test:{prefix}"
    relay=RedisStreamRelay(store,client,stream=stream,group=f"group-{prefix}")
    try:
        assert relay.publish_batch(f"relay-{prefix}",limit=10)==1
        applied=[]
        def handler(conn,received):
            conn.execute(text("INSERT INTO aqs_m01_effects(event_id) VALUES (:event_id)"),
                         {"event_id":received.event_id})
            applied.append(received.event_id)
        assert relay.consume_once(engine,f"consumer-{prefix}",handler)==1
        # Model crash after DB commit but before ACK: duplicate stream delivery is safe.
        fields=client.xrange(stream)[0][1]
        client.xadd(stream,fields)
        assert relay.consume_once(engine,f"consumer-{prefix}",handler)==1
        with engine.connect() as conn:
            count=conn.execute(text("SELECT COUNT(*) FROM aqs_m01_effects WHERE event_id=:id"),
                               {"id":prefix}).scalar_one()
        assert count==1 and applied==[prefix]
    finally:
        client.delete(stream)
        client.close()


def test_thousand_events_reconcile_and_rebuild_after_stream_loss(engine):
    secret=(ROOT/".secrets"/"redis_password").read_text(encoding="ascii").strip()
    client=redis.Redis(host="127.0.0.1",port=16379,password=secret,
                       decode_responses=True,socket_connect_timeout=3,socket_timeout=3)
    assert client.ping()
    store=OutboxStore(engine);store.initialize();prefix="m01-batch-v1"
    with engine.connect() as conn:
        existing=conn.execute(text("SELECT COUNT(*) FROM aqs_outbox_events WHERE event_id LIKE :p"),
                              {"p":prefix+"-%"}).scalar_one()
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE IF NOT EXISTS aqs_m01_batch_effects (event_id VARCHAR(64) PRIMARY KEY)"))
    first_run=existing==0
    if first_run:
        events=[Event(f"{prefix}-{i:04d}",f"{prefix}-{i:04d}",1,"M01.Batch",
                      {"n":i,"synthetic":True},datetime.now(timezone.utc)) for i in range(1000)]
        with engine.begin() as conn:
            for event in events: store.append(conn,event)
    else:
        assert existing==1000
    stream=f"aqs:m01:batch:{prefix}";consumer="m01-batch-consumer-v1"
    relay=RedisStreamRelay(store,client,stream=stream,group=f"group-{prefix}")
    try:
        if existing==0:
            assert relay.publish_batch(f"relay-{prefix}",limit=1000)==1000
            assert client.xlen(stream)==1000
        else:
            # Repeat runs reuse the durable synthetic batch; rebuild its deleted stream.
            client.delete(stream)
            with engine.connect() as conn:
                total=conn.execute(text("SELECT COUNT(*) FROM aqs_outbox_events")).scalar_one()
            assert relay.rebuild_from_authority()==total
        applied=[]
        def handler(conn,event):
            conn.execute(text("INSERT IGNORE INTO aqs_m01_batch_effects(event_id) VALUES (:id)"),
                         {"id":event.event_id})
            applied.append(event.event_id)
        delivered=0
        while delivered<1000:
            n=relay.consume_once(engine,consumer,handler)
            assert n>0
            delivered+=n
        with engine.connect() as conn:
            rows=conn.execute(text("SELECT COUNT(*) FROM aqs_m01_batch_effects WHERE event_id LIKE :p"),
                              {"p":prefix+"-%"}).scalar_one()
        batch_handlers=len([x for x in applied if x.startswith(prefix+"-")])
        assert rows==1000
        assert batch_handlers==(1000 if first_run else 0)
        # Redis data loss is simulated only by deleting this test's dedicated stream.
        client.delete(stream)
        with engine.connect() as conn:
            total=conn.execute(text("SELECT COUNT(*) FROM aqs_outbox_events")).scalar_one()
        assert relay.rebuild_from_authority()==total
        assert client.xlen(stream)==total
        redelivered=0
        while redelivered<total:
            n=relay.consume_once(engine,consumer,handler)
            assert n>0
            redelivered+=n
        with engine.connect() as conn:
            rows_after=conn.execute(text("SELECT COUNT(*) FROM aqs_m01_batch_effects WHERE event_id LIKE :p"),
                                    {"p":prefix+"-%"}).scalar_one()
            authority_total=conn.execute(text("SELECT COUNT(*) FROM aqs_outbox_events")).scalar_one()
            inbox_total=conn.execute(text("SELECT COUNT(*) FROM aqs_inbox_events WHERE consumer=:consumer"),
                                     {"consumer":consumer}).scalar_one()
            effects_total=conn.execute(text("SELECT COUNT(*) FROM aqs_m01_batch_effects")).scalar_one()
        assert rows_after==1000
        assert client.xlen(stream)==authority_total==redelivered
        assert inbox_total==authority_total and effects_total==authority_total
    finally:
        client.delete(stream)
        client.close()


def test_pending_delivery_is_claimed_processed_and_acked(engine):
    secret=(ROOT/".secrets"/"redis_password").read_text(encoding="ascii").strip()
    client=redis.Redis(host="127.0.0.1",port=16379,password=secret,
                       decode_responses=True,socket_connect_timeout=3,socket_timeout=3)
    store=OutboxStore(engine);store.initialize();prefix=uuid4().hex
    event=Event(prefix,prefix,1,"M01.PendingRecovery",{"synthetic":True},datetime.now(timezone.utc))
    with engine.begin() as conn:
        store.append(conn,event)
        conn.execute(text("CREATE TABLE IF NOT EXISTS aqs_m01_pending_effects (event_id VARCHAR(64) PRIMARY KEY)"))
    stream=f"aqs:m01:pending:{prefix}";group=f"group-{prefix}"
    relay=RedisStreamRelay(store,client,stream=stream,group=group)
    try:
        assert relay.publish_batch(f"relay-{prefix}")==1
        relay.ensure_group()
        abandoned=f"abandoned-{prefix}"
        first=client.xreadgroup(group,abandoned,{stream:">"},count=1,block=1)
        assert len(first)==1 and len(first[0][1])==1
        calls=[]
        def handler(conn,received):
            conn.execute(text("INSERT INTO aqs_m01_pending_effects(event_id) VALUES (:id)"),{"id":received.event_id})
            calls.append(received.event_id)
        assert relay.consume_pending_once(engine,f"replacement-{prefix}",handler,min_idle_ms=0)==1
        assert relay.consume_pending_once(engine,f"replacement-{prefix}",handler,min_idle_ms=0)==0
        with engine.connect() as conn:
            count=conn.execute(text("SELECT COUNT(*) FROM aqs_m01_pending_effects WHERE event_id=:id"),{"id":prefix}).scalar_one()
        assert count==1 and calls==[prefix]
    finally:
        client.delete(stream);client.close()


def test_redis_unavailability_preserves_outbox_and_resumes_delivery(engine):
    """Inject downtime only into this project Redis; MySQL remains authoritative."""
    import subprocess
    import time

    secret=(ROOT/".secrets"/"redis_password").read_text(encoding="ascii").strip()
    client=redis.Redis(host="127.0.0.1",port=16379,password=secret,
                       decode_responses=True,socket_connect_timeout=2,socket_timeout=2)
    assert client.ping(), "dedicated Redis must be healthy before fault injection"
    store=OutboxStore(engine);store.initialize();prefix=uuid4().hex
    event=Event(prefix,prefix,1,"M01.RedisRecovery",{"synthetic":True},datetime.now(timezone.utc))
    with engine.begin() as conn: store.append(conn,event)
    stream=f"aqs:m01:recovery:{prefix}"
    relay=RedisStreamRelay(store,client,stream=stream,group=f"group-{prefix}")
    stopped=False
    try:
        subprocess.run(["docker","stop","--time","10","aqs-poc-redis"],check=True,capture_output=True,timeout=30)
        stopped=True
        assert relay.publish_batch(f"relay-{prefix}")==0
        with engine.connect() as conn:
            row=conn.execute(select(outbox.c.published_at,outbox.c.attempts).where(outbox.c.event_id==prefix)).one()
        assert row.published_at is None and row.attempts>=1
    finally:
        if stopped:
            subprocess.run(["docker","start","aqs-poc-redis"],check=True,capture_output=True,timeout=30)
        deadline=time.monotonic()+45
        while time.monotonic()<deadline:
            try:
                if client.ping(): break
            except redis.RedisError:
                time.sleep(1)
        else:
            client.close()
            raise AssertionError("dedicated Redis did not recover after restart")
    try:
        time.sleep(2.1)  # the first bounded backoff interval for a synthetic publish error
        assert relay.publish_batch(f"relay-{prefix}")==1
        assert client.xlen(stream)==1
    finally:
        client.delete(stream);client.close()


def test_publish_retry_limit_is_persisted_in_mysql_dead_letter(engine):
    import time
    from poc.events.store import dead_letters

    store=OutboxStore(engine);store.initialize();prefix=uuid4().hex
    event=Event(prefix,prefix,1,"M01.RetryLimit",{"synthetic":True},datetime.now(timezone.utc))
    with engine.begin() as conn: store.append(conn,event)
    class UnavailableRedis:
        @staticmethod
        def xadd(*args,**kwargs):
            raise redis.ConnectionError("synthetic unavailable transport")
    relay=RedisStreamRelay(store,UnavailableRedis(),stream=f"aqs:m01:dlq:{prefix}",
                           group=f"group-{prefix}",max_publish_attempts=2)
    assert relay.publish_batch(f"relay-1-{prefix}")==0
    time.sleep(2.1)
    assert relay.publish_batch(f"relay-2-{prefix}")==0
    assert relay.publish_batch(f"relay-3-{prefix}")==0
    with engine.connect() as conn:
        row=conn.execute(select(dead_letters.c.event_id,dead_letters.c.attempts,dead_letters.c.reason).where(
            dead_letters.c.event_id==prefix)).one()
    assert row.event_id==prefix and row.attempts==2 and row.reason=="ConnectionError"


def test_malformed_stream_message_is_quarantined_before_ack(engine):
    from poc.events.store import consumer_dead_letters

    secret=(ROOT/".secrets"/"redis_password").read_text(encoding="ascii").strip()
    client=redis.Redis(host="127.0.0.1",port=16379,password=secret,
                       decode_responses=True,socket_connect_timeout=3,socket_timeout=3)
    store=OutboxStore(engine);store.initialize();prefix=uuid4().hex
    stream=f"aqs:m01:poison:{prefix}";group=f"group-{prefix}";consumer=f"consumer-{prefix}"
    relay=RedisStreamRelay(store,client,stream=stream,group=group)
    try:
        relay.ensure_group()
        client.xadd(stream,{"event_id":prefix,"aggregate_version":"not-an-int"})
        assert relay.consume_once(engine,consumer,lambda conn,event: (_ for _ in ()).throw(AssertionError("invalid message reached handler")))==1
        pending=client.xpending(stream,group)["pending"]
        with engine.connect() as conn:
            row=conn.execute(select(consumer_dead_letters.c.stream_id,consumer_dead_letters.c.raw_message,
                                    consumer_dead_letters.c.reason).where(
                consumer_dead_letters.c.consumer==consumer)).one()
        assert pending==0 and row.raw_message["event_id"]==prefix
        assert "invalid event envelope" in row.reason
    finally:
        client.delete(stream);client.close()


def test_four_consumer_concurrency_reconciles_all_400_events(engine):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, Lock

    secret=(ROOT/".secrets"/"redis_password").read_text(encoding="ascii").strip()
    client=redis.Redis(host="127.0.0.1",port=16379,password=secret,
                       decode_responses=True,socket_connect_timeout=3,socket_timeout=3)
    store=OutboxStore(engine);store.initialize();prefix=uuid4().hex
    events=[Event(f"{prefix}-{i}",f"{prefix}-{i}",1,"M01.Concurrent",
                  {"n":i,"synthetic":True},datetime.now(timezone.utc)) for i in range(400)]
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE IF NOT EXISTS aqs_m01_concurrent_effects (event_id VARCHAR(64) PRIMARY KEY)"))
        for event in events: store.append(conn,event)
    stream=f"aqs:m01:concurrent:{prefix}";group=f"group-{prefix}"
    relay=RedisStreamRelay(store,client,stream=stream,group=group)
    try:
        assert relay.publish_batch(f"relay-{prefix}",limit=400)==400
        barrier=Barrier(4);counts={};lock=Lock()
        def worker(index):
            name=f"consumer-{index}-{prefix}"
            def handler(conn,event):
                conn.execute(text("INSERT INTO aqs_m01_concurrent_effects(event_id) VALUES (:id)"),{"id":event.event_id})
            barrier.wait(timeout=10)
            count=relay.consume_once(engine,name,handler)
            with lock: counts[name]=count
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures=[pool.submit(worker,i) for i in range(4)]
            for future in futures: future.result(timeout=30)
        assert len(counts)==4 and all(value==100 for value in counts.values())
        with engine.connect() as conn:
            applied=conn.execute(text("SELECT COUNT(*) FROM aqs_m01_concurrent_effects WHERE event_id LIKE :p"),
                                 {"p":prefix+"-%"}).scalar_one()
        assert applied==400 and client.xlen(stream)==400
    finally:
        client.delete(stream);client.close()


def test_missing_aggregate_version_is_recovered_from_mysql_authority(engine):
    secret=(ROOT/".secrets"/"redis_password").read_text(encoding="ascii").strip()
    client=redis.Redis(host="127.0.0.1",port=16379,password=secret,
                       decode_responses=True,socket_connect_timeout=3,socket_timeout=3)
    store=OutboxStore(engine);store.initialize();prefix=uuid4().hex
    events=[Event(f"{prefix}-{v}",prefix,v,"M01.Versioned",{"version":v},datetime.now(timezone.utc))
            for v in (1,2)]
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE IF NOT EXISTS aqs_m01_gap_effects (event_id VARCHAR(64) PRIMARY KEY, event_version INT NOT NULL)"))
        for event in events: store.append(conn,event)
    stream=f"aqs:m01:gap:{prefix}";group=f"group-{prefix}";consumer=f"consumer-{prefix}"
    relay=RedisStreamRelay(store,client,stream=stream,group=group)
    try:
        assert relay.publish_batch(f"relay-{prefix}",limit=10)==2
        entries=client.xrange(stream)
        assert len(entries)==2
        client.xdel(stream,entries[0][0])  # lose only version 1 from the transport
        seen=[]
        def handler(conn,event):
            conn.execute(text("INSERT INTO aqs_m01_gap_effects(event_id,event_version) VALUES (:id,:version)"),
                         {"id":event.event_id,"version":event.aggregate_version})
            seen.append(event.aggregate_version)
        assert relay.consume_once(engine,consumer,handler)==0  # v2 stays pending, v1 is rebuilt
        assert relay.consume_once(engine,consumer,handler)==1  # rebuilt v1
        assert relay.consume_pending_once(engine,consumer,handler,min_idle_ms=0)==1  # original v2
        with engine.connect() as conn:
            rows=conn.execute(text("SELECT event_version FROM aqs_m01_gap_effects WHERE event_id LIKE :p ORDER BY event_version"),
                              {"p":prefix+"-%"}).scalars().all()
        assert rows==[1,2] and seen==[1,2]
    finally:
        client.delete(stream);client.close()


def test_relay_process_crash_after_claim_is_recovered_by_new_owner(engine):
    import time

    secret=(ROOT/".secrets"/"redis_password").read_text(encoding="ascii").strip()
    client=redis.Redis(host="127.0.0.1",port=16379,password=secret,
                       decode_responses=True,socket_connect_timeout=3,socket_timeout=3)
    store=OutboxStore(engine);store.initialize();prefix=uuid4().hex
    event=Event(prefix,prefix,1,"M01.RelayCrash",{"synthetic":True},datetime.now(timezone.utc))
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE IF NOT EXISTS aqs_m01_crash_effects (event_id VARCHAR(64) PRIMARY KEY)"))
        store.append(conn,event)
    parent,child=get_context("spawn").Pipe(duplex=True)
    process=get_context("spawn").Process(target=_claim_target_then_wait,args=(prefix,child))
    stream=f"aqs:m01:crash:{prefix}";relay=RedisStreamRelay(store,client,stream=stream,group=f"group-{prefix}")
    try:
        process.start();child.close()
        assert parent.poll(15) and parent.recv(), "crash worker did not acquire target event lease"
        process.terminate();process.join(timeout=10)
        assert not process.is_alive()
        time.sleep(2.2)
        assert relay.publish_batch(f"replacement-{prefix}")==1
        seen=[]
        def handler(conn,received):
            conn.execute(text("INSERT INTO aqs_m01_crash_effects(event_id) VALUES (:id)"),{"id":received.event_id})
            seen.append(received.event_id)
        assert relay.consume_once(engine,f"consumer-{prefix}",handler)==1
        assert seen==[prefix]
    finally:
        if process.is_alive(): process.terminate();process.join(timeout=10)
        parent.close();client.delete(stream);client.close()
