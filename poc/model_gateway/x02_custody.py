"""One-account, local provisioning adapters. No transport, signing key or source vault reader.

The trusted operators pin the registry and manage a fresh recipient for each installation.
Provisioning signatures never authorize a model operation. Source and receiving services
run separately and exchange only the authenticated sealed payload and public receipts.
"""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Callable
from pathlib import Path

from cryptography.hazmat.primitives import hpke
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey

from poc.model_gateway._x02_loopback import offline
from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.flash_billing import FlashRates
from poc.model_gateway.flash_preflight import FLASH_BASES, _generation, inspect_database
from poc.model_gateway.research_roles import _encode
from poc.model_gateway.role_model_config import RoleModelConfigService
from poc.model_gateway.x02_channel import _public
from poc.model_gateway.x02_protocol import INPUT_BYTES, digest
from poc.model_gateway.x02_registration import USER_SCHEMA, _regular, _validate, require
from poc.model_gateway.x02_signatures import verify_document
from poc.security.model_secret_store import LocalModelSecretStore, validate_api_key
from poc.security.workspace_vault import WorkspaceVault, create_vault

_SUITE = hpke.Suite(hpke.KEM.X25519, hpke.KDF.HKDF_SHA256, hpke.AEAD.AES_256_GCM)
_ROLE = "role-model-A02"
_SCHEMA = "AQS.T12.AccountSupply.1"


def _check(fields, registry):
    require(
        fields["owner_digest"] == digest(registry["account_id"].encode("ascii"))
        and fields["base_url"] == registry["base_url"]
        and fields["model"] == registry["model"]
        and fields["timeout_seconds"] == registry["timeout_seconds"]
        and fields["max_output_tokens"] == registry["custody"]["max_output_tokens"]
        and origin_digest(fields) == registry["custody"]["origin"]
    )


def verify_origin(registry: dict, current: Callable[[], dict | None]) -> None:
    """Fresh independent workspace observation. Never accept it from the signed packet."""
    try:
        intent(registry)
        _check(current(), registry)
    except Exception:  # noqa: BLE001 - same non-disclosure boundary as seal
        raise CallRejected("source account unavailable or changed") from None


def origin_digest(fields: dict) -> str:
    """Only the workspace process sees the source metadata. Never hash a raw API key."""
    require(
        type(fields) is dict
        and set(fields)
        == {
            "owner_digest",
            "provider",
            "model",
            "base_url",
            "revision",
            "key_generation",
            "timeout_seconds",
            "max_output_tokens",
        }
        and all(re.fullmatch("[0-9a-f]{64}", fields[k]) for k in ("owner_digest", "key_generation"))
        and fields["provider"] == "deepseek"
        and fields["model"] == "deepseek-flash"
        and fields["base_url"] in FLASH_BASES
        and type(fields["revision"]) is int
        and fields["revision"] > 0
        and type(fields["max_output_tokens"]) is int
        and 1 <= fields["max_output_tokens"] <= 256
        and type(fields["timeout_seconds"]) in (int, float)
        and 1 <= fields["timeout_seconds"] <= 30
    )
    return digest(_encode({"schema": _SCHEMA, "role": "A02", "source": fields}))


def intent(registry: dict) -> dict:
    """Public information to be signed separately by the requester and system."""
    try:
        if registry.get("schema") == "AQS.T12.LocalEnrollment.1":
            from poc.model_gateway.x02_enrollment import validate

            return validate(registry)
        _validate(registry)
        require(registry["schema"] == USER_SCHEMA and registry["source"] == "CONTROLLED_HOST")
        policy = registry["custody"]
        rates = FlashRates(**registry["rates"])
        bound = rates.micro_fen(
            0, INPUT_BYTES, registry.get("verification_tokens", policy["max_output_tokens"])
        )
        require(
            registry["model"] == "deepseek-flash"
            and registry["base_url"] in FLASH_BASES
            and _public(registry["peer"])
            and type(registry["revision"]) is int
            and registry["revision"] == 1
            and type(registry["timeout_seconds"]) in (int, float)
            and 1 <= registry["timeout_seconds"] <= 30
            and type(registry["limit_fen"]) is int
            and registry["limit_fen"] == (bound + 999_999) // 1_000_000
        )
        return {
            "schema": _SCHEMA,
            "purpose": "LOCAL_A02_INSTALL_ONLY",
            "registry_digest": digest(_encode(registry)),
            "origin": policy["origin"],
            "recipient": policy["recipient"],
            "valid_until": registry["valid_until"],
            "calls": 0,
        }
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError, CallRejected):
        raise CallRejected("invalid account supply registration") from None


def _granted(registry, grants):
    body = intent(registry)
    user, system = grants
    for raw, who, purpose in ((user, "requester", "supply"), (system, "system", "supply_gate")):
        checked = verify_document(raw, registry["keys"][who], purpose)
        require(_encode(checked) == _encode(body))
    return _encode(body)


def seal(
    registry: dict,
    *,
    grants: tuple[bytes, bytes],
    current: Callable[[], dict | None],
    provide: Callable[[], str],
) -> bytes:
    """Trusted local source. The external provider supplies only the authorized A02 value."""
    try:
        context = _granted(registry, grants)
        _check(current(), registry)
        public = X25519PublicKey.from_public_bytes(bytes.fromhex(registry["custody"]["recipient"]))
        value = validate_api_key(provide())
        require(value.isascii())
        packet = _SUITE.encrypt(value.encode("ascii"), public, info=context)
        _check(current(), registry)
        require(context == _granted(registry, grants))
        return packet
    except Exception:  # noqa: BLE001 - source callbacks can include secrets in exceptions
        raise CallRejected("account supply not available") from None


