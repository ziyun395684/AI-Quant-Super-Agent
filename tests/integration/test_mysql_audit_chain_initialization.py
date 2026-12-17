from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import insert, select

from poc.security.control import (
    AuditIntegrityError,
    SafetyControl,
    audit_chain,
    control_audit,
    control_state,
    metadata,
    required_services,
)


def test_mysql_initialize_fails_closed_when_existing_audit_chain_is_empty(retained_control_schema):
    engine = retained_control_schema
    metadata.create_all(engine, tables=[control_state, control_audit, audit_chain])
    with engine.begin() as conn:
        conn.execute(
            insert(control_state).values(
                singleton_id="global",
                status="STOPPED",
                fencing_token=1,
                updated_at=datetime.now(UTC),
                actor="synthetic-isolated-test",
                reason="legacy stopped baseline",
            )
        )
        conn.execute(
            insert(control_audit).values(
                audit_id=uuid4().hex,
                operation="STOP",
                fencing_token=1,
                created_at=datetime.now(UTC).replace(microsecond=0, tzinfo=None),
                actor="synthetic-isolated-test",
                reason="simulate prior audit with an empty existing chain",
            )
        )

    with pytest.raises(AuditIntegrityError, match="records disappeared"):
        SafetyControl(engine, services=("executor",), local_fixture=True).initialize(migrate_legacy=True)

    with engine.connect() as conn:
        audit_count = conn.execute(select(control_audit.c.audit_id)).all()
        chain_count = conn.execute(select(audit_chain.c.audit_id)).all()
        manifest = conn.execute(select(required_services.c.service_id)).all()
        legacy = conn.execute(select(control_state.c.status, control_state.c.fencing_token)).one()
    assert len(audit_count) == 1
    assert chain_count == manifest == []
    assert tuple(legacy) == ("STOPPED", 1)
