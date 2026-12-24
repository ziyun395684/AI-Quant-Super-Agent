"""T12 two-principal policy, isolated account configuration and signed revocation."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from poc.dashboard.model_config_service import build_model_config_service
from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.research_roles import _encode, _load
from poc.model_gateway.x02_protocol import digest
from poc.security.authz import Action, AuthorizationDenied, Principal, Role, ServerAuthorizer
from poc.security.model_secret_store import LocalModelSecretStore
from poc.security.workspace_vault import WorkspaceVault, create_vault

from . import test_x02_station as legacy

host_lab = legacy.host_lab
flash = legacy.flash


class UserStation(legacy.Station):
    """Only ephemeral credentials and a private test endpoint. No old credential fallback."""

    def __init__(self, flash, tmp_path, *, metered=False, account_id="a" * 32):
        super().__init__(flash, tmp_path)
        self.keys["system"] = self.keys.pop("auditor")
        del self.keys["approver"]
        if not metered:
            del self.keys["meter"]
        self.registry.update(
            schema="AQS.T12.Host.2",
            account_id=account_id,
            keys={k: v.public_key().public_bytes_raw().hex() for k, v in self.keys.items()},
        )
        self.save()
        config = self.root / "config"
        create_vault(config)
        owner = config / "owners" / account_id
        vault = WorkspaceVault(
            owner / ".secrets", account_id, LocalModelSecretStore(config / ".secrets")
        )
        self.service = build_model_config_service(owner / "models.sqlite3", secrets=vault)
        self.service.update_role("A02", **flash.config, api_key="workspace-test-only")

    def sign_approval(self):
        self.stage("system", "readiness", self.audit)

    def database(self):
        return sqlite3.connect(self.root / "state" / "authority.sqlite3")


@pytest.fixture
def user_station(flash, tmp_path):
    return UserStation(flash, tmp_path)


@pytest.mark.parametrize("metered", [False, True])
def test_v33_t12_two_principals_and_exact_account_binding(flash, tmp_path, metered):
    host = UserStation(flash, tmp_path, metered=metered)
    host.approve()
    owner = host.registry["account_id"]
    assert host.plan["schema"] == "AQS.T12.Host.2"
    assert host.plan["user_authorization"] == {
        "account_id": owner,
        "confirm_single_service_recovery": True,
        "operation_mode": "APPROVAL",
        "metering": "INDEPENDENT_BILL" if metered else "PROVIDER_USAGE",
    }
    assert not (host.inbox / "approve.json").exists()
    assert owner in flash.req.actor
    assert owner in dict(flash.req.scopes)["project"]
    assert host.plan["generation_binding"] == host.service.credential_generation(
        host.service.get_role("A02")
    )
    with closing(host.database()) as db:
        user, approver, evidence, state = db.execute(
            "SELECT requester,decision_actor,decision_evidence,approval_state "
            "FROM bound_approval_records"
        ).fetchone()
        assert state == "APPROVED" and user == flash.req.actor
        assert approver == "system-" + digest(bytes.fromhex(host.registry["keys"]["system"]))
        assert evidence == digest((host.inbox / "readiness.json").read_bytes())
    with pytest.raises(CallRejected):
        host.do("approve")
    assert not flash.requests


@pytest.mark.parametrize(
    "failure", ["shared", "shared_meter", "legacy", "extra", "owner", "other", "version", "missing"]
)
def test_v33_t12_strict_policy_and_no_fallback(user_station, failure):
    host = user_station
    keys = host.registry["keys"]
    if failure == "shared":
        keys["system"] = keys["requester"]
    elif failure == "shared_meter":
        keys["meter"] = keys["system"]
    elif failure == "legacy":
        host.registry.pop("schema")
    elif failure == "extra":
        keys["approver"] = keys["requester"]
    elif failure == "owner":
        host.registry["account_id"] = "../other"
    elif failure == "other":
        host.registry["account_id"] = "b" * 32
    elif failure == "version":
        host.registry["schema"] = "AQS.T12.Host.1"
    elif failure == "missing":
        with closing(sqlite3.connect(host.service.database)) as db:
            db.execute("DELETE FROM role_model_key_versions")
            db.commit()
    host.save()
    with pytest.raises(CallRejected):
        host.do("init")
    assert not host.flash.requests


@pytest.mark.parametrize("failure", ["other", "system", "cap", "expiry", "meter", "confirm"])
def test_v33_t12_unsigned_plan_changes_never_authorized(user_station, failure):
    host = user_station
    plan = host.do("init")
    if failure == "other":
        plan["registry"]["account_id"] = "b" * 32
    elif failure == "cap":
        plan["registry"]["limit_fen"] += 1
    elif failure == "expiry":
        plan["registry"]["valid_until"] = (datetime.now(UTC) + timedelta(minutes=6)).isoformat()
    elif failure == "meter":
        plan["user_authorization"]["metering"] = "INDEPENDENT_BILL"
    elif failure == "confirm":
        plan["user_authorization"]["confirm_single_service_recovery"] = False
    host.stage("system" if failure == "system" else "requester", "request", plan)
    with pytest.raises(CallRejected):
        host.do("submit")
    assert host.do("status")["phase"] == "DRAFT"
    assert not host.flash.requests


@pytest.mark.parametrize(
    "failure", ["self", "incomplete", "wrong_run", "unpassed", "withheld", "future", "digest"]
)
def test_v33_t12_user_cannot_supply_system_validation(user_station, failure):
    host = user_station
    host.submit()
    if failure == "incomplete":
        del host.audit["checks"]["independent_audit"]
    elif failure == "wrong_run":
        host.audit["approval_id"] = "0" * 32
    elif failure == "unpassed":
        host.audit["checks"]["budget_resources"]["passed"] = False
    elif failure == "future":
        host.audit["observed_at"] = (datetime.now(UTC) + timedelta(minutes=2)).isoformat()
    elif failure == "digest":
        host.audit["checks"]["independent_audit"]["artifact_sha256"] = "+" + "1" * 63
    host.stage("requester" if failure == "self" else "system", "readiness", host.audit)
    if failure == "withheld":
        (host.inbox / "readiness.json").unlink()
    with pytest.raises(CallRejected):
        host.do("approve")
    assert host.do("status")["control"] == "STOPPED"
    assert host.do("status")["phase"] == "PENDING"
    with closing(host.database()) as db:
        assert db.execute("SELECT approval_state FROM bound_approval_records").fetchone() == (
            "PENDING",
        )
    assert not host.flash.requests


@pytest.mark.parametrize("failure", ["account", "generation", "meter", "stop", "evidence"])
def test_v33_t12_recheck_before_dispatch(user_station, failure):
    host = user_station
    host.approve()
    if failure == "account":
        host.registry["account_id"] = "b" * 32
        host.save()
    elif failure == "generation":
        host.service.secrets.put("role-model-A02", "new-synthetic-credential")
    elif failure == "meter":
        host.registry["keys"]["meter"] = "c" * 64
        host.save()
    elif failure == "stop":
        host.stage("requester", "stop", {"run": host.plan["run"]})
        result = host.do("stop")
        assert result["phase"] == "REVOKED" and result["control"] != "RUNNING"
    elif failure == "evidence":
        with closing(host.database()) as db:
            record = _load(db.execute("SELECT record FROM t12_host").fetchone()[0])
            record["audit"]["checks"]["independent_audit"]["artifact_sha256"] = "1" * 64
            db.execute("UPDATE t12_host SET record=?", (_encode(record),))
            db.commit()
    with pytest.raises(CallRejected):
        host.do("execute")
    assert not host.flash.requests


def test_v33_t12_system_has_no_ambient_privileges():
    validator = Principal("system-test", Role.T12_SYSTEM, "credential")
    ordinary = ServerAuthorizer(lambda token: validator)
    for action in Action:
        with pytest.raises(AuthorizationDenied):
            ordinary.require("credential", action)


def test_v33_t12_verified_system_actions_only_during_arming(user_station, monkeypatch):
    from poc.model_gateway.x02_authority import Authority

    original = Authority._arm
    checked = []

    def verify_scope(authority, token):
        identities = authority.identities
        for action in Action:
            if action in (
                Action.APPROVE_AUTHORIZATION,
                Action.RECOVER_GLOBAL_RUN,
                Action.CHANGE_GLOBAL_MODE,
            ):
                assert identities.require(token, action).role == Role.T12_SYSTEM
            else:
                with pytest.raises(AuthorizationDenied):
                    identities.require(token, action)
        result = original(authority, token)
        with pytest.raises(CallRejected):
            identities.require(token, Action.APPROVE_AUTHORIZATION)
        checked.append(True)
        return result

    monkeypatch.setattr(Authority, "_arm", verify_scope)
    user_station.approve()
    assert checked == [True]


def test_v33_t12_only_owner_can_withdraw_exact_run(user_station):
    host = user_station
    host.approve()
    for signer, run in (("requester", "b" * 32), ("system", host.plan["run"])):
        host.stage(signer, "stop", {"run": run})
        with pytest.raises(CallRejected):
            host.do("stop")
        assert host.do("status")["phase"] == "READY"
    host.stage("requester", "stop", {"run": host.plan["run"]})
    assert host.do("stop")["phase"] == "REVOKED"
    assert not host.flash.requests


def test_v33_t12_revocation_wins_during_arming(user_station, monkeypatch):
    from poc.security.application import SafetyControlApplication

    host = user_station
    host.submit()
    host.stage("requester", "stop", {"run": host.plan["run"]})
    original = SafetyControlApplication.switch_global_mode
    stops = []

    def stop_now(app, *args, **kwargs):
        stops.append(host.do("stop")["phase"])
        return original(app, *args, **kwargs)

    monkeypatch.setattr(SafetyControlApplication, "switch_global_mode", stop_now)
    with pytest.raises(CallRejected):
        host.do("approve")
    assert stops == ["REVOKED"]
    assert host.do("status")["control"] != "RUNNING"
    with pytest.raises(CallRejected):
        host.do("execute")
    assert not host.flash.requests


@pytest.mark.parametrize("fault", ["legacy", "other", "extra_role", "writable_secret"])
def test_v33_t12_reject_excessive_mounts(tmp_path, monkeypatch, fault):
    """Shape-only rejection checks with empty stand-ins, no actual containers or secrets."""
    from poc.model_gateway import x02_registration as registration

    owner = "a" * 32
    config = tmp_path / "config"
    credential = config / "owners" / owner / ".secrets" / "role-model-A02.secret"
    master = config / ".secrets" / "accounts-v1.secret"
    for file in (credential, master):
        file.parent.mkdir(parents=True)
        file.touch()
    (credential.parent.parent / "models.sqlite3").touch()
    if fault == "legacy":
        (config / "model-config.sqlite3").touch()
    elif fault == "other":
        (config / "owners" / ("b" * 32)).mkdir()
    elif fault == "extra_role":
        (credential.parent / "role-model-A01.secret").touch()

    def mount(path):
        return SimpleNamespace(f_flag=0 if path == master and fault == "writable_secret" else 1)

    monkeypatch.setattr(registration, "os", SimpleNamespace(ST_RDONLY=1, statvfs=mount))
    layout = registration.Layout(tmp_path, config, tmp_path, tmp_path, True)
    with pytest.raises(CallRejected):
        layout._check_account_mount(owner)
