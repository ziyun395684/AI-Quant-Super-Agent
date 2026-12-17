"""Manage local strategy code versions, reusable components and research iterations."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from poc.research.local_strategy_registry import (
    STRATEGY_TEMPLATE,
    LocalStrategyRegistry,
    StrategyRegistryRejected,
    record_strategy_iteration,
    register_strategy_component,
    register_strategy_version,
    render_components_markdown,
    render_strategy_markdown,
)


def _read_code(parser: argparse.ArgumentParser, args: argparse.Namespace) -> str:
    if args.code_file is not None:
        try:
            return args.code_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            parser.error(f"cannot read --code-file: {exc}")
    parser.error("--code-file is required")
    raise AssertionError("unreachable")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Register or inspect local strategy versions, components and iterations"
    )
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--register-version", action="store_true")
    parser.add_argument("--show-history", action="store_true")
    parser.add_argument("--register-component", action="store_true")
    parser.add_argument("--list-components", action="store_true")
    parser.add_argument("--record-iteration", action="store_true")
    parser.add_argument("--print-template", action="store_true")
    parser.add_argument("--strategy-id", default=None)
    parser.add_argument("--code-file", type=Path, default=None)
    parser.add_argument("--parent-version", type=int, default=None)
    parser.add_argument("--message", default="")
    parser.add_argument("--name", default=None)
    parser.add_argument("--description", default="")
    parser.add_argument("--from-version", type=int, default=None)
    parser.add_argument("--to-version", type=int, default=None)
    parser.add_argument("--hypothesis-id", default=None)
    parser.add_argument("--note", default="")
    args = parser.parse_args()
    modes = [
        args.print_template,
        args.register_version,
        args.show_history,
        args.register_component,
        args.list_components,
        args.record_iteration,
    ]
    if sum(modes) != 1:
        parser.error("exactly one action flag is required")
    if args.print_template:
        print(STRATEGY_TEMPLATE, end="")
        return
    args.database.parent.mkdir(parents=True, exist_ok=True)
    try:
        registry = LocalStrategyRegistry(args.database)
    except (OSError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc

    if args.list_components:
        print(render_components_markdown(registry.list_components()), end="")
        return

    if args.register_component:
        if args.name is None:
            parser.error("--name is required with --register-component")
        code = _read_code(parser, args)
        try:
            record, created = register_strategy_component(
                registry,
                args.name,
                code,
                description=args.description,
            )
        except StrategyRegistryRejected as exc:
            print(f"错误：{exc}", file=sys.stderr)
            raise SystemExit(2) from exc
        label = "已登记策略组件" if created else "已存在相同策略组件"
        print(f"{label}：{record.component_id}（{record.name} v{record.version}）")
        print(f"代码摘要：{record.code_digest}")
        return

    if args.strategy_id is None:
        parser.error("--strategy-id is required for this action")

    if args.show_history:
        try:
            text = render_strategy_markdown(registry, args.strategy_id)
        except StrategyRegistryRejected as exc:
            print(f"错误：{exc}", file=sys.stderr)
            raise SystemExit(2) from exc
        print(text, end="")
        return

    if args.register_version:
        code = _read_code(parser, args)
        try:
            record, created = register_strategy_version(
                registry,
                args.strategy_id,
                code,
                parent_version=args.parent_version,
                message=args.message,
            )
        except StrategyRegistryRejected as exc:
            print(f"错误：{exc}", file=sys.stderr)
            raise SystemExit(2) from exc
        label = "已登记策略版本" if created else "已存在相同策略版本"
        print(f"{label}：{record.strategy_id} v{record.version}")
        print(f"父版本：{record.parent_version if record.parent_version is not None else '无'}")
        print(f"代码摘要：{record.code_digest}")
        return

    if args.from_version is None or args.to_version is None:
        parser.error("--from-version and --to-version are required with --record-iteration")
    try:
        iteration, created = record_strategy_iteration(
            registry,
            args.strategy_id,
            from_version=args.from_version,
            to_version=args.to_version,
            note=args.note,
            hypothesis_id=args.hypothesis_id,
        )
    except (KeyError, StrategyRegistryRejected) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    label = "已登记研究迭代" if created else "已存在相同研究迭代"
    print(f"{label}：{iteration.iteration_id}")
    print(f"策略：{iteration.strategy_id} v{iteration.from_version} → v{iteration.to_version}")


if __name__ == "__main__":
    main()
