"""An authorized spend window may be tighter than the account's monthly allowance."""

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest

from poc.dashboard.t12_readiness import issue_readiness
from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.research_roles import _encode
from poc.model_gateway.usage import UsageEvent
from poc.model_gateway.x02_preparation import receive_delivery
from poc.model_gateway.x02_protocol import digest
from poc.model_gateway.x02_registration import request_for, snapshot
from poc.security.recovery import RecoveryCheck

from . import test_t12_readiness as support
from .test_t12_preparation import _proofs

pytestmark = pytest.mark.skipif(os.name != "nt", reason="native workspace")
site = support.site
prepared = support.prepared


def another(host, args):
    plan = args["plan"]
    run = uuid4().hex
    req = request_for(plan)
    metadata = (
        snapshot(plan)
        .prepare(actor=req.actor, scopes=req.scopes, fence=1, lease=run, expires_at=req.expires_at)
        .metadata()
    )
    other = {**plan, "request": metadata, "run": run}
    now = datetime.now(UTC).isoformat()
    pending = {
        "approval_id": uuid4().hex,
        "plan_digest": digest(_encode(other)),
        "stopped_at": now,
        "stop_fence": 0,
    }
    proofs = _proofs(
        SimpleNamespace(
            pending=pending, audit={"checks": [v.value for v in RecoveryCheck], "observed_at": now}
        )
    )
    return {
        **args,
        "plan": other,
        "pending": pending,
        "request": host.sign("requester", "request", other),
        "observations": proofs,
    }


def test_one_outstanding_run_across_concurrent_proposals(prepared):
    host, args, access = prepared

    def attempt(options):
        try:
            issue_readiness(
                **options, sign_readiness=lambda body: host.sign("system", "readiness", body)
            )
            return True
        except CallRejected:
            return False

    jobs = [args, another(host, args)]
    with ThreadPoolExecutor(max_workers=2) as workers:
        assert sorted(workers.map(attempt, jobs)) == [False, True]
    assert access.view({"id": args["owner"]})["heldFen"] == 1


@pytest.mark.parametrize("other_owner", [False, True])
def test_unresolved_hold_from_another_month_is_owner_scoped(prepared, other_owner):
    host, args, access = prepared
    owner = uuid4().hex if other_owner else args["owner"]
    with access.library.transaction() as db:
        db.execute(
            "INSERT INTO personal_model_holds VALUES (?,?,?,?,?)",
            (uuid4().hex, owner, "2020-01", 1, 1),
        )
    if other_owner:
        proof = issue_readiness(
            **args, sign_readiness=lambda body: host.sign("system", "readiness", body)
        )
        assert proof and access.view({"id": args["owner"]})["heldFen"] == 1
    else:
        with pytest.raises(CallRejected):
            issue_readiness(**args, sign_readiness=lambda _: pytest.fail("unresolved hold"))
        assert access.view({"id": owner})["heldFen"] == 0


def test_total_window_survives_delivery_and_budget_reread(prepared):
    host, args, access = prepared
    args["window"] = replace(args["window"], ceiling_fen=1)
    issue_readiness(**args, sign_readiness=lambda body: host.sign("system", "readiness", body))
    now = datetime.now(UTC)
    plan = args["plan"]
    event = UsageEvent(
        plan["run"],
        args["owner"],
        now.date().isoformat(),
        host.r["source"],
        host.r["model"],
        "A02",
        plan["request"]["stage"],
        args["window"].rates,
        120,
        5,
        12,
        108,
    )
    envelope = {"schema": "AQS.T12.AccountUsage.1", "usage": asdict(event)}
    assert receive_delivery(args["root"], host.sign("system", "usage", envelope), trusted_plan=plan)
    assert access.view({"id": args["owner"]})["remainingFen"] == 4
    with pytest.raises(CallRejected):
        issue_readiness(**another(host, args), sign_readiness=lambda _: pytest.fail("second grant"))
    assert access.view({"id": args["owner"]})["heldFen"] == 0
