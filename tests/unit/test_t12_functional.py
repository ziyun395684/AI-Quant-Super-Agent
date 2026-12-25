"""New, independently authorized T12 functional checks. Synthetic fixtures only."""

import os
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest

from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.x02_execution_review import review_frozen
from poc.model_gateway.x02_host import USAGE_BASIS, ProbeTarget
from poc.model_gateway.x02_rebinding import installation_payload
from poc.model_gateway.x02_registration import Layout, make_plan
from scripts import t12_operator as op
from scripts.t12_review import budget
from scripts.t12_workspace_precheck import account_binding

from . import test_t12_execution_review as review
from . import test_t12_unknown as unknown
from . import test_workspace_access as wa

site = unknown.site
prepared = unknown.prepared
stopped = unknown.stopped
installed = review.installed
window = review.window
native = pytest.mark.skipif(os.name != "nt", reason="Windows installation")


@pytest.mark.parametrize("available,tokens,fen", [(1, 738, 1), (2, 1988, 2), (50, 8192, 7)])
def test_reuse_installation_without_editing_its_limits(installed, window, available, tokens, fen):
    h, pins, record, _ = installed
    window = replace(window, functional=True)
    r = review.build(installed, window, remaining_fen=available)
    assert r["verification_tokens"] == tokens and r["limit_fen"] == fen
    assert r["custody"] == pins["custody"] and pins["custody"]["max_output_tokens"] == 256
    proof = installation_payload(h.root, pins, record, r, current_origin=lambda: h.origin)
    signed = op.issuer.prove(h.keys["system"], record, r, proof)
    assert op.verify_document(signed, r["keys"]["system"], "installed") == proof
    with pytest.raises(CallRejected):
        op.issuer.prove(h.keys["system"], record, dict(r, limit_fen=fen + 1), proof)
    service = Layout(h.root, h.root, h.root, h.root, False).service(r)
    target = ProbeTarget.register_flash(
        service,
        revision=1,
        peer=r["peer"],
        source=r["source"],
        rates=window.rates,
        basis=USAGE_BASIS,
        verification_tokens=tokens,
    )
    target.verify_config(service)
    plan = make_plan(SimpleNamespace(read_registry=lambda: r, target=lambda _: target))
    assert plan["request"]["max_output_tokens"] == tokens
    args = {
        "registry": r,
        "installation": signed,
        "window": window,
        "current_origin": lambda: h.origin,
        "remaining_fen": available,
    }
    report = review_frozen(plan, **args)
    assert report["limit_fen"] == fen and report["authorized"] is False
    for kw in (
        {"window": replace(window, functional=False)},
        {"remaining_fen": fen - 1},
        {"registry": dict(r, verification_tokens=tokens + 1)},
    ):
        with pytest.raises(CallRejected):
            review_frozen(plan, **{**args, **kw})


@native
def test_previous_unknown_keeps_full_hold_and_only_new_request_can_reserve(stopped):
    args, access, _, _, _, _, _, _ = stopped
    w = replace(args["window"], functional=True)
    owner, root = args["owner"], args["root"]
    meta = account_binding(root, owner)
    origin = args["plan"]["registry"]["custody"]["origin"]
    original = args["plan"]["run"]
    with pytest.raises(CallRejected):
        budget(root, owner, meta, w)
    result = op._run("reconcile-unknown")
    assert result["state"] == "UNKNOWN" and result["retry"] is False
    with pytest.raises(CallRejected):
        budget(root, owner, meta, args["window"])
    quote = budget(root, owner, meta, w)
    assert quote["remaining_fen"] == quote["window_remaining_fen"] == 4
    assert quote["output_limit"] > 256
    for run, amount in ((original, 1), (uuid4().hex, 5)):
        with pytest.raises(CallRejected):
            access.reserve(owner, origin, run, amount, window=w)
    access.reserve(owner, origin, uuid4().hex, 1, window=w)
    with pytest.raises(CallRejected):
        access.reserve(owner, origin, uuid4().hex, 1, window=w)
    state = access.view({"id": owner})
    assert state["heldFen"] == 2 and state["usedFen"] is None
    assert op._run("result") == result


