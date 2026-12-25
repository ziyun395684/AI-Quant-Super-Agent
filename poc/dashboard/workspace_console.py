"""Local authenticated console. No anonymous dashboard or real provider routes."""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import threading
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from poc.dashboard.missions import _local
from poc.dashboard.model_access import Access, model_service
from poc.dashboard.model_config_service import MODEL_CONFIG_PATH
from poc.dashboard.t35_views import reports as t35_reports
from poc.dashboard.workspace_library import Library, require_admin
from poc.model_gateway._x02_loopback import offline
from poc.model_gateway.connection_check import ConfigChanged, check_offline
from poc.model_gateway.flash_preflight import inspect_saved
from poc.model_gateway.role_model_config import (
    MODEL_CONFIG_FORMAT,
    PROVIDER_PRESETS,
    ModelConfigRejected,
)
from poc.model_gateway.usage import UsageEvent, example
from poc.security.model_secret_store import SecretStoreError
from poc.security.workspace_accounts import (
    NOTICE,
    NOTICE_VERSION,
    AccountError,
    Accounts,
    require_activation_support,
    validate_credentials,
)
from poc.security.workspace_vault import create_vault

_API = "/api/workspace"
_CORE = {"model", "provider", "base_url"}
_SETTINGS = _CORE | {
    "temperature",
    "max_tokens",
    "timeout_seconds",
    "enabled",
    "api_key",
    "clear_api_key",
}


def _safe(path, directory):
    info = path.lstat()
    if (
        path.resolve(strict=True) != path
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        or (directory and not stat.S_ISDIR(info.st_mode))
        or (not directory and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1))
        or (
            directory
            and os.name == "posix"
            and (info.st_uid != os.geteuid() or info.st_mode & 0o077)
        )
    ):
        raise ValueError("工作空间目录或文件权限异常")


def _root(root):
    root = Path(root).absolute()
    if not offline() or str(root).startswith(("//", "\\\\")) or root.resolve() != root:
        raise ValueError("需要本机离线专用目录")
    return root


def _new_workspace(root):
    root = _root(root)
    if root.exists():
        raise ValueError("请使用尚不存在的独立目录，禁止覆盖现有工作空间")
    root.mkdir(mode=0o700, parents=True)
    _safe(root, True)
    accounts = Accounts(root / "accounts.sqlite3")
    create_vault(root)
    Library(root / "library.sqlite3")
    (root / "owners").mkdir(mode=0o700)
    return accounts


def initialize_workspace(root, username, password):
    validate_credentials(username, password)
    return _new_workspace(root).create_admin(username, password)


def prepare_workspace(root):
    require_activation_support()
    return _new_workspace(root).prepare_admin()


def activate_workspace(root, password):
    root = _root(root)
    _safe(root, True)
    _safe(root / "accounts.sqlite3", False)
    return Accounts(root / "accounts.sqlite3").activate_admin(password)


def _account_run_root(root, owner, run, source):
    """Only the signed local operation may reserve or settle outside the offline console."""
    if offline():
        return _root(root)
    from scripts import t12_attended_workspace, t12_workspace_precheck

    t12_attended_workspace.require_signed(root, owner, run, source)
    return t12_workspace_precheck._root(root)


def record_account_usage(root, event: UsageEvent) -> bool:
    """Receive only a local worker's verified projection, never an HTTP payload."""
    root = _account_run_root(root, event.owner, event.event_id, event.source)
    _safe(root, True)
    for name in ("accounts.sqlite3", "library.sqlite3"):
        _safe(root / name, False)
    Accounts(root / "accounts.sqlite3").get_user(event.owner)
    return Library(root / "library.sqlite3").record_usage(event)


def sync_usage(root, host_root: Path) -> bool:
    """Offline recovery cannot select a live host or submit unverified amounts."""
    from poc.model_gateway.x02_station import account_usage

    if not isinstance(host_root, Path):
        raise TypeError("需要隔离测试宿主")
    event = account_usage(lab_root=host_root)
    if event.source != "TEST_TRANSPORT":
        raise ValueError("仅允许测试宿主")
    return record_account_usage(root, event)


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


async def _read(request):
    if request.headers.get("content-type", "").partition(";")[0].strip() != "application/json":
        raise HTTPException(415, "仅支持 JSON")
    raw = bytearray()
    async for block in request.stream():
        if len(raw) + len(block) > 512 * 1024:
            raise HTTPException(413, "内容过长")
        raw.extend(block)
    try:
        body = json.loads(raw.decode(), object_pairs_hook=_unique)
        if not isinstance(body, dict):
            raise HTTPException(400, "需要 JSON 对象")
        json.dumps(body, ensure_ascii=False, allow_nan=False).encode()
        return body
    except (ValueError, RecursionError):
        raise HTTPException(400, "无效的 JSON 请求") from None


