"""Read-only A02 registration checks. No network, model client, secrets or pricing.

The same file can run with isolated Python in a console container whose original
volume is mounted read-only. Only approved metadata fields cross that boundary.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sqlite3
from contextlib import closing
from pathlib import Path

# Candidate identifiers, not aliases. Neither one establishes provider availability.
FLASH_MODELS = frozenset({"deepseek-v4-flash", "deepseek-flash"})
FLASH_BASES = frozenset({"https://api.deepseek.com", "https://api.deepseek.com/v1"})
FLASH_ENDPOINT = "deepseek-flash-a02-v1"
FLASH_BASIS = "DEEPSEEK_FLASH_METER_V1"
_ROLE = "A02"
_REF = "role-model-A02"


def _report(status, **fields):
    return {
        "role": _ROLE,
        "configuration": status,
        "state": "WAIT_EXT",
        "real": "NOT_RUN",
        "authorized": False,
        "fee_limit_minor": 0,
        "model_identity": "UNVERIFIED",
        "pricing": "UNVERIFIED",
        "key_validity": "UNVERIFIED",
        **fields,
    }


def _generation(path):
    stat = path.stat()
    info = (stat.st_dev, stat.st_ino, stat.st_ctime_ns, stat.st_mtime_ns)
    return hashlib.sha256(json.dumps(info).encode()).hexdigest()


def inspect_database(database: Path, secrets_dir: Path) -> dict:
    """Use the console store in place. Never open the secret, show hints or bootstrap a DB."""
    if not database.is_file():
        return _report("NOT_FOUND")
    try:
        uri = database.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=1)) as conn:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA trusted_schema=OFF")
            conn.execute("BEGIN")
            row = conn.execute(
                "SELECT provider,base_url,model,enabled,revision,max_tokens,timeout_seconds,"
                "api_key_ref=? FROM role_model_configs WHERE agent_id=?",
                (_REF, _ROLE),
            ).fetchone()
            if row is None:
                return _report("NOT_CONFIGURED")
            provider, base, model, enabled, revision, tokens, timeout, ref_ok = row
            key = secrets_dir / (_REF + ".secret")
            present = ref_ok == 1 and key.is_file() and not key.is_symlink()
            reasons = []
            if provider != "deepseek":
                reasons.append("PROVIDER")
            if model not in FLASH_MODELS:
                reasons.append("MODEL")
            if base not in FLASH_BASES:
                reasons.append("ENDPOINT")
            if type(enabled) is not int or enabled != 1:
                reasons.append("DISABLED")
            if not (
                type(revision) is int
                and revision > 0
                and type(tokens) is int
                and 1 <= tokens <= 200000
                and type(timeout) in (float, int)
                and math.isfinite(timeout)
                and 1 <= timeout <= 300
            ):
                return _report("BLOCKED", reasons=["INVALID_LIMITS"])
            generation = _generation(key) if present else None
            bound = None
            if conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='role_model_key_versions'"
            ).fetchone():
                bound = conn.execute(
                    "SELECT revision,generation FROM role_model_key_versions WHERE agent_id=?",
                    (_ROLE,),
                ).fetchone()
            if not present:
                reasons.append("KEY_MISSING")
            elif (bound and bound != (revision, generation)) or generation != _generation(key):
                reasons.append("KEY_VERSION")
            return _report(
                "BLOCKED" if reasons else "MATCH",
                reasons=reasons,
                provider="deepseek" if provider == "deepseek" else "OTHER",
                route=base + "/chat/completions" if base in FLASH_BASES else None,
                model=model if model in FLASH_MODELS else None,
                enabled=enabled == 1,
                revision=revision,
                key_present=present,
                version_record=bool(bound),
                max_output_tokens=min(tokens, 256),
                timeout_seconds=timeout,
            )
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return _report("BLOCKED", reasons=["STORE_UNAVAILABLE"])


def inspect_saved(service):
    return inspect_database(service.database, service.secrets.root)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Offline only. No key reads or model requests.")
    parser.add_argument("--database", type=Path, required=True)
    database = parser.parse_args(argv).database
    result = inspect_database(database, database.parent / "model-secrets")
    print(json.dumps(result, sort_keys=True))
    return 0 if result["configuration"] == "MATCH" else 2


if __name__ == "__main__":
    raise SystemExit(main())