def installation_manifest(registry: dict, packet: bytes) -> dict:
    """The system endorses the specific sealed bytes from its trusted source only."""
    require(type(packet) is bytes and 48 < len(packet) <= 16384)
    return {**intent(registry), "packet_digest": digest(packet)}


def _private_folder(folder):
    # A network drive or junction must be rejected before resolving the destination.
    require(folder.is_absolute() and len(folder.parts) > 1 and ".." not in folder.parts)
    if os.name == "nt":
        import ctypes

        require(
            offline()
            and re.fullmatch("[a-zA-Z]:", folder.drive)
            and all(
                ":" not in part and not part.endswith((" ", ".")) and not Path(part).is_reserved()
                for part in folder.parts[1:]
            )
            and ctypes.windll.kernel32.GetDriveTypeW(folder.anchor) == 3
        )
        for parent in reversed(folder.parents):
            require(not parent.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        require(not folder.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    else:
        require(os.name == "posix")
    require(folder.is_absolute() and folder.resolve(strict=True) == folder)
    info = folder.lstat()
    require(
        stat.S_ISDIR(info.st_mode)
        and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )
    if os.name == "posix":
        require(info.st_uid == os.geteuid() and info.st_mode & 0o077 == 0)


def _installed(root, registry, *, historical=False):
    if historical:
        from poc.model_gateway.x02_enrollment import validate

        body = validate(registry, historical=True)
    else:
        body = intent(registry)
    _private_folder(root)
    owner = root / "owners" / registry["account_id"]
    store = owner / ".secrets"
    master = root / ".secrets" / "accounts-v1.secret"
    key = store / (_ROLE + ".secret")
    database = owner / "models.sqlite3"
    for folder, entries in (
        (root, {"owners", ".secrets"}),
        (root / ".secrets", {master.name}),
        (root / "owners", {owner.name}),
        (owner, {database.name, ".secrets"}),
        (store, {key.name}),
    ):
        require(
            folder.resolve(strict=True) == folder and {p.name for p in folder.iterdir()} == entries
        )
    for path in (master, database, key):
        info = _regular(path)
        require(info.st_size > 0)
        if os.name == "posix":
            require(info.st_uid == os.geteuid() and info.st_mode & 0o077 == 0)
    role_generation, master_generation = _generation(key), _generation(master)
    summary = inspect_database(database, store)
    require(
        summary["configuration"] == "MATCH"
        and summary["version_record"] is True
        and summary["revision"] == registry["revision"]
        and summary["timeout_seconds"] == registry["timeout_seconds"]
        and summary["max_output_tokens"] == registry["custody"]["max_output_tokens"]
        and summary["route"] == registry["base_url"] + "/chat/completions"
        and summary["model"] == registry["model"]
        and role_generation == _generation(key)
        and master_generation == _generation(master)
    )
    return {**body, "generation": role_generation, "master_generation": master_generation}


def install(
    root: Path,
    registry: dict,
    packet: bytes,
    *,
    recipient: X25519PrivateKey,
    grants: tuple[bytes, bytes],
    manifest: bytes,
) -> dict:
    """Receive once into an empty, protected, dedicated volume. Never merge or replace."""
    try:
        _private_folder(root)
        require(not any(root.iterdir()))
        context = _granted(registry, grants)
        expected = installation_manifest(registry, packet)
        verified = verify_document(manifest, registry["keys"]["system"], "sealed")
        require(_encode(verified) == _encode(expected))
        require(recipient.public_key().public_bytes_raw().hex() == registry["custody"]["recipient"])
        value = validate_api_key(_SUITE.decrypt(packet, recipient, info=context).decode("ascii"))
        require(context == _granted(registry, grants))
        # Exclusive creation is the reservation. Leave partial installs quarantined on failure.
        (root / "owners").mkdir(mode=0o700)
        owner = registry["account_id"]
        folder = root / "owners" / owner
        folder.mkdir(mode=0o700)
        create_vault(root)
        vault = WorkspaceVault(folder / ".secrets", owner, LocalModelSecretStore(root / ".secrets"))
        service = RoleModelConfigService(folder / "models.sqlite3", vault)
        service.update_role(
            "A02",
            provider="deepseek",
            model=registry["model"],
            base_url=registry["base_url"],
            max_tokens=registry["custody"]["max_output_tokens"],
            timeout_seconds=registry["timeout_seconds"],
            temperature=0.0,
            enabled=True,
            api_key=value,
            actor="T12-INSTALL",
        )
        if os.name == "posix":
            service.database.chmod(0o600)
        return _installed(root, registry)
    except Exception:  # noqa: BLE001 - keep decrypted values and private paths out of errors
        raise CallRejected("account installation declined") from None


def verify_installation_record(registry: dict, attestation: bytes, generation: str) -> None:
    """The independent verifier checks the same signed installation as the host."""
    payload = verify_document(attestation, registry["keys"]["system"], "installed")
    master = payload.get("master_generation")
    require(type(master) is str and re.fullmatch("[0-9a-f]{64}", master) and int(master, 16))
    expected = {**intent(registry), "generation": generation, "master_generation": master}
    require(_encode(payload) == _encode(expected))


def verify_installation(root: Path, registry: dict, attestation: bytes) -> None:
    """Recompute both local generations on the read-only side, including during recheck."""
    try:
        verified = verify_document(attestation, registry["keys"]["system"], "installed")
        require(_encode(verified) == _encode(_installed(root, registry)))
    except Exception:  # noqa: BLE001 - return a single protected-store failure
        raise CallRejected("installed account not attested") from None
