"""Model configuration API for the local console (role -> provider/model/key settings).

Write routes are intended for the loopback-only dashboard; phase one has no separate
authentication layer. Responses never include plaintext API keys: only a masked hint and
a configured flag cross the HTTP boundary.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool

from poc.model_gateway.connection_check import ConfigChanged, check_offline
from poc.model_gateway.role_model_config import (
    MODEL_AUDIT_FORMAT,
    MODEL_CONFIG_FORMAT,
    PROVIDER_PRESETS,
    ModelConfigRejected,
    RoleModelConfigService,
)
from poc.security.model_secret_store import LocalModelSecretStore

MODEL_CONFIG_PATH = "/api/v1/dashboard/model-config"


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate field")
    return fields


def build_model_config_service(
    database: Path | str,
    *,
    secrets_dir: Path | str | None = None,
    secrets: LocalModelSecretStore | None = None,
) -> RoleModelConfigService:
    if secrets is None:
        root = (
            Path(secrets_dir)
            if secrets_dir is not None
            else Path(database).parent / "model-secrets"
        )
        secrets = LocalModelSecretStore(root)
    return RoleModelConfigService(database, secrets)


def register_model_config_routes(app: FastAPI, service: RoleModelConfigService) -> None:
    @app.get(MODEL_CONFIG_PATH)
    def list_model_configs() -> dict[str, Any]:
        try:
            agents = service.list_roles()
        except sqlite3.Error as exc:
            raise HTTPException(
                status_code=503, detail="model config database unavailable"
            ) from exc
        return {
            "format": MODEL_CONFIG_FORMAT,
            "agents": agents,
            "providers": [dict(preset) for preset in PROVIDER_PRESETS.values()],
            "secretsProtection": service.secrets.protection,
        }

    @app.get(MODEL_CONFIG_PATH + "/audits")
    def model_config_audits(
        agent_id: str | None = None,
        limit: int = Query(20, ge=1, le=100),
        offset: int = Query(0, ge=0),
    ) -> dict[str, Any]:
        try:
            audits = service.list_audits(agent_id=agent_id, limit=limit, offset=offset)
            total = service.count_audits(agent_id=agent_id)
        except ModelConfigRejected as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except sqlite3.Error as exc:
            raise HTTPException(
                status_code=503, detail="model config database unavailable"
            ) from exc
        return {
            "format": MODEL_AUDIT_FORMAT,
            "audits": audits,
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    @app.put(MODEL_CONFIG_PATH + "/{agent_id}")
    async def update_model_config(agent_id: str, request: Request) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="request body must be JSON") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="request body must be a JSON object")
        for required in ("provider", "base_url", "model"):
            if required not in body:
                raise HTTPException(status_code=400, detail=f"missing field: {required}")
        try:
            updated = service.update_role(
                agent_id,
                provider=body.get("provider"),
                base_url=body.get("base_url"),
                model=body.get("model"),
                temperature=body.get("temperature", 0.2),
                max_tokens=body.get("max_tokens", 1024),
                timeout_seconds=body.get("timeout_seconds", 30.0),
                enabled=body.get("enabled", False),
                api_key=body.get("api_key"),
                clear_api_key=body.get("clear_api_key", False),
                actor=body.get("actor", "HUMAN-LOCAL"),
            )
        except ModelConfigRejected as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except sqlite3.Error as exc:
            raise HTTPException(
                status_code=503, detail="model config database unavailable"
            ) from exc
        return updated.to_payload()

    @app.post(MODEL_CONFIG_PATH + "/{agent_id}/test")
    async def test_model_config(agent_id: str, request: Request) -> dict[str, Any]:
        raw = bytearray()
        async for block in request.stream():
            if len(raw) + len(block) > 256:
                raise HTTPException(status_code=400, detail="离线检查请求过长。")
            raw.extend(block)
        try:
            if not raw:
                return (await run_in_threadpool(service.test_connection, agent_id)).to_payload()
            if request.headers.get("content-type", "").split(";")[0] != "application/json":
                raise ModelConfigRejected("需要离线检查请求。")
            try:
                body = json.loads(raw, object_pairs_hook=_unique_fields)
            except (ValueError, RecursionError):
                raise ModelConfigRejected("离线检查请求无效。") from None
            if (
                not isinstance(body, dict)
                or set(body) != {"mode", "revision"}
                or body["mode"] != "OFFLINE"
                or type(body["revision"]) is not int
                or body["revision"] < 1
            ):
                raise ModelConfigRejected("仅支持已保存版本的离线检查。")
            return await run_in_threadpool(check_offline, service, agent_id, body["revision"])
        except ConfigChanged as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ModelConfigRejected as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except sqlite3.Error as exc:
            raise HTTPException(
                status_code=503, detail="model config database unavailable"
            ) from exc
