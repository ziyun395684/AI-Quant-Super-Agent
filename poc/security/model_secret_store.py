"""Local encrypted storage for role model API keys.

Keys never go into SQLite, logs, audit rows or the repository. On Windows each secret is
encrypted with the current-user DPAPI scope (``CryptProtectData``) and written to a
restricted file outside the database. On other platforms a 0600 file is used with an
explicit ``file-permissions`` protection marker; that mode is only a local development
fallback and not equivalent to OS-backed encryption.
"""

from __future__ import annotations

import base64
import ctypes
import os
import re
import stat
import sys
from pathlib import Path

_SECRET_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{2,63}$")
_MAGIC_DPAPI = b"AQS-DPAPI-1\n"
_MAGIC_FILE = b"AQS-FILE0600-1\n"
_MIN_KEY_LENGTH = 8
_MAX_KEY_LENGTH = 512


class SecretStoreError(ValueError):
    """The local secret store rejected the operation."""


def mask_api_key(api_key: str) -> str:
    """Return a display hint that never exposes more than the last four characters."""
    cleaned = api_key.strip()
    if len(cleaned) < 8:
        return "****"
    return "****" + cleaned[-4:]


def validate_api_key(api_key: str) -> str:
    if not isinstance(api_key, str):
        raise SecretStoreError("api_key must be a string")
    cleaned = api_key.strip()
    if len(cleaned) < _MIN_KEY_LENGTH:
        raise SecretStoreError("api_key is too short")
    if len(cleaned) > _MAX_KEY_LENGTH:
        raise SecretStoreError("api_key is too long")
    for char in cleaned:
        code = ord(char)
        if code < 32 or code == 127:
            raise SecretStoreError("api_key must not contain control characters")
    return cleaned


def _validate_secret_id(secret_id: str) -> str:
    if not isinstance(secret_id, str) or not _SECRET_ID.match(secret_id):
        raise SecretStoreError("invalid secret id")
    return secret_id


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.c_void_p)]


def _dpapi_available() -> bool:
    return sys.platform == "win32"


def _dpapi_call(data: bytes, *, protect: bool) -> bytes:
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    function = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    descriptor = ctypes.c_void_p(0) if protect else None
    function.argtypes = [
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(_DataBlob),
    ]
    function.restype = ctypes.c_int
    buffer = ctypes.create_string_buffer(data, len(data))
    source = _DataBlob(len(data), ctypes.cast(buffer, ctypes.c_void_p))
    output = _DataBlob()
    ok = function(
        ctypes.byref(source),
        descriptor if protect else None,
        None,
        None,
        None,
        0,
        ctypes.byref(output),
    )
    if not ok:
        raise SecretStoreError(f"DPAPI operation failed with error {ctypes.get_last_error()}")
    try:
        return ctypes.string_at(output.pbData, output.cbData)
    finally:
        if output.pbData:
            kernel32.LocalFree(output.pbData)


class LocalModelSecretStore:
    """File-backed local secret store with DPAPI encryption on Windows."""

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        self._protection = "dpapi-current-user" if _dpapi_available() else "file-permissions-0600"

    @property
    def protection(self) -> str:
        return self._protection

    def _path(self, secret_id: str) -> Path:
        return self.root / f"{_validate_secret_id(secret_id)}.secret"

    def _ensure_root(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.root, 0o700)
        except OSError:
            pass

    def put(self, secret_id: str, api_key: str) -> str:
        """Store one API key and return its display hint; the plaintext is never returned."""
        cleaned = validate_api_key(api_key)
        path = self._path(secret_id)
        self._ensure_root()
        raw = cleaned.encode("utf-8")
        if _dpapi_available():
            payload = _MAGIC_DPAPI + _dpapi_call(raw, protect=True)
        else:
            payload = _MAGIC_FILE + base64.b64encode(raw)
        temporary = path.with_suffix(".tmp")
        temporary.write_bytes(payload)
        try:
            os.chmod(temporary, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass
        temporary.replace(path)
        return mask_api_key(cleaned)

    def exists(self, secret_id: str) -> bool:
        return self._path(secret_id).is_file()

    def generation(self, secret_id: str) -> tuple[int, int, int, int]:
        """Identify the current atomic file replacement without opening the credential."""
        info = self._path(secret_id).stat()
        return info.st_dev, info.st_ino, info.st_ctime_ns, info.st_mtime_ns

    def get(self, secret_id: str) -> str:
        path = self._path(secret_id)
        if not path.is_file():
            raise SecretStoreError("secret not found")
        payload = path.read_bytes()
        if payload.startswith(_MAGIC_DPAPI):
            if not _dpapi_available():
                raise SecretStoreError("DPAPI secret cannot be read on this platform")
            raw = _dpapi_call(payload[len(_MAGIC_DPAPI) :], protect=False)
        elif payload.startswith(_MAGIC_FILE):
            try:
                raw = base64.b64decode(payload[len(_MAGIC_FILE) :], validate=True)
            except ValueError as exc:
                raise SecretStoreError("secret file is corrupted") from exc
        else:
            raise SecretStoreError("secret file has unknown format")
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise SecretStoreError("secret file is corrupted") from exc

    def delete(self, secret_id: str) -> bool:
        path = self._path(secret_id)
        try:
            path.unlink()
            return True
        except FileNotFoundError:
            return False
