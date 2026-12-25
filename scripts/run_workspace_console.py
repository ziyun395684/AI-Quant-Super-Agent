"""Local, offline account workspaces. Separate from the single-user console."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import subprocess
import sys
import tempfile
import warnings
from pathlib import Path

_PROJECT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(_PROJECT))

from poc.dashboard.workspace_console import (
    activate_workspace,
    create_workspace,
    initialize_workspace,
    prepare_workspace,
    sync_usage,
)
from poc.model_gateway._x02_loopback import offline
from poc.model_gateway.call_gate import CallRejected
from poc.security.workspace_accounts import AccountError


def run_fixture():
    """Only the fixed synthetic job crosses the process boundary. No user input or account files."""
    if not offline():
        raise RuntimeError("LAB_OFFLINE required")
    fields = ("SystemRoot", "WINDIR", "TEMP", "TMP", "TMPDIR", "PATH", "SYSTEMDRIVE", "LANG")
    environment = {name: os.environ[name] for name in fields if name in os.environ}
    environment.update(LAB_OFFLINE="1", AQS_PROFILE="LAB_OFFLINE")
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "synthetic-worker"],
            cwd=_PROJECT,
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=True,
            timeout=120,
        )
    except subprocess.SubprocessError:
        raise RuntimeError("合成任务未正常完成") from None
    if len(result.stdout) > 1024 * 1024:
        raise RuntimeError("合成归档过大")
    return json.loads(result.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("init-admin")
    create.add_argument("--username", required=True)
    commands.add_parser("prepare-admin")
    commands.add_parser("activate-admin")
    sync = commands.add_parser("sync-usage")
    sync.add_argument("--lab-root", type=Path, required=True)
    serve = commands.add_parser("serve")
    serve.add_argument("--port", type=int, default=8788)
    serve.add_argument(
        "--a02", action="store_true", help="允许本人在工作台发起一次受控 A02 合成验证"
    )
    args = parser.parse_args()
    os.environ.setdefault("LAB_OFFLINE", "1")
    os.environ.setdefault("AQS_PROFILE", "LAB_OFFLINE")
    if not offline():
        parser.error("仅限 LAB_OFFLINE")
    try:
        if args.command == "sync-usage":
            inserted = sync_usage(args.root, args.lab_root)
            print("已记录合成用量" if inserted else "已同步，无新增用量")
            return
        if args.command == "prepare-admin":
            prepare_workspace(args.root)
            print(
                "已预留 superadmin。普通用户可直接注册。管理员需在本机执行 activate-admin 自设密码。"
            )
            return
        if args.command in ("init-admin", "activate-admin"):
            if not sys.stdin.isatty():
                parser.error("请在本机交互终端初始化管理员")
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                password = getpass.getpass("管理员密码（12 至 128 个字符） ")
                if getpass.getpass("再次输入密码 ") != password:
                    parser.error("两次输入不一致")
            if args.command == "activate-admin":
                activate_workspace(args.root, password)
                print("superadmin 已激活，一次性许可已失效。")
                return
            initialize_workspace(args.root, args.username, password)
            print("独立管理员已创建，未导入旧控制台数据。")
            return
        if not 1024 <= args.port <= 65535:
            parser.error("请选择 1024 至 65535 之间的本机端口")
        import uvicorn

        from scripts.t12_workspace_install import launch

        verifier = None
        if args.a02:
            from scripts.t12_workspace_verify import check_root
            from scripts.t12_workspace_verify import launch as verifier

            check_root(args.root)
        app = create_workspace(
            args.root,
            dist=_PROJECT / "frontend" / "dist-workspace",
            runner=run_fixture,
            installer=launch,
            verifier=verifier,
        )
        uvicorn.run(
            app,
            host="127.0.0.1",
            port=args.port,
            proxy_headers=False,
            access_log=False,
            server_header=False,
            ws="websockets-sansio",
            ws_max_size=4096,
        )
    except AccountError as exc:
        parser.error(str(exc))
    except CallRejected:
        parser.error("尚无可核实的已停止账号宿主用量")
    except (EOFError, getpass.GetPassWarning):
        parser.error("需要本机可隐藏输入的终端")
    except (OSError, ValueError):
        parser.error("请检查本机目录、账户初始化状态及前端构建。初始化必须使用全新目录。")


if __name__ == "__main__":
    if sys.argv[1:] == ["synthetic-worker"] and offline():
        from scripts.workspace_research import run_synthetic

        with tempfile.TemporaryDirectory(prefix="aqs-local-research-") as work:
            report = run_synthetic(Path(work))
        print(json.dumps(report, ensure_ascii=True, allow_nan=False))
    else:
        main()