@pytest.mark.parametrize(
    "bad", ["task", "owner", "month", "role", "source", "tokens", "review", "price", "model"]
)
@native
def test_unmatched_unknown_never_unlocks_budget(stopped, bad):
    args, access, *_ = stopped
    op._run("reconcile-unknown")
    w = replace(args["window"], functional=True)
    with access.library.transaction() as db:
        changes = {
            "task": "task='else'",
            "owner": "ownerId='other'",
            "month": "day='2020-01-01'",
            "role": "role='A03'",
            "source": "source='TEST_TRANSPORT'",
            "model": "model='other'",
            "tokens": "inputTokens=1",
            "price": "priceVersion=NULL",
        }
        if bad == "review":
            db.execute("DELETE FROM personal_model_review")
        else:
            db.execute("UPDATE model_usage SET " + changes[bad])
    with pytest.raises(CallRejected):
        budget(args["root"], args["owner"], account_binding(args["root"], args["owner"]), w)


wa_site = wa.site


class TestSavedKey:
    def test_budget_only_edit_keeps_high_config_and_same_key_version(self, wa_site):
        c, _, a, _, path = wa_site
        settings = {
            "provider": "deepseek",
            "model": "deepseek-flash",
            "base_url": "https://api.deepseek.com",
            "api_key": wa.KEY,
            "enabled": True,
            "max_tokens": 4096,
            "timeout_seconds": 30,
        }
        wa.api.action(c, "PUT", wa.api.MODELS + "/A02", a["token"], settings).raise_for_status()
        old = wa.status(c, a)
        saved = wa.api.action(
            c,
            "POST",
            wa.URL,
            a["token"],
            {"monthFen": 200, "version": old["version"], "revision": old["revision"]},
        )
        assert saved.status_code == 200 and saved.json()["revision"] == old["revision"]
        assert saved.json()["hasKey"] and wa.KEY not in saved.text
        from poc.dashboard.model_access import model_service

        assert model_service(path, a["user"]).get_role("A02").max_tokens == 4096


@native
def test_new_review_after_unknown_through_provider_and_account(
    stopped, prepared, tmp_path, monkeypatch
):
    """No internet. Match a fresh grant, TLS reply, estimate and signed account usage."""
    import json
    from dataclasses import asdict
    from datetime import UTC, datetime

    from poc.dashboard.t12_readiness import issue_readiness
    from poc.model_gateway.usage import UsageEvent
    from poc.model_gateway.x02_protocol import REF
    from poc.model_gateway.x02_provider import verify_reply
    from poc.model_gateway.x02_registration import request_for

    from . import test_t12_flow as flow
    from . import test_t12_relay as tls
    from . import test_t12_window as checks

    h, args, access = prepared
    original = op._run("reconcile-unknown")
    assert original["reserved_fen"] == 1
    owner, root = args["owner"], args["root"]
    window = replace(args["window"], functional=True)
    limits = budget(root, owner, account_binding(root, owner), window)
    assert limits["output_limit"] == 8192 and limits["single_limit_fen"] == 2
    r = dict(h.r, verification_tokens=8192, limit_fen=2)
    service = Layout(h.root, h.root, h.root, h.root, False).service(r)
    proof = h.sign("system", "installed", op.c._installed(h.root, r))
    target = ProbeTarget.register_flash(
        service,
        revision=1,
        peer=r["peer"],
        source=r["source"],
        rates=window.rates,
        basis=USAGE_BASIS,
        verification_tokens=8192,
    )
    plan = make_plan(SimpleNamespace(read_registry=lambda: r, target=lambda _: target))
    pending = checks.another(
        h,
        dict(
            args, plan=plan, window=window, trusted_registry=r, installation=proof, remaining_fen=4
        ),
    )
    draft = pending["plan"]
    assert draft["run"] != args["plan"]["run"]
    assert draft["request"]["message_digest"] != args["plan"]["request"]["message_digest"]
    issue_readiness(**pending, sign_readiness=lambda body: h.sign("system", "readiness", body))
    op._limit(root, owner, draft)
    assert access.view({"id": owner})["heldFen"] == 3
    req = request_for(draft)
    body = json.dumps(
        {
            "id": "synthetic-long",
            "object": "chat.completion",
            "model": r["model"],
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {
                        "role": "assistant",
                        "content": " " * 4300 + json.dumps({"ref": REF, "method": "MOMENTUM"}),
                    },
                }
            ],
            "usage": {
                "prompt_tokens": 50,
                "completion_tokens": 5010,
                "total_tokens": 5060,
                "prompt_cache_hit_tokens": 40,
                "prompt_cache_miss_tokens": 10,
            },
        }
    ).encode()
    monkeypatch.setattr(tls, "TARGET", replace(tls.TARGET, functional=True, output_limit=8192))
    _, raw = flow._tls_response(tmp_path, monkeypatch, body)
    facts = verify_reply(raw, req, None, flash_rates=window.rates, estimate_only=True)
    assert facts["decision"] and facts["output_tokens"] == 5010
    result = dict(
        tls.settled(),
        intent=req.intent_key,
        price_version=window.rates.version,
        input_tokens=50,
        output_tokens=5010,
        cache_hit_tokens=40,
        cache_miss_tokens=10,
        estimated_micro_fen=window.rates.micro_fen(40, 10, 5010),
        budget_minor=2,
    )
    wire = json.dumps(result).encode() + b"\n"
    with pytest.raises(CallRejected):
        op.relay._result(wire, 0, op.relay.LIVE, True)
    result = op.relay._result(wire, 0, op.relay.LIVE, True, 8192)
    now = datetime.now(UTC)
    event = UsageEvent(
        draft["run"],
        owner,
        now.date().isoformat(),
        r["source"],
        r["model"],
        "A02",
        req.stage,
        window.rates,
        50,
        5010,
        40,
        10,
    )
    delivery = {"schema": "AQS.T12.AccountUsage.1", "usage": asdict(event)}
    control = {
        "control": "STOPPED",
        "phase": "CLAIMED",
        "run": draft["run"],
        "fence": 2,
        "approval_id": pending["pending"]["approval_id"],
    }
    monkeypatch.setattr(
        op, "_host", lambda action, v: {"status": control, "receipt": delivery}[action]
    )
    monkeypatch.setattr(
        op.ui, "read_user", lambda path: {"plan": draft, "pending": pending["pending"]}
    )
    writes = []
    monkeypatch.setattr(op.ui, "private_write", lambda path, obj: writes.append(obj))
    out = op._archive(root, tmp_path, stopped[3], {}, draft, result)
    assert writes == [out] and out["usage"] == "RECORDED" and out["output_tokens"] == 5010
    assert access.view({"id": owner})["heldFen"] == 1
    assert budget(root, owner, account_binding(root, owner), window)["remaining_fen"] == 2


