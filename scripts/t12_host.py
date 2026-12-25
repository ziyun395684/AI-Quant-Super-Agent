"""Controlled T12 host CLI. Supply no URL, prompt, key or role on the command line."""

import argparse
import json
import os
import sys
from functools import partial
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poc.model_gateway._x02_loopback import offline
from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.x02_station import COMMANDS, execute


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("command", choices=COMMANDS)
    parser.add_argument("--lab-root", type=Path, help="private synthetic fixture only")
    parser.add_argument("--lab-workspace", type=Path, help="local synthetic usage projection only")
    args = parser.parse_args(argv)
    sink = None
    if args.lab_workspace is not None:
        if args.lab_root is None or not offline() or args.command not in ("execute", "recover"):
            parser.error("usage delivery requires an isolated lab execution or recovery")
        from poc.dashboard.workspace_console import record_account_usage

        sink = partial(record_account_usage, args.lab_workspace)
    try:
        result = execute(
            args.command,
            lab_root=args.lab_root,
            usage_sink=sink,
            diagnose=os.getenv("AQS_T12_RELAY") == "STDIO_V1",
        )
    except CallRejected:
        print(json.dumps({"operation": args.command, "state": "BLOCKED", "retry": False}))
        return 2
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0 if result.get("state", "SETTLED") == "SETTLED" else 3


if __name__ == "__main__":
    raise SystemExit(main())
