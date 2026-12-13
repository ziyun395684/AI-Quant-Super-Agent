"""Force a server-side deadlock after the first budget write in an isolated schema."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event, current_thread

from pymysql.err import OperationalError
from sqlalchemy import Column, Integer, MetaData, Table, event, insert, select, update

from poc.budget.ledger import TIERS, BudgetLedger, accounts, ledger, reservations


def test_real_1213_retries_after_partial_budget_writes(retained_control_schema, record_property):
    engine = retained_control_schema
    budget = BudgetLedger(engine)
    budget.initialize()
    scopes = {tier: f"synthetic-{tier}" for tier in TIERS}
    for tier, key in scopes.items():
        budget.configure(tier, key, 500)

    schema = MetaData()
    gate = Table(
        "synthetic_lock_cycle",
        schema,
        Column("id", Integer, primary_key=True, autoincrement=False),
        Column("counter", Integer, nullable=False),
    )
    schema.create_all(engine)
    with engine.begin() as conn:
        conn.execute(insert(gate), [{"id": n, "counter": 0} for n in range(32)])
        version = conn.exec_driver_sql("SELECT VERSION()").scalar_one()
        assert conn.exec_driver_sql("SELECT @@innodb_deadlock_detect").scalar_one() == 1
    record_property("mysql_version", version)

    holder_ready = Event()
    wrote_partial = Event()
    caller = current_thread()
    native_codes = []
    write_count = 0

    def holder():
        with engine.begin() as conn:
            # Keep the holder heavier than the reserve transaction so InnoDB chooses reserve.
            conn.execute(update(gate).values(counter=gate.c.counter + 1))
            holder_ready.set()
            if not wrote_partial.wait(timeout=5):
                raise AssertionError("the reservation never performed its first ledger write")
            conn.execute(
                select(accounts.c.scope_key)
                .where(accounts.c.tier == TIERS[0], accounts.c.scope_key == scopes[TIERS[0]])
                .with_for_update()
            ).one()

    def after_write(conn, cursor, statement, parameters, context, executemany):
        nonlocal write_count
        if current_thread() is caller and statement.startswith("INSERT INTO aqs_budget_ledger "):
            write_count += 1
            if write_count == 1:
                wrote_partial.set()
                # Real database lock request inside the actual transaction, not error injection.
                conn.execute(select(gate.c.id).where(gate.c.id == 0).with_for_update()).one()

    def capture_error(context):
        original = context.original_exception
        if current_thread() is caller and isinstance(original, OperationalError):
            native_codes.append(original.args[0])

    def bound_wait(dbapi_connection, _record, _proxy):
        with dbapi_connection.cursor() as cursor:
            cursor.execute("SET SESSION innodb_lock_wait_timeout = 5")

    event.listen(engine, "after_cursor_execute", after_write)
    event.listen(engine, "handle_error", capture_error)
    event.listen(engine.pool, "checkout", bound_wait)
    with ThreadPoolExecutor(max_workers=1) as worker:
        future = worker.submit(holder)
        try:
            assert holder_ready.wait(timeout=5)
            reserved = budget.reserve("mysql-deadlock-fixed", 125, scopes)
            future.result(timeout=10)
        finally:
            wrote_partial.set()
            event.remove(engine, "after_cursor_execute", after_write)
            event.remove(engine, "handle_error", capture_error)
            event.remove(engine.pool, "checkout", bound_wait)

    assert native_codes == [1213]
    assert write_count == 1 + len(TIERS)
    with engine.connect() as conn:
        assert conn.execute(select(reservations.c.reservation_id)).scalars().all() == [
            reserved.reservation_id
        ]
        assert {
            tuple(row)
            for row in conn.execute(
                select(
                    ledger.c.reservation_id,
                    ledger.c.tier,
                    ledger.c.scope_key,
                    ledger.c.action,
                    ledger.c.amount_cents,
                )
            )
        } == {
            (reserved.reservation_id, tier, scope, "RESERVE", 125) for tier, scope in scopes.items()
        }
    for tier, scope in scopes.items():
        assert budget.account(tier, scope) == {
            "limit_cents": 500,
            "spent_cents": 0,
            "reserved_cents": 125,
        }
    assert budget.reserve("mysql-deadlock-fixed", 125, scopes) == reserved
    record_property("native_mysql_errors", str(native_codes))
    record_property("attempted_ledger_writes", str(write_count))
