"""Offline checks of the installed execution operator, no Docker invocations."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from poc.model_gateway.call_gate import CallRejected
from scripts import t12_operator as op

VOLUMES = {
    k: "aqs-t12-test-" + k
    for k in ("account", "registry", "inbox", "ledger", "authority", "history")
}


def test_v33_t12_issuer_has_no_credentials_and_execute_has_no_authority():
    for action in ("new", "observe", "proof", "publish", "ready", "usage"):
        args = op.worker_args(action, VOLUMES)
        mounts = [v for v in args if v.startswith("type=volume")]
        assert "--network=none" in args and "--read-only" in args and "--pull=never" in args
        assert not (
            any("dst=/authority," in x for x in mounts) and any("dst=/data," in x for x in mounts)
        )
        assert all("readonly" in x for x in mounts if "dst=/data," in x or "dst=/history," in x)
        assert ("--cap-add=CHOWN" in args) == (action == "new")
    with pytest.raises(CallRejected):
        op.worker_args("execute", VOLUMES)
    args = op.host_args("execute", VOLUMES)
    assert args[0] == "create" and "AQS_T12_RELAY=STDIO_V1" in args
    assert "--network=none" in args and not any("authority" in x for x in args)
    assert sum(x.startswith("type=volume") for x in args) == 4
    assert sum(x.startswith("type=volume") and "readonly" in x for x in args) == 3
    with pytest.raises(CallRejected):
        op.host_args("exec", VOLUMES)
    assert "AQS_T12_RELAY=STDIO_V1" not in op.host_args("init", VOLUMES)


def test_v33_t12_tariff_and_expiration():
    at = lambda h: datetime(2026, 12, 25, h, tzinfo=UTC)
    assert op.tariff(at(0)).tariff_end == at(1)
    assert op.tariff(at(1)).rates.miss == 200
    assert op.tariff(at(4)).rates.miss == 100
    assert op.tariff(at(7)).rates.output == 800
    assert op.tariff(at(10)).rates.output == 400
    assert op.tariff(at(10)).ceiling_fen == 1
    with pytest.raises(CallRejected):
        op.tariff(datetime(2027, 1, 1, tzinfo=UTC))


def test_v33_t12_runtime_build_context_separates_signer():
    root = Path(__file__).resolve().parents[2] / "infrastructure/t12"
    assert "t12_issuer" not in (root / "Dockerfile").read_text()
    assert (root / "Issuer.Dockerfile.dockerignore").read_text().splitlines() == [
        "**",
        "!scripts/t12_issuer.py",
        "!scripts/t12_enroll_agent.py",
    ]
    assert "scripts.t12_issuer" in (root / "Issuer.Dockerfile").read_text()


def test_v33_t12_receipt_maps_provider_split_to_workspace(monkeypatch, tmp_path):
    from poc.model_gateway.research_roles import _encode
    from scripts.t12_issuer import _seal

    key = op.Ed25519PrivateKey.generate()
    reg = {"system": op.e.pub(key), "anchor": {}}
    facts = {"usage": {"input_tokens": 47, "output_tokens": 16, "hit": 7, "miss": 40}}
    plan = {
        "registry": {"rates": {"version": "fixture", "hit": 2, "miss": 100, "output": 400}},
        "run": "c" * 32,
    }
    outcome = {
        "outcome": "VALID_ROLE",
        "state": "SETTLED",
        "price_version": "fixture",
        "input_tokens": 47,
        "output_tokens": 16,
        "cache_hit_tokens": 7,
        "cache_miss_tokens": 40,
        "estimated_micro_fen": 10414,
        "budget_minor": 1,
        "actual_minor": None,
        "response_digest": "a" * 64,
        "service_id": "test-0001",
    }
    seen = []
    monkeypatch.setattr(
        op,
        "_host",
        lambda cmd, v: (
            facts
            if cmd == "receipt"
            else {"control": "STOPPED", "phase": "CLAIMED", "run": plan["run"]}
        ),
    )
    monkeypatch.setattr(op, "_worker", lambda cmd, v, anchor, doc: _seal(key, "usage", doc).hex())
    monkeypatch.setattr(op.ui, "private_write", lambda *_: None)
    monkeypatch.setattr(
        op, "receive_delivery", lambda root, doc, trusted_plan: seen.append(doc) or True
    )
    result = op._archive(tmp_path, tmp_path, reg, {}, plan, outcome)
    assert result["usage"] == "RECORDED" and len(seen) == 1 and b"test-0001" not in _encode(result)
    for k in ("cache_hit_tokens", "output_tokens", "estimated_micro_fen"):
        with pytest.raises(CallRejected):
            op._archive(tmp_path, tmp_path, reg, {}, plan, {**outcome, k: 2})
    assert len(seen) == 1


def test_v33_t12_operator_rejects_unattended_or_offline_call(monkeypatch):
    monkeypatch.setattr(op.consent, "_attached", lambda: False)
    with pytest.raises(CallRejected):
        op._execute(*([None] * 7))
    monkeypatch.setattr(op.consent, "_attached", lambda: True)
    monkeypatch.setenv("LAB_OFFLINE", "1")
    with pytest.raises(CallRejected):
        op._execute(*([None] * 7))


def test_v33_t12_operator_reopens_only_same_unsigned_draft(monkeypatch, tmp_path):
    """A cancelled login may reopen the same draft. Consent permanently closes this entry."""
    from datetime import timedelta

    start = datetime(2026, 12, 25, 2, 1, tzinfo=UTC)
    window = op.tariff(start)
    now = start + timedelta(minutes=2)
    registry = {"valid_until": window.deadline.isoformat(), "peer": "1.1.1.1"}
    draft = {"registry": registry, "run": "a" * 32}
    proof = b"test-document"
    saved = {"plan": draft, "installation": proof.hex(), "starts": start.isoformat()}
    for entry in ("deployment.dpapi", "requester.dpapi", "draft.dpapi"):
        (tmp_path / entry).touch()
    monkeypatch.setattr(op.ui, "read_user", lambda path: saved)
    state = {
        "run": draft["run"],
        "phase": "DRAFT",
        "control": "STOPPING",
        "approval_id": None,
        "fence": 0,
    }
    monkeypatch.setattr(
        op, "_host", lambda action, vols: state if action == "status" else pytest.fail(action)
    )
    assert op._resume_unsigned(tmp_path, {}, now) == (draft, proof, registry, window)
    with pytest.raises(CallRejected):
        op._resume_unsigned(tmp_path, {}, window.deadline)
    state["phase"] = "PENDING"
    with pytest.raises(CallRejected):
        op._resume_unsigned(tmp_path, {}, now)
    state["phase"] = "DRAFT"
    (tmp_path / "consent.dpapi").touch()
    with pytest.raises(CallRejected):
        op._resume_unsigned(tmp_path, {}, now)


@pytest.mark.parametrize("event", ["cancel", "expired", "changed", "no_memory", "timeout", "ok"])
def test_v33_t12_one_attempt_requires_same_owner_container_and_capacity(
    tmp_path, monkeypatch, event
):
    from datetime import timedelta

    key = op.Ed25519PrivateKey.generate()
    reg = {"anchor": {"requester": op.e.pub(key)}}
    r = {
        "peer": "1.1.1.1",
        "timeout_seconds": 30,
        "valid_until": (
            datetime.now(UTC) + timedelta(seconds=10 if event == "expired" else 300)
        ).isoformat(),
    }
    draft = {"run": "b" * 32, "registry": r}
    log = []

    def confirm(*args):
        if event == "cancel":
            raise CallRejected("cancelled")
        return op._user_sign(key, "request", op._encode(draft))

    def prepare(*args):
        (tmp_path / "submitted.dpapi").touch()
        return "9" * 64, {"id": 1}

    def check(*args):
        log.append("check")
        if event == "no_memory" and log.count("check") == 2:
            raise CallRejected("capacity")

    def isolate(command):
        assert command == ["start", "-a", "-i", "9" * 64]
        log.append("start")
        return object()

    def exchange(proc, peer, seconds):
        assert peer == r["peer"] and seconds == 30
        log.append("relay")
        if event == "timeout":
            raise CallRejected("deadline")
        return {"state": "SETTLED"}

    monkeypatch.setattr(op, "_confirm", confirm)
    monkeypatch.setattr(op, "_engine", check)
    monkeypatch.setattr(op, "_prepare", prepare)
    monkeypatch.setattr(op.ui, "private_write", lambda path, data: path.touch(exist_ok=False))
    monkeypatch.setattr(op, "_description", lambda cid: {"id": 2 if event == "changed" else 1})
    monkeypatch.setattr(op, "_audit", lambda _: None)
    monkeypatch.setattr(op.checks, "_runtime", lambda info, audit: info)
    monkeypatch.setattr(op, "_limit", lambda *args: log.append("limit"))
    monkeypatch.setattr(op, "_relay", isolate)
    monkeypatch.setattr(op.relay, "relay", exchange)
    monkeypatch.setattr(op, "_withdraw", lambda *args: log.append("withdraw"))
    monkeypatch.setattr(op, "_archive", lambda *args: log.append("archive"))
    args = (tmp_path, "fixture", {}, tmp_path, reg, {}, draft, b"", r, None)
    if event == "ok":
        op._attend(*args)
        assert log == ["check", "limit", "check", "start", "relay", "archive"]
    else:
        with pytest.raises(CallRejected):
            op._attend(*args)
        assert log.count("start") == log.count("relay") == int(event == "timeout")
        assert log.count("withdraw") == int(event in {"changed", "no_memory", "timeout"})
        assert "archive" not in log
    assert (tmp_path / "consent.dpapi").exists() == (event not in {"cancel", "expired"})
