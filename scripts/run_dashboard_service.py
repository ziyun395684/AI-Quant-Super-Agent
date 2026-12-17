"""Run the local read-only console (phase one) on loopback."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from poc.dashboard.overview_service import create_app

ALLOWED_HOSTS = ("127.0.0.1", "0.0.0.0")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the local AQS read-only console")
    parser.add_argument("--database", type=Path, default=ROOT / "artifacts" / "research.sqlite3")
    parser.add_argument("--chat-database", type=Path, default=None)
    parser.add_argument("--tasks-database", type=Path, default=None)
    parser.add_argument("--model-config-database", type=Path, default=None)
    parser.add_argument("--model-secrets-dir", type=Path, default=None)
    parser.add_argument("--tdx-futures-dir", type=Path, default=None)
    parser.add_argument("--stock-csv-dir", type=Path, default=None)
    parser.add_argument("--research-out-dir", type=Path, default=None)
    parser.add_argument("--dist", type=Path, default=ROOT / "frontend" / "dist")
    parser.add_argument("--port", type=int, default=8766)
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
    app = create_app(
        args.database,
        chat_database=args.chat_database,
        tasks_database=args.tasks_database,
        dist=args.dist,
        model_config_database=args.model_config_database,
        model_secrets_dir=args.model_secrets_dir,
        tdx_futures_dir=args.tdx_futures_dir,
        stock_csv_dir=args.stock_csv_dir,
        research_out_dir=args.research_out_dir,
    )
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
