"""One-shot Host.2 review. No signer, dispatch, ledger, network or vault reader."""

from __future__ import annotations

import ipaddress
from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta

from poc.model_gateway import x02_custody as custody
from poc.model_gateway import x02_enrollment as enrollment
from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.flash_billing import FlashRates
from poc.model_gateway.research_roles import _encode
from poc.model_gateway.x02_preparation import _validate_request
from poc.model_gateway.x02_protocol import INPUT_BYTES, OUTPUT_BYTES, VERIFICATION_TOKENS, digest
from poc.model_gateway.x02_rebinding import installation_payload
from poc.model_gateway.x02_registration import USER_SCHEMA, instant, require

_INVALID = (KeyError, AttributeError, TypeError, ValueError, OverflowError, CallRejected)


@dataclass(frozen=True)
class ReviewWindow:
    """Bounds supplied independently of the proposed plan, never an approval."""

    starts: datetime
    deadline: datetime
    tariff_end: datetime
    ceiling_fen: int
    rates: FlashRates
    functional: bool = False


def output_for(window, installed_tokens, remaining_fen):
    """Choose the largest affordable output before either signer sees the plan."""
    require(type(window) is ReviewWindow and type(window.functional) is bool)
    require(type(installed_tokens) is int and 0 < installed_tokens <= OUTPUT_BYTES)
    if not window.functional:
        return installed_tokens
    require(type(remaining_fen) is type(window.ceiling_fen) is int)
    rates = window.rates
    require(type(rates) is FlashRates)
    funds = min(remaining_fen, window.ceiling_fen) * 1_000_000
    affordable = (funds - rates.micro_fen(0, INPUT_BYTES, 0)) // rates.output
    require(affordable > 0)
    # Preserve an explicitly smaller saved cap. 256 was the old install ceiling.
    return min(
        affordable, VERIFICATION_TOKENS if installed_tokens == OUTPUT_BYTES else installed_tokens
    )


def single_cost(window: ReviewWindow, output_tokens: int, remaining_fen: int) -> tuple[int, int]:
    """Use a fully uncached input. Only the authority can actually reserve these funds."""
    try:
        now = datetime.now(UTC)
        require(type(window) is ReviewWindow and type(window.rates) is FlashRates)
        require(
            all(
                type(t) is datetime and t.utcoffset() == timedelta(0)
                for t in (window.starts, window.deadline, window.tariff_end)
            )
        )
        require(window.starts <= now < min(window.deadline, window.tariff_end))
        require(type(window.functional) is bool)
        cap = VERIFICATION_TOKENS if window.functional else OUTPUT_BYTES
        require(type(output_tokens) is int and 0 < output_tokens <= cap)
        require(type(window.ceiling_fen) is int and type(remaining_fen) is int)
        cost = window.rates.micro_fen(0, INPUT_BYTES, output_tokens)
        limit = window.rates.amount(0, INPUT_BYTES, output_tokens)
        require(0 < limit <= min(window.ceiling_fen, remaining_fen))
        return cost, limit
    except _INVALID:
        raise CallRejected("no available review window") from None


def _check(registry, window, remaining_fen, current_origin):
    custody.verify_origin(registry, current_origin)
    require(registry["schema"] == USER_SCHEMA and set(registry["keys"]) == {"system", "requester"})
    require(_encode(registry["rates"]) == _encode(asdict(window.rates)))
    peer = ipaddress.IPv4Address(registry["peer"])
    require(str(peer) == registry["peer"])
    require(window.functional is ("verification_tokens" in registry))
    output = registry.get("verification_tokens", registry["custody"]["max_output_tokens"])
    cost, limit = single_cost(window, output, remaining_fen)
    start, expiry = instant(registry["valid_from"]), instant(registry["valid_until"])
    require(window.starts <= start < expiry <= min(window.deadline, window.tariff_end))
    require(start.date() == (expiry - timedelta(microseconds=1)).date())
    require(datetime.now(UTC) + timedelta(seconds=registry["timeout_seconds"]) < expiry)
    require(registry["limit_fen"] == limit)
    return cost, limit


def candidate(
    pins, window: ReviewWindow, *, identity, owner, current_origin, remaining_fen, peer
) -> dict:
    """Build unsigned registration for independent review, never install it.

    The trusted operator supplies verified enrollment pins, separately registered
    execution public keys and the numeric peer verified for the official host.
    """
    try:
        enrollment.validate(pins, historical=True)
        require(pins["account_id"] == owner)
        reserved = {*pins["keys"].values(), pins["custody"]["origin"], pins["custody"]["recipient"]}
        require(type(identity) is dict and reserved.isdisjoint(identity.values()))
        output = output_for(window, pins["custody"]["max_output_tokens"], remaining_fen)
        _, limit = single_cost(window, output, remaining_fen)
        start = datetime.now(UTC)
        midnight = start.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        expiry = min(start + timedelta(minutes=30), window.deadline, window.tariff_end, midnight)
        r = {
            **deepcopy(pins),
            "schema": USER_SCHEMA,
            "keys": dict(identity),
            "peer": peer,
            "rates": asdict(window.rates),
            "limit_fen": limit,
            **({"verification_tokens": output} if window.functional else {}),
            "valid_from": start.isoformat(),
            "valid_until": expiry.isoformat(),
        }
        _check(r, window, remaining_fen, current_origin)
        return r
    except _INVALID:
        raise CallRejected("execution registration unavailable") from None


def issue_installation(
    root,
    pins,
    record,
    registry,
    *,
    window,
    current_origin,
    remaining_fen,
    trusted_peer,
    sign_installed,
) -> bytes:
    """Ask a separate installation attester to bind a reviewed registration.

    The protected caller supplies its approved numeric endpoint independently.
    The attester never receives a credential, signing key or executable request.
    """
    try:
        frozen = _encode([pins, record, registry])

        def inspect():
            require(registry["peer"] == trusted_peer)
            _check(registry, window, remaining_fen, current_origin)
            facts = installation_payload(
                root, pins, record, registry, current_origin=current_origin
            )
            require(_encode([pins, record, registry]) == frozen)
            return facts

        facts = inspect()
        expected = _encode(facts)
        signed = sign_installed(facts)
        observed = inspect()
        require(_encode(observed) == expected)
        custody.verify_installation(root, registry, signed)
        return signed
    except Exception:  # noqa: BLE001 - independent signer failures must not expose material
        raise CallRejected("independent installation unavailable") from None


def review_frozen(plan, *, registry, installation, window, current_origin, remaining_fen):
    """Summarize the host draft against trusted inputs before any user signature."""
    try:
        frozen = _encode(plan)
        _validate_request(plan, registry, datetime.now(UTC))
        cost, limit = _check(registry, window, remaining_fen, current_origin)
        custody.verify_installation_record(registry, installation, plan["generation_binding"])
        require(
            plan["request"]["max_output_tokens"]
            == registry.get("verification_tokens", registry["custody"]["max_output_tokens"])
        )
        require(_encode(plan) == frozen and _encode(registry) == _encode(plan["registry"]))
        return {
            "role": "A02",
            "model": registry["model"],
            "purpose": "SYNTHETIC",
            "plan_digest": digest(frozen),
            "max_micro_fen": cost,
            "limit_fen": limit,
            "expires": registry["valid_until"],
            "authorized": False,
            "calls_sent": 0,
        }
    except _INVALID:
        raise CallRejected("frozen execution review failed") from None