def _body(request, *fields):
    data = request.state.payload
    if data.keys() != set(fields):
        raise HTTPException(400, "请求字段不匹配")
    return data


def _token(request: Request):
    values = request.headers.getlist("authorization")
    if len(values) != 1 or not values[0].startswith("Bearer "):
        raise HTTPException(401, "请先登录")
    return values[0][7:]


def _failure(message, status):
    return JSONResponse({"detail": message}, status_code=status)


def _protect(app):
    @app.middleware("http")
    async def boundary(request, call_next):
        try:
            write = request.method not in ("GET", "HEAD")
            if not _local(request, write) or not offline():
                raise HTTPException(403, "仅限本机同源离线使用")
            if write:
                request.state.payload = await _read(request)
            response = await call_next(request)
        except HTTPException as exc:
            response = _failure(exc.detail, exc.status_code)
        except AccountError as exc:
            response = _failure(str(exc), exc.status)
        except ConfigChanged:
            response = _failure("配置已变化，请重新读取", 409)
        except ModelConfigRejected:
            response = _failure("请核对模型配置、地址和密钥状态", 400)
        except (sqlite3.Error, OSError, SecretStoreError, ValueError):
            response = _failure("本机数据或审计服务不可用", 503)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Frame-Options": "DENY",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
            }
        )
        return response


def _model_routes(app, root, accounts, library, auth, installer):
    identity = Depends(auth)
    access = Access(root, library, installer)

    def service(user, *, write=False):
        return model_service(root, user, write=write)

    @app.get(_API + "/model-access")
    def access_info(request: Request, user=identity):
        if request.query_params:
            raise HTTPException(400, "仅支持本人操作")
        return access.view(user)

    @app.post(_API + "/model-access")
    def save_access(request: Request, background: BackgroundTasks, user=identity):
        if request.query_params:
            raise HTTPException(400, "仅支持本人操作")
        fields = ("monthFen", "version", "revision")
        if "key" in request.state.payload:
            fields += ("key",)
        result, job = access.save(user, _body(request, *fields))
        if job:
            background.add_task(access.work, job)
        return result

    def snapshot(user, target):
        library.record(user, "查看模型配置", target["username"])
        settings = service(target)
        agents = [{**item, "apiKeyHint": None} for item in settings.list_roles()]
        for agent in agents:
            # Offer a draft only. Never rewrite an existing configuration.
            if agent["agentId"] == "A02" and not agent["configured"]:
                agent.update(
                    provider="deepseek",
                    providerLabel=PROVIDER_PRESETS["deepseek"]["label"],
                    baseUrl="https://api.deepseek.com",
                    model="deepseek-flash",
                    timeoutSeconds=30,
                    maxTokens=256,
                    enabled=False,
                )
        return {
            "format": MODEL_CONFIG_FORMAT,
            "agents": agents,
            "providers": list(PROVIDER_PRESETS.values()),
            "secretsProtection": settings.secrets.protection,
        }

    @app.get(MODEL_CONFIG_PATH)
    def roles(user=identity):
        return snapshot(user, user)

    @app.get(_API + "/flash-preflight")
    def flash_preflight(request: Request, user=identity):
        if request.query_params:
            raise HTTPException(400, "预检仅适用于本人已保存的 A02")
        target = service(user)
        key = target.secrets.root / "role-model-A02.secret"
        if key.exists():
            _safe(key, False)
        summary = inspect_saved(target)
        reasons = list(summary.get("reasons", []))
        if summary.get("key_present") and not summary["version_record"]:
            reasons.append("KEY_VERSION")
        if summary.get("timeout_seconds", 0) > 30:
            reasons.append("TIMEOUT")
        if summary.get("model") not in (None, "deepseek-flash"):
            reasons.append("MODEL")
        library.record(user, "预检 A02 配置", user["username"])
        return {
            "configuration": "BLOCKED" if reasons else summary["configuration"],
            "reasons": reasons,
            **{
                k: summary.get(k)
                for k in (
                    "version_record",
                    "revision",
                    "state",
                    "real",
                    "authorized",
                    "fee_limit_minor",
                    "key_validity",
                    "pricing",
                    "model_identity",
                )
            },
        }

    @app.get(_API + "/admin/accounts/{account_id}/models")
    def read_account_models(account_id: str, user=identity):
        require_admin(user)
        return snapshot(user, accounts.get_user(account_id))

    @app.put(MODEL_CONFIG_PATH + "/{role}")
    def configure(role: str, request: Request, user=identity):
        data = request.state.payload
        if not _CORE <= data.keys() <= _SETTINGS:
            raise HTTPException(400, "模型配置字段不匹配")
        with library.transaction():
            updated = service(user, write=True).update_role(role, actor=user["username"], **data)
        return {**updated.to_payload(), "apiKeyHint": None}

    @app.post(MODEL_CONFIG_PATH + "/{role}/test")
    def test_saved(role: str, request: Request, user=identity):
        data = _body(request, "mode", "revision")
        if data["mode"] != "OFFLINE" or type(data["revision"]) is not int:
            raise HTTPException(400, "仅支持已保存版本的离线检查")
        return check_offline(service(user), role, data["revision"])


