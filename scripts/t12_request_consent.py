"""Attended Host.2 consent, callable only from a trusted local Windows operator.

No CLI, web route, issuer, credential store or transport. The independent operator
pins the user, device, installation and registration outside the proposed plan.
"""

from __future__ import annotations

import ctypes
import getpass
import os
import sys
import warnings
from collections.abc import Callable
from pathlib import Path

from poc.model_gateway import x02_enrollment as enrollment
from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.research_roles import _encode, _load
from poc.model_gateway.x02_execution_review import ReviewWindow, review_frozen
from poc.model_gateway.x02_registration import instant, require
from poc.model_gateway.x02_signatures import verify_document
from poc.security.workspace_accounts import Accounts
from scripts import t12_workspace_precheck as ws


def _windows_user() -> str:
    # Current security context, never a username environment variable.
    text = ctypes.create_unicode_buffer(512)
    size = ctypes.c_ulong(len(text))
    current = ctypes.WinDLL("secur32", use_last_error=True).GetUserNameExW
    current.argtypes = (ctypes.c_int, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_ulong))
    current.restype = ctypes.c_ubyte
    require(current(2, text, ctypes.byref(size)))  # NameSamCompatible
    require("\\" in text.value)
    return text.value


def _attached() -> bool:
    return (
        sys.stdin is sys.__stdin__
        and sys.stdout is sys.__stdout__
        and sys.stderr is sys.__stderr__
        and all(s is not None and s.isatty() for s in (sys.stdin, sys.stdout, sys.stderr))
    )


def _display(username, plan, report):
    r, req = plan["registry"], plan["request"]
    rates = r["rates"]
    maximum = report["max_micro_fen"]
    limit = report["limit_fen"]
    print(f"工作台账号 {username}  ·  A02  ·  {report['model']}")
    print(f"目标 {r['base_url']}/chat/completions  ·  {r['peer']} 端口 443")
    print("同意恢复本次单项服务并按审批模式发送一次合成验证请求。无真实行情，不重试，结束即停。")
    print(f"输入上限 {req['max_input_tokens']} Token，输出上限 {req['max_output_tokens']} Token。")
    print(
        f"有效期 {instant(r['valid_from']).isoformat()} 至 {instant(report['expires']).isoformat()}"
    )
    print(f"单次超时 {r['timeout_seconds']} 秒。按供应商用量估算，实际扣款以账单为准。")
    print(
        f"费率版本 {rates['version']}，每百万 Token 以分计，"
        f"输入命中 {rates['hit']}、未命中 {rates['miss']}、输出 {rates['output']}。"
    )
    print(
        f"预估最高 {maximum // 100_000_000}.{maximum % 100_000_000:08d} 元，"
        f"本次授权上限 {limit // 100}.{limit % 100:02d} 元。"
    )
    print("计划 SHA-256", report["plan_digest"])


def request_consent(
    root: Path,
    plan: dict,
    *,
    windows_account: str,
    owner: str,
    username: str,
    pins: dict,
    identity: dict,
    registry: dict,
    installation: bytes,
    window: ReviewWindow,
    remaining_fen: Callable[[], int],
    sign_request: Callable[[bytes], bytes],
) -> bytes:
    """Return only a verified request envelope to the trusted caller.

    sign_request is a separately provisioned, request-only user device callback.
    It takes the exact canonical plan bytes and returns a signed request envelope.
    No device is selected by this adapter. No funds are reserved here.
    """
    try:
        require(all(type(field) is str and field for field in (windows_account, owner, username)))
        from scripts.t12_attended_workspace import workspace_consent

        delegated = workspace_consent(root, owner, plan)
        require(
            os.name == "nt" and (delegated or _attached()) and windows_account == _windows_user()
        )
        require(callable(sign_request) and callable(remaining_fen))
        enrollment.validate(pins, historical=True)
        require(owner == pins["account_id"] == registry["account_id"])
        require(type(identity) is dict and identity == registry["keys"])
        reserved = {*pins["keys"].values(), pins["custody"]["origin"], pins["custody"]["recipient"]}
        require(reserved.isdisjoint(identity.values()))
        for key in ("source", "model", "base_url", "revision", "timeout_seconds", "custody"):
            require(_encode(pins[key]) == _encode(registry[key]))

        root = ws._root(root)
        database = root / "accounts.sqlite3"
        ws._check(database)
        accounts = Accounts(database)
        user = accounts.get_user(owner)
        require(user["username"] == username)
        frozen = _encode(plan)
        draft = _load(frozen)
        pinned = _encode([pins, identity, registry])

        def review():
            result = review_frozen(
                draft,
                registry=registry,
                installation=installation,
                window=window,
                current_origin=lambda: ws.account_binding(root, owner),
                remaining_fen=remaining_fen(),
            )
            require(_encode(plan) == frozen and _encode([pins, identity, registry]) == pinned)
            require(
                (workspace_consent(root, owner, draft) if delegated else _attached())
                and _windows_user() == windows_account
            )
            return result

        report = review()
        if delegated:
            # Signed execution is still specific to this frozen plan and device.
            raw = sign_request(frozen)
            signed = verify_document(raw, draft["registry"]["keys"]["requester"], "request")
            require(_encode(signed) == frozen and review() == report)
            return raw
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            login = accounts.login(
                username, getpass.getpass(f"验证工作台账号 {username} 的密码（不回显）  ")
            )
        token = login["token"]
        try:
            require(accounts.resolve(token) == login["user"] == user)
            require(review() == report)
            _display(username, draft, report)
            code = "YES " + report["plan_digest"][:12]
            require(input(f"本人同意本次执行及恢复请输入 {code}，其他输入取消  ") == code)
            require(accounts.resolve(token) == user and review() == report)
            raw = sign_request(frozen)
            signed = verify_document(raw, draft["registry"]["keys"]["requester"], "request")
            require(_encode(signed) == frozen)
            require(accounts.resolve(token) == user and review() == report)
        finally:
            accounts.logout(token)
        return raw
    except (Exception, KeyboardInterrupt):  # noqa: BLE001 - external device boundary
        # Login, terminal and external device failures must never expose their inputs.
        raise CallRejected("attended Host.2 request not confirmed") from None
