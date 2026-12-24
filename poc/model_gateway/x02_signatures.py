"""Verification only. No issuer, signing material or automatic approvals on the host."""

from __future__ import annotations

import re

from poc.model_gateway import _x02_lab_verify
from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.research_roles import ResearchRoleRejected, _encode, _load


def _verify(key: bytes, signature: bytes, message: bytes) -> None:
    if _x02_lab_verify.enabled():
        return _x02_lab_verify.verify(key, signature, message)

    from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        Ed25519PublicKey.from_public_bytes(key).verify(signature, message)
    except (InvalidSignature, UnsupportedAlgorithm):
        raise ValueError from None


def verify_document(raw: bytes, public_key: str, purpose: str) -> dict:
    """Domain-separate externally signed approvals, safety attestations and meter facts."""
    try:
        if (
            type(raw) is not bytes
            or not 0 < len(raw) <= 65536
            or not re.fullmatch("[a-z_]{1,24}", purpose)
            or not re.fullmatch("[0-9a-f]{64}", public_key)
        ):
            raise ValueError
        envelope = _load(raw)
        if type(envelope) is not dict or set(envelope) != {"payload", "signature"}:
            raise ValueError
        payload, signature = envelope["payload"], envelope["signature"]
        if type(payload) is not dict or not re.fullmatch("[0-9a-f]{128}", signature):
            raise ValueError
        message = b"AQS.T12.v1\0" + purpose.encode("ascii") + b"\0" + _encode(payload)
        _verify(bytes.fromhex(public_key), bytes.fromhex(signature), message)
        return payload
    except (
        ImportError,
        TypeError,
        ValueError,
        ResearchRoleRejected,
        RecursionError,
        OverflowError,
    ):
        raise CallRejected("invalid independent host attestation") from None
