"""Validate a local data-source config, load with fallback, or cross-check sources."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from poc.data.local_data_sources import (
    AllDataSourcesFailed,
    DataSourceRejected,
    cross_check_sources,
    load_data_source_config,
    load_with_fallback,
    render_config_summary,
    render_cross_check,
    render_data_source_template,
    render_fallback_load,
)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Validate local data sources, load primary with backups, or cross-check"
    )
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--validate", action="store_true")
    parser.add_argument("--load", action="store_true")
    parser.add_argument("--cross-check", action="store_true")
    parser.add_argument("--print-template", action="store_true")
    args = parser.parse_args()
    modes = [args.validate, args.load, args.cross_check, args.print_template]
    if sum(modes) != 1:
        parser.error("exactly one action flag is required")
    if args.print_template:
        print(render_data_source_template(), end="")
        return
    if args.config is None:
        parser.error("--config is required")
    try:
        config = load_data_source_config(args.config)
    except DataSourceRejected as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    if args.validate:
        print(render_config_summary(config), end="")
        return
    if args.load:
        try:
            result = load_with_fallback(config)
        except AllDataSourcesFailed as exc:
            print(f"错误：{exc}", file=sys.stderr)
            raise SystemExit(2) from exc
        print(render_fallback_load(result), end="")
        return
    try:
        results = cross_check_sources(config)
    except DataSourceRejected as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    print(render_cross_check(results), end="")
    if results and any(not result.ok for result in results):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
