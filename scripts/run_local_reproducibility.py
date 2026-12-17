"""Render a local reproducibility note for supplied data and dependency files."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from poc.research.local_reproducibility_note import (
    ReproducibilityRejected,
    build_reproducibility_note,
    note_digest,
    render_reproducibility_markdown,
)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Render a local reproducibility note (data, dependencies, environment)"
    )
    parser.add_argument("--data", type=Path, action="append", required=True)
    parser.add_argument("--dependency", type=Path, action="append", default=[])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        note = build_reproducibility_note(args.data, args.dependency)
        markdown = render_reproducibility_markdown(note)
    except ReproducibilityRejected as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    if args.output is not None:
        try:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(markdown, encoding="utf-8", newline="\n")
        except OSError as exc:
            print(f"错误：{exc}", file=sys.stderr)
            raise SystemExit(2) from exc
        print(f"复现说明证据摘要：{note_digest(note)}")
        print(f"已写入：{args.output}")
    else:
        print(markdown, end="")


if __name__ == "__main__":
    main()
