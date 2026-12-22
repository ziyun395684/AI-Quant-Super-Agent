"""Host-only read-only inventory and fixed baseline for the local Tencent daily CSV root.

Example:
    python scripts/inspect_local_daily.py --data-root D:/path/to/data --out-dir artifacts/v33/W02/T16
"""

from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from poc.data.local_daily_inventory import (
    BASELINE_ID,
    BASELINE_VERSION,
    DEFAULT_AUTHORIZATION_SCOPE,
    DEFAULT_SOURCE_ID,
    INITIAL_CASH,
    INVENTORY_FORMAT,
    LEDGER_FORMAT,
    MIN_WINDOW_SESSIONS,
    SPLIT_RULE_ID,
    LocalDailyInventoryRejected,
    LocalDailySourceConfig,
    inventory_local_daily,
    local_daily_labels,
    run_local_baseline,
)


def _write_json(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _reproduction_command(args: argparse.Namespace) -> str:
    parts = [
        sys.executable,
        "-X",
        "utf8",
        str(Path(__file__).resolve()),
        "--data-root",
        str(args.data_root),
        "--source-id",
        args.source_id,
        "--authorization-scope",
        args.authorization_scope,
        "--min-window-sessions",
        str(args.min_window_sessions),
    ]
    if args.inventory_only:
        parts.append("--inventory-only")
    if args.out_dir is not None:
        parts.extend(["--out-dir", str(args.out_dir)])
    return subprocess.list2cmdline(parts)


def _code_state() -> tuple[str, str]:
    try:
        head = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=no"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "UNKNOWN", "UNKNOWN"
    return head or "UNKNOWN", "clean" if not dirty else "dirty"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--source-id", default=DEFAULT_SOURCE_ID)
    parser.add_argument("--authorization-scope", default=DEFAULT_AUTHORIZATION_SCOPE)
    parser.add_argument("--out-dir", type=Path, default=None)
    parser.add_argument("--min-window-sessions", type=int, default=MIN_WINDOW_SESSIONS)
    parser.add_argument("--inventory-only", action="store_true")
    args = parser.parse_args()
    try:
        config = LocalDailySourceConfig(
            source_id=args.source_id,
            data_root=args.data_root,
            authorization_scope=args.authorization_scope,
        )
    except LocalDailyInventoryRejected as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    head, cleanliness = _code_state()
    print(f"reproduction_command={_reproduction_command(args)}")
    print(
        f"python={sys.executable} python_version={platform.python_version()} "
        f"code_head={head} code_worktree={cleanliness}"
    )
    print(
        f"source_id={config.source_id} provider={config.provider} "
        f"authorization_scope={config.authorization_scope} data_root={config.data_root}"
    )
    print(
        f"rule_id={BASELINE_ID} rule_version={BASELINE_VERSION} split_rule={SPLIT_RULE_ID} "
        f"inventory_format={INVENTORY_FORMAT} ledger_format={LEDGER_FORMAT}"
    )
    try:
        inventory = inventory_local_daily(config)
    except LocalDailyInventoryRejected as exc:
        print(f"WAIT_EXT 错误：{exc}", file=sys.stderr)
        if args.out_dir is not None:
            _write_json(
                args.out_dir / "inventory.json",
                {
                    "format": "aqs-local-daily-inventory-v1",
                    "task_id": "T16",
                    "source_id": config.source_id,
                    "error": str(exc),
                },
            )
            _write_json(
                args.out_dir / "baseline-ledger.json",
                {
                    "format": "aqs-local-daily-baseline-ledger-v1",
                    "task_id": "T16",
                    "source_id": config.source_id,
                    "verdict": "WAIT_EXT",
                    "verdict_reasons": ["DATA_ROOT_UNAVAILABLE"],
                    "labels": local_daily_labels(config),
                },
            )
        return 3
    if args.out_dir is not None:
        _write_json(args.out_dir / "inventory.json", inventory)
    counts = inventory["counts"]
    print(
        f"source={config.source_id} root_csv={counts['root_csv_files']} "
        f"accepted={counts['accepted_files']} symbols={counts['accepted_symbols']} "
        f"rejected={counts['rejected_files']} "
        f"coverage={inventory['coverage']['first_date']}..{inventory['coverage']['last_date']} "
        f"snapshot={inventory['snapshot']['version']}"
    )
    for item in inventory["rejected"]:
        print(f"rejected {item['name']}: {item['reason']}")
    if args.inventory_only:
        return 0
    try:
        baseline = run_local_baseline(
            config,
            inventory=inventory,
            min_window_sessions=args.min_window_sessions,
            initial_cash=INITIAL_CASH,
        )
    except (LocalDailyInventoryRejected, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    if args.out_dir is not None:
        _write_json(args.out_dir / "baseline-ledger.json", baseline)
    print(
        f"verdict={baseline['verdict']} reasons={baseline['verdict_reasons']} "
        f"ledger_digest={baseline['ledger_digest']}"
    )
    print(
        "labels: data_kind=REAL_HISTORICAL execution_rules=SYNTHETIC "
        f"authorization_scope={config.authorization_scope} "
        "model_source=NONE qualification=EXPLORATORY b05_status=OPEN"
    )
    if args.out_dir is not None:
        print(f"artifacts written under {args.out_dir}")
    return 0 if baseline["verdict"] == "PASS" else 3


if __name__ == "__main__":
    raise SystemExit(main())
