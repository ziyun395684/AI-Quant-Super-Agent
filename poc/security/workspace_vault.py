"""Per-account encrypted role credentials for the isolated local console."""

from __future__ import annotations

import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from poc.security.model_secret_store import (
    LocalModelSecretStore,
    SecretStoreError,
    validate_api_key,
)


def create_vault(root: Path):
    store = LocalModelSecretStore(root / ".secrets")
    if store.exists("accounts-v1"):
        raise ValueError("existing installation")
    store.put("accounts-v1", AESGCM.generate_key(bit_length=256).hex())


class WorkspaceVault(LocalModelSecretStore):
    """The account ID and role are authenticated along with the encrypted bytes."""

    def __init__(self, directory: Path, owner: str, master: LocalModelSecretStore):
        if not re.fullmatch("[a-f0-9]{32}", owner):
            raise ValueError("Invalid owner")
        super().__init__(directory)
        self._owner = owner
        self._master = master

    @property
    def protection(self):
        return "AES-256-GCM / " + self._master.protection

    def _cipher(self):
        return AESGCM(bytes.fromhex(self._master.get("accounts-v1")))

    def _identity(self, secret_id):
        return ("aqs.workspace.v1/" + self._owner + "/" + secret_id).encode()

    def put(self, secret_id: str, api_key: str) -> str:
        key = validate_api_key(api_key).encode()
        path = self._path(secret_id)
        self._ensure_root()
        nonce = os.urandom(12)
        payload = nonce + self._cipher().encrypt(nonce, key, self._identity(secret_id))
        with NamedTemporaryFile(dir=self.root, delete=False) as temp:
            staging = Path(temp.name)
            temp.write(payload)
        try:
            staging.replace(path)
        finally:
            staging.unlink(missing_ok=True)
        # The shared configuration service uses a non-empty hint as its presence flag.
        return "****"

    def get(self, secret_id: str) -> str:
        payload = self._path(secret_id).read_bytes()
        try:
            return (
                self._cipher()
                .decrypt(payload[:12], payload[12:], self._identity(secret_id))
                .decode()
            )
        except (InvalidTag, ValueError):
            raise SecretStoreError("凭据无法验证") from None
