"""Run the local public chat gateway on loopback (M14 task 1.2 local slice)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from poc.chat.public_chat_service import create_app
from poc.model_gateway.role_model_config import RoleModelConfigService
from poc.model_gateway.role_router import RoleModelRouter
from poc.scheduler.agent_roster import WorkType
from poc.security.model_secret_store import LocalModelSecretStore

ALLOWED_HOSTS = ("127.0.0.1", "0.0.0.0")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the local AQS public chat gateway")
    parser.add_argument("--database", type=Path, default=ROOT / "artifacts" / "public-chat.sqlite3")
    parser.add_argument("--tasks-database", type=Path, default=None)
    parser.add_argument("--research-database", type=Path, default=None)
    parser.add_argument("--model-config-database", type=Path, default=None)
    parser.add_argument("--model-secrets-dir", type=Path, default=None)
    parser.add_argument("--tdx-futures-dir", type=Path, default=None)
    parser.add_argument("--stock-csv-dir", type=Path, default=None)
    parser.add_argument("--research-out-dir", type=Path, default=None)
    parser.add_argument(
        "--worker-work-type",
        choices=[item.value for item in WorkType],
        default=WorkType.BACKTEST.value,
    )
    parser.add_argument(
        "--worker-loop-interval",
        type=float,
        default=None,
        help="start the local periodic task loop with this interval in seconds",
    )
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--host",
        choices=ALLOWED_HOSTS,
        default="127.0.0.1",
        help=(
            "bind address; keep 127.0.0.1 for local use and use 0.0.0.0 only inside a "
            "loopback-published container"
        ),
    )
    return parser


def main() -> None:
    args = build_parser().parse_args()
    args.database.parent.mkdir(parents=True, exist_ok=True)
    model_router = None
    if args.model_config_database is not None:
        secrets_dir = (
            args.model_secrets_dir
            if args.model_secrets_dir is not None
            else args.model_config_database.parent / "model-secrets"
        )
        model_service = RoleModelConfigService(
            args.model_config_database, LocalModelSecretStore(secrets_dir)
        )
        model_router = RoleModelRouter(model_service)
    uvicorn.run(
        create_app(
            args.database,
            tasks_database=args.tasks_database,
            research_database=args.research_database,
            worker_work_type=WorkType(args.worker_work_type),
            worker_loop_interval=args.worker_loop_interval,
            model_router=model_router,
            tdx_futures_dir=args.tdx_futures_dir,
            stock_csv_dir=args.stock_csv_dir,
            research_out_dir=args.research_out_dir,
        ),
        host=args.host,
        port=args.port,
    )


if __name__ == "__main__":
    main()