def test_functional_execution_has_its_own_immutable_directory(tmp_path):
    first = tmp_path / "t12-host2-execution-261225"
    first.mkdir()
    assert op._active_folder(tmp_path) == first
    with pytest.raises(CallRejected):
        op._next_folder(first)
    folder = tmp_path / "t12-host2-verification-000001"
    folder.mkdir()
    assert op._active_folder(tmp_path) == folder
    (tmp_path / "t12-host2-verification-000003").mkdir()
    with pytest.raises(CallRejected):
        op._active_folder(tmp_path)


@native
def test_prepare_only_reuses_key_keeps_old_files_and_takes_no_grant(stopped, monkeypatch):
    from datetime import UTC, datetime

    args, access, previous, _, _, _, saved, _ = stopped
    op._run("reconcile-unknown")
    before = sorted(p.name for p in previous.iterdir())
    root, owner = args["root"], args["owner"]
    monkeypatch.setattr(op, "_verify_binding", lambda *a: None)
    # A fresh request starts after the old one. An overlapping two-fen
    # window must still carry the previous one-fen reservation.
    shared = replace(args["window"], functional=True, ceiling_fen=2)
    overlap = budget(root, owner, account_binding(root, owner), shared)
    assert overlap["window_remaining_fen"] == 1 and overlap["output_limit"] == 3976
    monkeypatch.setattr(op, "tariff", lambda start: replace(args["window"], starts=start))
    verified = []
    monkeypatch.setattr(op, "_verify_functional_release", verified.append)

    def prepare(actual, uid, receipt, folder):
        assert (actual, uid) == (root, owner) and not folder.exists()
        assert folder.name == "t12-host2-verification-000001"
        folder.mkdir()
        return {"authorized": False, "calls_sent": 0}

    monkeypatch.setattr(op, "_provision", prepare)
    result = op._run("prepare-functional")
    assert verified == [owner] and not result["authorized"] and result["calls_sent"] == 0
    assert result["output_limit"] == 8192 and result["limit_fen"] == 2
    assert access.view({"id": owner})["heldFen"] == 1
    assert sorted(p.name for p in previous.iterdir()) == before
    assert saved["result"]["state"] == "UNKNOWN"
    fresh = op._active_folder(previous.parent)
    assert op._window(fresh, datetime.now(UTC)).functional
    with pytest.raises(CallRejected):
        op._run("prepare-functional")