def create_workspace(root, *, dist=None, runner=None, installer=None, verifier=None):
    root = _root(root)
    for folder in (root, root / ".secrets", root / "owners"):
        _safe(folder, True)
    for name in ("accounts.sqlite3", "library.sqlite3", ".secrets/accounts-v1.secret"):
        _safe(root / name, False)
    if dist is not None:
        dist = Path(dist).resolve(strict=True)
        if (
            dist.is_relative_to(root)
            or root.is_relative_to(dist)
            or not (dist / "workspace.html").is_file()
        ):
            raise ValueError("请单独构建多用户控制台")
    accounts = Accounts(root / "accounts.sqlite3")
    library = Library(root / "library.sqlite3")
    from poc.dashboard.tenant_console import ConsoleGateway, attach_console

    gateway = ConsoleGateway(root, accounts, library)
    app = FastAPI(
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
        redirect_slashes=False,
        lifespan=gateway.lifespan,
    )
    _protect(app)
    slot = threading.Lock()

    def auth(request: Request):
        return accounts.resolve(_token(request))

    identity = Depends(auth)

    @app.get(_API + "/notice")
    def notice():
        return {"notice": NOTICE, "version": NOTICE_VERSION}

    @app.post(_API + "/register")
    def register(request: Request):
        return accounts.register(**_body(request, "username", "password", "accepted", "version"))

    @app.post(_API + "/login")
    def login(request: Request):
        return accounts.login(**_body(request, "username", "password"))

    @app.post(_API + "/logout")
    def logout(request: Request, user=identity):
        _body(request)
        accounts.logout(_token(request))
        return {"ok": True}

    @app.get(_API + "/me")
    def me(user=identity):
        return user

    @app.get(_API + "/usage")
    def usage(user=identity):
        return library.usage(user, user)

    @app.post(_API + "/usage/example")
    def example_usage(request: Request, user=identity):
        _body(request)
        library.record_usage(example(user["id"]))
        return library.usage(user, user)

    @app.get(_API + "/admin/accounts/{account_id}/usage")
    def account_usage(account_id: str, user=identity):
        require_admin(user)
        return library.usage(user, accounts.get_user(account_id))

    @app.get(_API + "/strategies")
    def mine(user=identity):
        return library.list_strategies(user)

    @app.get(_API + "/t35-reports")
    def personal_reports(request: Request, user=identity):
        if request.query_params:
            raise HTTPException(400, "个人报告不接受查询参数")
        return {"items": t35_reports(library, user["id"])}

    @app.get(_API + "/strategies/{sid}")
    def detail(sid: str, user=identity):
        return library.detail(user, sid)

    @app.post(_API + "/strategies")
    def create(request: Request, user=identity):
        return library.save(user, request.state.payload)

    @app.post(_API + "/strategies/{sid}/versions")
    def revise(sid: str, request: Request, user=identity):
        return library.save(user, request.state.payload, sid)

    @app.post(_API + "/synthetic")
    def synthetic(request: Request, user=identity):
        _body(request)
        if runner is None:
            raise HTTPException(503, "未启用合成研究服务")
        if not slot.acquire(blocking=False):
            raise HTTPException(409, "本机已有合成研究运行中")
        try:
            library.record(user, "运行合成研究", user["username"])
            try:
                result = runner()
            except (RuntimeError, ValueError, OSError):
                raise HTTPException(503, "本机合成研究未完成，未写入策略库") from None
            if auth(request) != user:
                raise HTTPException(401, "会话已失效")
            return library.archive(user, result)
        finally:
            slot.release()

    @app.get(_API + "/admin/accounts")
    def summary(user=identity):
        require_admin(user)
        return library.accounts(user, accounts.list_users())

    @app.get(_API + "/admin/strategies")
    def all_strategies(user=identity):
        return library.list_strategies(user, everyone=True)

    @app.get(_API + "/admin/audit")
    def audit(user=identity):
        return library.audit(user)

    _model_routes(app, root, accounts, library, auth, installer)
    from poc.dashboard.workspace_verification import routes

    routes(app, _API + "/model-access/verify", root, library, auth, verifier)
    attach_console(app, gateway, auth)
    if dist is not None:

        @app.get("/")
        def index():
            return FileResponse(dist / "workspace.html")

        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="workspace-assets")
    return app
