"""Read-only Host.2 installation review. This module cannot sign or grant a request."""

from collections.abc import Callable
from pathlib import Path

from poc.model_gateway import x02_custody as c
from poc.model_gateway import x02_enrollment as e
from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.research_roles import _encode
from poc.model_gateway.x02_protocol import digest
from poc.model_gateway.x02_registration import USER_SCHEMA, registry_schema, require
from poc.model_gateway.x02_signatures import verify_document


def installation_payload(
    root: Path,
    pins: dict,
    record: dict,
    registry: dict,
    *,
    current_origin: Callable[[], dict | None],
) -> dict:
    """Return unsigned facts for an independent installation reviewer.

    The caller must supply protected enrollment pins and an independently approved
    Host.2 registry, mount only that account's target volume read-only, and obtain
    current_origin from the trusted workspace. No credential is read or copied.
    """
    try:
        frozen = _encode(registry)
        e.verify(root, pins, record)
        require(registry_schema(registry) == USER_SCHEMA)
        for field in (
            "account_id",
            "source",
            "model",
            "base_url",
            "revision",
            "timeout_seconds",
            "custody",
        ):
            require(registry[field] == pins[field])

        # Installation identities must never double as an execution signer in any role.
        reserved = {*pins["keys"].values(), pins["custody"]["origin"], pins["custody"]["recipient"]}
        require(reserved.isdisjoint(registry["keys"].values()))
        signed = verify_document(
            bytes.fromhex(record["installed"]), pins["keys"]["system"], "installed"
        )
        c.verify_origin(registry, current_origin)
        payload = c._installed(root, registry)
        # Compare the second observation to the signed history, not to a new reading
        # of the old enrollment after the workspace callback.
        require(
            _encode(registry) == frozen
            and payload["registry_digest"] == digest(frozen)
            and payload["generation"] == signed["generation"]
            and payload["master_generation"] == signed["master_generation"]
            and payload["purpose"] == "LOCAL_A02_INSTALL_ONLY"
            and payload["calls"] == 0
        )
        return payload
    except (
        CallRejected,
        KeyError,
        ValueError,
        TypeError,
        AttributeError,
        OSError,
        OverflowError,
        RecursionError,
    ):
        raise CallRejected("installation cannot be bound to the proposed registration") from None
