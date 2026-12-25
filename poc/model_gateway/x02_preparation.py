"""Host.2 preflight and one-way contracts. No issuer, private key or dispatch command."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.flash_billing import FlashRates
from poc.model_gateway.flash_preflight import FLASH_BASES
from poc.model_gateway.research_roles import _encode
from poc.model_gateway.usage import UsageEvent
from poc.model_gateway.x02_authority import _proof
from poc.model_gateway.x02_protocol import CONTEXT, INPUT_BYTES, VERIFICATION_TOKENS, digest
from poc.model_gateway.x02_registration import (
    USER_SCHEMA,
    Layout,
    instant,
    make_plan,
    request_for,
    require,
    snapshot,
    validate_plan_policy,
)
from poc.model_gateway.x02_signatures import verify_document
from poc.model_gateway.x02_station import account_usage
from poc.security.recovery import RecoveryCheck, verify_recovery_evidence


def inspect_host(*, lab_root: Path | None = None, expected_owner: str | None = None) -> dict:
    """Read the registration and configuration metadata without opening the ledger or key."""
    try:
        layout = Layout.locate(lab_root)
        layout.validate()
        plan = make_plan(layout)
        validate_plan_policy(plan)
        require(plan["schema"] == USER_SCHEMA)
        registry = plan["registry"]
        require(registry["model"] == "deepseek-flash")
        if expected_owner is not None or lab_root is None:
            require(registry["account_id"] == expected_owner)
        _validate_request(plan, registry, datetime.now(UTC))
        return {
            "configuration": "MATCH",
            "source": registry["source"],
            "model": registry["model"],
            "revision": registry["revision"],
            "role": "A02",
            "metering": plan["user_authorization"]["metering"],
            "timeout_seconds": registry["timeout_seconds"],
            "max_input_tokens": plan["request"]["max_input_tokens"],
            "max_output_tokens": plan["request"]["max_output_tokens"],
            "state": "WAIT_EXT",
            "real": "NOT_RUN",
            "authorized": False,
            "fee_limit_minor": 0,
            "key_validity": "UNVERIFIED",
            "pricing": "UNVERIFIED",
        }
    except Exception:  # noqa: BLE001 - suppress protected paths and untrusted fields
        raise CallRejected("account preflight unavailable") from None


def _validate_request(plan, registry, now):
    validate_plan_policy(plan)
    require(
        plan["schema"] == USER_SCHEMA
        and _encode(registry) == _encode(plan["registry"])
        and set(plan)
        == {
            "schema",
            "user_authorization",
            "run",
            "registry",
            "generation_binding",
            "request",
            "calls",
            "retries",
            "data",
            "stop_after_attempt",
        }
        and re.fullmatch("[a-f0-9]{32}", plan["run"])
        and re.fullmatch("[a-f0-9]{64}", plan["generation_binding"])
        and type(plan["calls"]) is int
        and plan["calls"] == 1
        and type(plan["retries"]) is int
        and plan["retries"] == 0
        and plan["stop_after_attempt"] is True
        and plan["data"] == "SYNTHETIC"
    )
    start, expiry = instant(registry["valid_from"]), instant(registry["valid_until"])
    require(start <= now < expiry and (expiry - start).total_seconds() <= 1800)
    req = request_for(plan)
    target = snapshot(plan)
    require(
        target.model == "deepseek-flash"
        and type(registry["revision"]) is int
        and registry["revision"] > 0
        and type(registry["timeout_seconds"]) in (int, float)
        and 0 < target.timeout <= 30
        and type(registry["limit_fen"]) is int
        and target.quote.ceiling(req) == registry["limit_fen"] > 0
        and 0 < target.output_limit <= (VERIFICATION_TOKENS if target.functional else 256)
        and dict(req.scopes)
        == {
            "global_daily": now.date().isoformat(),
            "global_monthly": now.strftime("%Y-%m"),
            "project": "x02-" + registry["account_id"],
            "task": "x02-single",
        }
    )
    if target.source == "TEST_TRANSPORT":
        require(
            target.peer == "127.0.0.1"
            and re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}(/v1)?", target.base_url)
        )
    else:
        from poc.model_gateway.x02_channel import _public

        require(
            target.source == "CONTROLLED_HOST"
            and target.base_url in FLASH_BASES
            and _public(target.peer)
        )
    expected = target.prepare(
        actor=req.actor, scopes=req.scopes, fence=1, lease=plan["run"], expires_at=expiry
    )
    require(_encode(expected.metadata()) == _encode(plan["request"]))


def prepare_readiness(
    plan,
    pending,
    request: bytes,
    observations: dict,
    *,
    trusted_registry,
    current_origin=None,
    installation: bytes | None = None,
) -> dict:
    """Independent runner only. Bind its eight verified observations to a single user grant.

    The protected runner supplies actual bytes from its checks and independently registered
    public inputs. The returned payload needs a separate system signature to have any effect.
    """
    try:
        now = datetime.now(UTC)
        _validate_request(plan, trusted_registry, now)
        if trusted_registry["source"] == "CONTROLLED_HOST":
            from poc.model_gateway.x02_custody import verify_installation_record, verify_origin

            verify_origin(trusted_registry, current_origin)
            require(installation is not None)
            verify_installation_record(trusted_registry, installation, plan["generation_binding"])
            require(
                plan["request"]["max_output_tokens"]
                == trusted_registry.get(
                    "verification_tokens", trusted_registry["custody"]["max_output_tokens"]
                )
            )
        signed = verify_document(request, trusted_registry["keys"]["requester"], "request")
        plan_hash = digest(_encode(plan))
        require(
            _encode(signed) == _encode(plan)
            and pending["plan_digest"] == plan_hash
            and re.fullmatch("[a-f0-9]{32}", pending["approval_id"])
            and type(pending["stop_fence"]) is int
            and pending["stop_fence"] == 0
            and set(observations) == {c.value for c in RecoveryCheck}
        )
        stopped = instant(pending["stopped_at"])
        require(instant(trusted_registry["valid_from"]) <= stopped <= now)
        checks = {}
        for name, item in observations.items():
            require(
                item["check"] == name
                and item["passed"] is True
                and item["approval_id"] == pending["approval_id"]
                and item["plan_digest"] == plan_hash
                and stopped <= instant(item["observed_at"]) <= now
                and type(item["evidence"]) is bytes
                and 0 < len(item["evidence"]) <= 1024 * 1024
            )
            checks[name] = {"passed": True, "artifact_sha256": digest(item["evidence"])}
        payload = {
            "approval_id": pending["approval_id"],
            "plan_digest": plan_hash,
            "stop_fence": 0,
            "observed_at": now.isoformat(),
            "valid_until": trusted_registry["valid_until"],
            "checks": checks,
        }
        record = {**pending, "id": pending["approval_id"], "plan": plan, "audit": payload}
        verify_recovery_evidence(_proof(record), expected_fence=0, stopped_at=stopped, now=now)
        return payload
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError, CallRejected):
        raise CallRejected("independent observations not ready") from None


def delivery_payload(*, lab_root: Path | None = None) -> dict:
    """Read the stopped authority. Host-side output for the independent system signer."""
    event = account_usage(lab_root=lab_root)
    return {"schema": "AQS.T12.AccountUsage.1", "usage": asdict(event)}


def verify_delivery(
    raw: bytes, *, owner: str, system_key: str, source: str, output_limit=256
) -> UsageEvent:
    """The receiver pins the owner, expected source and system key outside the delivery."""
    try:
        message = verify_document(raw, system_key, "usage")
        require(
            set(message) == {"schema", "usage"} and message["schema"] == "AQS.T12.AccountUsage.1"
        )
        data = message["usage"]
        event = UsageEvent(**{**data, "rates": FlashRates(**data["rates"])})
        require(
            event.owner == owner
            and event.source == source
            and event.role == "A02"
            and event.model == "deepseek-flash"
            and event.task == CONTEXT.task_id
            and (
                event.input_tokens is None
                or (
                    event.input_tokens <= INPUT_BYTES
                    and event.output_tokens <= output_limit <= VERIFICATION_TOKENS
                )
            )
            and _encode(asdict(event)) == _encode(data)
        )
        return event
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError, CallRejected):
        raise CallRejected("invalid account receipt") from None


def receive_delivery(root: Path, raw: bytes, *, trusted_plan: dict) -> bool:
    """Local worker only. The pinned plan is from the approved archive, never the sender."""
    from poc.dashboard.workspace_console import record_account_usage

    try:
        registry = trusted_plan["registry"]
        event = verify_delivery(
            raw,
            owner=registry["account_id"],
            source=registry["source"],
            system_key=registry["keys"]["system"],
            output_limit=registry.get("verification_tokens", 256),
        )
        # Late synchronization must use the approved execution day, not today's price.
        start = instant(registry["valid_from"])
        day = datetime.fromisoformat(event.day).replace(tzinfo=UTC)
        require(start.date() <= day.date() <= datetime.now(UTC).date())
        _validate_request(trusted_plan, registry, max(start, day))
        request = request_for(trusted_plan)
        require(
            event.event_id == trusted_plan["run"]
            and event.rates == FlashRates(**registry["rates"])
            and (
                event.input_tokens is None
                or (
                    event.input_tokens <= request.max_input_tokens
                    and event.output_tokens <= request.max_output_tokens
                )
            )
        )
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError, CallRejected):
        raise CallRejected("account receipt does not match approved plan") from None
    return record_account_usage(root, event)


def report(owner: str | None, *, lab_root: Path | None = None) -> int:
    """Fixed offline image entry point. Does not create a grant or open an execution channel."""
    try:
        require(type(owner) is str and re.fullmatch("[0-9a-f]{32}", owner))
        result = inspect_host(lab_root=lab_root, expected_owner=owner)
    except CallRejected:
        result = {
            "configuration": "BLOCKED",
            "state": "WAIT_EXT",
            "real": "NOT_RUN",
            "authorized": False,
            "fee_limit_minor": 0,
        }
    print(json.dumps(result, sort_keys=True))
    return 0 if result["configuration"] == "MATCH" else 2


if __name__ == "__main__":
    raise SystemExit(report(os.getenv("AQS_T12_OWNER")))
