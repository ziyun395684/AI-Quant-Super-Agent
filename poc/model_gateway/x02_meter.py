"""Read one independent, signed Flash statement from a private local host inbox.

The issuer must publish atomically under the approval ID. Only the issuer writes
the inbox. The host holds its verification key, never a signing key. This reader
has neither a model transport nor ledger access. Provider usage and response
bytes are cross-checked separately by x02_provider.verify_reply.
"""

from __future__ import annotations

import re
import stat
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from poc.model_gateway.call_gate import CallReference, CallRejected, CallRequest
from poc.model_gateway.flash_billing import FlashRates
from poc.model_gateway.flash_preflight import FLASH_BASIS, FLASH_ENDPOINT, FLASH_MODELS
from poc.model_gateway.x02_protocol import CONTEXT, INPUT_BYTES, build_request, digest
from poc.model_gateway.x02_signatures import verify_document
from poc.security.sandbox_fixture_staging import read_staged_file

_LIMIT = 8192
_COUNTERS = {
    "input_tokens",
    "output_tokens",
    "cache_hit_tokens",
    "cache_miss_tokens",
    "actual_minor",
}
_FIELDS = _COUNTERS | {
    "intent",
    "request_digest",
    "response_digest",
    "service_id",
    "price_version",
    "charge_basis",
}


def _require(ok: bool) -> None:
    if not ok:
        raise CallRejected("independent Flash statement unavailable or inconsistent")


def _check_request(request: CallRequest) -> None:
    _require(
        type(request) is CallRequest
        and type(request.approval_id) is str
        and re.fullmatch(r"[0-9a-f]{32}", request.approval_id) is not None
        and request.mission == CONTEXT.mission_id
        and request.round_id == str(CONTEXT.round_no)
        and request.stage == CONTEXT.task_id
        and request.endpoint == FLASH_ENDPOINT
        and request.model in FLASH_MODELS
        and request.role == "A02"
        and request.purpose == "A02_SYNTHETIC_CONNECTION"
        and request.attempt == 1
        and request.max_input_tokens == INPUT_BYTES
        and request.max_output_tokens <= 256
        and request.message_digest
        == digest(build_request(request.model, request.max_output_tokens))
    )


def bill_payload(request: CallRequest, facts: dict) -> dict:
    """Bind independent facts to the exact approved request. This does not sign."""
    _check_request(request)
    _require(type(facts) is dict and facts.keys() == _FIELDS)
    return {
        "schema": "AQS.T12.FlashBill.1",
        "request_hash": CallReference.from_request(request).request_hash,
        "approval_id": request.approval_id,
        "authorization_digest": request.authorization_digest,
        "expires_at": request.expires_at.astimezone(UTC).isoformat(),
        "model": request.model,
        "facts": facts.copy(),
    }


def _verify_facts(request: CallRequest, facts: dict, rates: FlashRates) -> None:
    _require(
        facts["intent"] == request.intent_key
        and facts["request_digest"] == request.message_digest
        and facts["charge_basis"] == FLASH_BASIS
        and facts["price_version"] == request.price_version == rates.version
        and type(facts["service_id"]) is str
        and re.fullmatch(r"[a-zA-Z0-9._:-]{1,96}", facts["service_id"]) is not None
        and type(facts["response_digest"]) is str
        and re.fullmatch(r"[0-9a-f]{64}", facts["response_digest"]) is not None
        and all(type(facts[k]) is int for k in _COUNTERS)
    )
    hit, miss = facts["cache_hit_tokens"], facts["cache_miss_tokens"]
    output = facts["output_tokens"]
    _require(
        facts["input_tokens"] == hit + miss <= request.max_input_tokens
        and output <= request.max_output_tokens
        and rates.amount(hit, miss, output)
        == facts["actual_minor"]
        <= rates.quote().ceiling(request)
    )


def _directory(path: Path) -> tuple[int, int]:
    _require(isinstance(path, Path) and path.is_absolute() and ".." not in path.parts)
    _require(not path.as_posix().startswith("//"))
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        _require(stat.S_ISDIR(info.st_mode) and not _reparse(info))
    _require(bool(info.st_ino))
    return info.st_dev, info.st_ino


def _reparse(info) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _stamp(path: Path) -> tuple[int, ...]:
    info = path.lstat()
    _require(stat.S_ISREG(info.st_mode) and not _reparse(info) and info.st_nlink == 1)
    _require(bool(info.st_ino) and 0 < info.st_size <= _LIMIT)
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@dataclass(frozen=True, slots=True)
class SignedMeter:
    inbox: Path
    public_key: str
    rates: FlashRates
    timeout: float = field(kw_only=True)
    _identity: tuple[int, int] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        _require(
            type(self.timeout) in (int, float)
            and 0 < self.timeout <= 30
            and type(self.public_key) is str
            and re.fullmatch(r"[0-9a-f]{64}", self.public_key) is not None
            and type(self.rates) is FlashRates
        )
        try:
            object.__setattr__(self, "_identity", _directory(self.inbox))
        except (OSError, ValueError):
            raise CallRejected("independent meter inbox unavailable") from None

    def _read(self, request: CallRequest) -> dict | None:
        # Only an absent slot may still be published. A partial, conflicting or
        # replaced document is final for this attempt, even if a new one appears.
        try:
            _require(request.price_version == self.rates.version)
            _require(_directory(self.inbox) == self._identity)
            path = self.inbox / f"{request.approval_id}.json"
            try:
                before = _stamp(path)
            except FileNotFoundError:
                return None
            raw = read_staged_file(path, _LIMIT)
            payload = verify_document(raw, self.public_key, "meter")
            facts = payload.get("facts")
            _require(payload == bill_payload(request, facts))
            _verify_facts(request, facts, self.rates)
            _require(_directory(self.inbox) == self._identity and _stamp(path) == before)
            return facts
        except (OSError, ValueError, CallRejected):
            raise CallRejected("independent Flash statement unavailable or inconsistent") from None

    def audit(self, request: CallRequest) -> dict:
        """One read even after expiry. A late bill never releases a reservation."""
        _check_request(request)
        facts = self._read(request)
        if facts is None:
            raise CallRejected("no independent Flash statement")
        return facts

    def __call__(self, request: CallRequest, *, remaining: float | None = None) -> dict:
        """Wait only for delivery of this bill, within the grant and host time limits."""
        _check_request(request)
        if remaining is not None:
            _require(type(remaining) in (int, float) and remaining > 0)
        deadline = time.monotonic() + min(
            self.timeout if remaining is None else min(self.timeout, remaining),
            (request.expires_at - datetime.now(UTC)).total_seconds(),
        )
        while time.monotonic() < deadline:
            facts = self._read(request)
            left = deadline - time.monotonic()
            _require(left > 0 and datetime.now(UTC) < request.expires_at)
            if facts is not None:
                return facts
            time.sleep(min(left, 0.02))
        raise CallRejected("independent Flash statement timed out")