def test_version_check_checks_both_images_without_mounts(monkeypatch):
    import json
    import subprocess
    import sys

    monkeypatch.setattr(op.ui, "volumes", lambda _: {"account": "fixture"})
    monkeypatch.setattr(op, "_audit", lambda vols: None)
    seen = []

    def run(cmd, paths):
        assert "--network=none" in cmd and not any("mount" in part for part in cmd)
        seen.append(cmd[cmd.index("--entrypoint") + 2])
        out = subprocess.check_output(
            [sys.executable, "-I", "-B", "-c", cmd[-1]], input=json.dumps(paths).encode()
        )
        return json.loads(out)

    monkeypatch.setattr(op, "_call", run)
    op._verify_functional_release("synthetic")
    assert seen == [op.HOST, op.ISSUER]
    monkeypatch.setattr(op, "_call", lambda cmd, paths: [])
    with pytest.raises(CallRejected):
        op._verify_functional_release("synthetic")


@pytest.mark.parametrize("available", [0, -1, True])
def test_no_money_no_plan(installed, window, available):
    with pytest.raises(CallRejected):
        review.build(installed, replace(window, functional=True), remaining_fen=available)


def test_smaller_limit_and_legacy_remain_restricted(window):
    from poc.model_gateway.x02_execution_review import output_for, single_cost

    assert output_for(replace(window, functional=True), 100, 500) == 100
    with pytest.raises(CallRejected):
        single_cost(window, 257, 500)
    with pytest.raises(CallRejected):
        single_cost(replace(window, functional=True), 8193, 500)


@native
def test_prior_month_unknown_is_covered_and_only_one_new_plan_can_win(stopped):
    from concurrent.futures import ThreadPoolExecutor

    args, access, *_ = stopped
    op._run("reconcile-unknown")
    owner, root = args["owner"], args["root"]
    w = replace(args["window"], functional=True)
    origin = args["plan"]["registry"]["custody"]["origin"]
    with access.library.transaction() as db:
        db.execute("UPDATE model_usage SET day='2025-05-01'")
        db.execute("UPDATE personal_model_holds SET month='2025-05'")
        db.execute(
            "UPDATE personal_model_review SET reserved_at='2025-05-01T12:00:00.000000+00:00'"
        )
    quote = budget(root, owner, account_binding(root, owner), w)
    assert quote["remaining_fen"] == 4 and quote["window_remaining_fen"] == 5

    def attempt(run):
        try:
            access.reserve(owner, origin, run, 2, window=w)
            return True
        except CallRejected:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(attempt, [uuid4().hex, uuid4().hex])) == [False, True]


@pytest.mark.parametrize("raw", [0, True, 8193, "8192"])
def test_registry_rejects_invalid_functional_quota(installed, window, raw):
    from poc.model_gateway.x02_registration import registry_schema

    r = review.build(installed, replace(window, functional=True))
    with pytest.raises(CallRejected):
        registry_schema(dict(r, verification_tokens=raw))


def test_response_budget_bound_is_independent_of_the_hold():
    from scripts.t12_operator import _unknown_result

    assert _unknown_result(7)["reserved_fen"] == 7
    with pytest.raises(CallRejected):
        _unknown_result(True)


@pytest.mark.parametrize("changed", [False, True])
def test_dispatch_only_forwards_the_signed_functional_limit(monkeypatch, tmp_path, changed):
    target = {"verification_tokens": 8192, "peer": "1.1.1.1", "timeout_seconds": 30}
    draft = {"registry": target, "request": {"max_output_tokens": 4096 if changed else 8192}}
    log = []
    monkeypatch.setattr(op, "STAGE", "precheck")
    monkeypatch.setattr(op, "_prepare", lambda *a: ("container", {"id": 1}))
    monkeypatch.setattr(op, "_description", lambda *a: {"id": 1})
    monkeypatch.setattr(op, "_audit", lambda *a: None)
    monkeypatch.setattr(op.checks, "_runtime", lambda x, y: x)
    monkeypatch.setattr(op, "_limit", lambda *a: None)
    monkeypatch.setattr(op, "_engine", lambda *a: None)
    monkeypatch.setattr(op, "_relay", lambda cmd: log.append("start"))
    monkeypatch.setattr(op.relay, "relay", lambda *a, output_limit: log.append(output_limit))
    monkeypatch.setattr(op.ui, "private_write", lambda *a: None)
    monkeypatch.setattr(op, "_archive", lambda *a: {"recorded": True})
    args = (tmp_path, "a" * 32, tmp_path, {}, {}, draft, None, target, None, None)
    if changed:
        with pytest.raises(CallRejected):
            op._dispatch(*args)
        assert not log
    else:
        assert op._dispatch(*args) == {"recorded": True}
        assert log == ["start", 8192]
