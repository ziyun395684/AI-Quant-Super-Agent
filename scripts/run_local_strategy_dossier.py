"""Render a local strategy dossier document from the local strategy registry."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from poc.research.local_strategy_dossier import (
    DossierRejected,
    render_local_strategy_dossier_markdown,
    strategy_dossier_digest,
    write_local_strategy_dossier,
)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Render a local strategy dossier (description, source, parameters, risk)"
    )
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--strategy-id", required=True)
    parser.add_argument("--version", type=int, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        dossier = write_local_strategy_dossier(args.database, args.strategy_id, args.version)
        markdown = render_local_strategy_dossier_markdown(dossier)
    except DossierRejected as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    if args.output is not None:
        try:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(markdown, encoding="utf-8", newline="\n")
        except OSError as exc:
            print(f"错误：{exc}", file=sys.stderr)
            raise SystemExit(2) from exc
        print(f"本地策略档案：{dossier.strategy_id} v{dossier.version}")
        print(f"代码摘要：{dossier.code_digest}")
        print(f"档案摘要：{strategy_dossier_digest(dossier)}")
        print(f"已写入：{args.output}")
    else:
        print(markdown, end="")


if __name__ == "__main__":
    main()
