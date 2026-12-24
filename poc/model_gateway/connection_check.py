"""Non-authorizing console checks. No key reads or connections to the saved URL."""

from __future__ import annotations

import tempfile
import threading
import time
from pathlib import Path

from poc.model_gateway._x02_loopback import offline
from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.role_model_config import (
    PROVIDER_PRESETS,
    ConnectionTestResult,
    ModelConfigRejected,
    RoleModelConfig,
    RoleModelConfigService,
)
from poc.model_gateway.x02_offline import OfflineA02
from poc.model_gateway.x02_protocol import build_request


class ConfigChanged(ModelConfigRejected):
    """A stale draft cannot test a different version."""


_slot = threading.Lock()


def saved_role(service: RoleModelConfigService, role: str, revision: int) -> RoleModelConfig:
    config = service.get_role(role)
    if not config.configured or not config.enabled:
        raise ModelConfigRejected("请先保存并启用该角色的配置。")
    if type(revision) is not int or revision != config.revision:
        raise ConfigChanged("配置已更新，请刷新后重试。")
    if PROVIDER_PRESETS[config.provider]["requiresApiKey"]:
        if not config.api_key_configured:
            raise ModelConfigRejected("该角色缺少已保存的密钥。")
        try:
            service.credential_generation(config)
        except (OSError, ModelConfigRejected):
            raise ModelConfigRejected("密钥与已保存版本不一致，请重新保存密钥。") from None
    if role == "A02":
        try:
            build_request(config.model, min(config.max_tokens, 256))
        except CallRejected:
            raise ModelConfigRejected("模型标识与 A02 测试协议不兼容。") from None
    return config


def _rehearse() -> dict:
    with (
        tempfile.TemporaryDirectory(prefix="aqs-check-") as root,
        OfflineA02(Path(root) / "isolated") as host,
    ):
        return host.invoke(host.approve())


def check_offline(service: RoleModelConfigService, role: str, revision: int) -> dict:
    start = time.monotonic()
    config = saved_role(service, role, revision)
    ok, source, state = True, "NONE", "CONFIG_ONLY"
    actual: int | None = 0
    message = "仅核对已保存的配置，未验证密钥有效性或真实连接。"
    if role == "A02":
        ok = False
        if not offline():
            state = "DENIED"
            message = "A02 回环检查仅限 LAB_OFFLINE，未连接真实模型。"
        elif not _slot.acquire(blocking=False):
            state = "BUSY"
            message = "已有离线检查正在进行。"
        else:
            source, state = "TEST_TRANSPORT", "FAILED"
            actual = None
            message = "隔离测试服务未完成验证，未连接真实模型。"
            try:
                proof = _rehearse()
                if proof["state"] in ("SETTLED", "UNKNOWN", "CANCELLED"):
                    state = proof["state"]
                if state in ("SETTLED", "CANCELLED") and type(proof["actual_minor"]) is int:
                    actual = proof["actual_minor"]
                ok = (
                    state == "SETTLED"
                    and proof["source"] == source
                    and proof["data"] == "SYNTHETIC"
                    and proof["outcome"] == "VALID_ROLE"
                    and actual == 0
                )
                if ok:
                    message = "配置检查和 A02 合成回环通过，未验证密钥有效性或真实连接。"
            except Exception:  # noqa: BLE001 - local runner failures must not expose host details
                ok = False
            finally:
                _slot.release()
    changed = service.get_role(role) != config
    result = ConnectionTestResult(
        ok and not changed,
        int((time.monotonic() - start) * 1000),
        None,
        message,
        config.model,
        service._now(),
        source,
    )
    service.record_audit(
        role,
        "tested",
        "HUMAN-LOCAL",
        {
            "mode": "OFFLINE",
            "revision": revision,
            "ok": result.ok,
            "state": state,
            "modelSource": source,
            "actualMinor": actual,
            "latencyMs": result.latency_ms,
            "stale": changed,
        },
    )
    if changed:
        raise ConfigChanged("检查期间配置已更新，请刷新后重试。")
    return {**result.to_payload(), "mode": "OFFLINE", "revision": revision}
