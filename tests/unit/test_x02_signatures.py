"""Only ephemeral private keys. No model credentials."""

import json

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.research_roles import _encode


def test_signed_authority_is_domain_separated():
    from poc.model_gateway.x02_signatures import verify_document

    key = Ed25519PrivateKey.generate()
    pub = key.public_key().public_bytes_raw().hex()
    body = {"slot": "A02", "n": 1}
    sig = key.sign(b"AQS.T12.v1\0approve\0" + _encode(body)).hex()
    valid = _encode({"payload": body, "signature": sig})
    assert verify_document(valid, pub, "approve") == body
    for doc, signer, scope in [
        (valid, pub, "meter"),
        (valid, pub, "approve\0"),
        (valid, "00" * 32, "approve"),
        (valid, "a" * 63, "approve"),
        (valid.replace(b'"n":1', b'"n":true'), pub, "approve"),
        (valid.replace(b'"n":1', b'"n":2,"n":1'), pub, "approve"),
        (valid.replace(b'"n":1', b'"n":NaN'), pub, "approve"),
        (valid.replace(b'"n":1', b'"n":1e999'), pub, "approve"),
        (b" " * 65537 + valid, pub, "approve"),
        (b"[]", pub, "approve"),
        (_encode({**json.loads(valid), "identity": "admin"}), pub, "approve"),
        (_encode({"payload": body, "signature": sig.upper()}), pub, "approve"),
        (_encode({"payload": body, "signature": sig + "00"}), pub, "approve"),
    ]:
        with pytest.raises(CallRejected):
            verify_document(doc, signer, scope)
