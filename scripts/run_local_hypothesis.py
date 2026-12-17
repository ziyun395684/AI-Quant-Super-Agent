"""Fill a local research-hypothesis candidate from a template or a role-configured model."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from poc.model_gateway.role_model_config import RoleModelConfigService
from poc.model_gateway.role_router import RoleModelRouter
from poc.research.llm_hypothesis import (
    LlmHypothesisRejected,
    generate_hypothesis_with_model,
    generation_digest,
    render_generation_markdown,
)
from poc.research.local_hypothesis_templates import (
    TEMPLATES,
    HypothesisTemplateRejected,
    candidate_digest,
    generate_hypothesis_candidate,
    render_hypothesis_markdown,
)
from poc.security.model_secret_store import LocalModelSecretStore


def _run_template(args: argparse.Namespace) -> str:
    candidate = generate_hypothesis_candidate(
        args.csv,
        template=args.template,
        lookback_days=args.lookback_days,
        horizon_days=args.horizon_days,
        threshold_ticks=args.threshold_ticks,
    )
    markdown = render_hypothesis_markdown(candidate)
    if args.output is not None:
        _write_output(args.output, markdown)
        print(f"假设候选编号：{candidate.candidate_id}")
        print(f"候选证据摘要：{candidate_digest(candidate)}")
        print(f"已写入：{args.output}")
    else:
        print(markdown, end="")
    return ""


def _run_llm(args: argparse.Namespace) -> None:
    if args.model_config_database is None or args.model_secrets_dir is None:
        raise LlmHypothesisRejected(
            "--engine llm 需要同时提供 --model-config-database 与 --model-secrets-dir"
        )
    secrets = LocalModelSecretStore(args.model_secrets_dir)
    service = RoleModelConfigService(args.model_config_database, secrets)
    router = RoleModelRouter(service)
    result = generate_hypothesis_with_model(
        args.csv,
        router=router,
        agent_id=args.agent_id,
        template=args.template,
        lookback_days=args.lookback_days,
        horizon_days=args.horizon_days,
        threshold_ticks=args.threshold_ticks,
        fallback=True,
        actor=args.actor,
    )
    markdown = render_generation_markdown(result)
    if args.output is not None:
        _write_output(args.output, markdown)
        print(f"假设候选编号：{result.candidate.candidate_id}")
        print(f"生成方式：{result.engine}")
        print(f"生成证据摘要：{generation_digest(result)}")
        print(f"已写入：{args.output}")
    else:
        print(markdown, end="")


def _write_output(path: Path, markdown: str) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(markdown, encoding="utf-8", newline="\n")
    except OSError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fill a local research-hypothesis candidate from a template or role model"
    )
    parser.add_argument("--csv", type=Path, required=True)
    parser.add_argument("--template", choices=TEMPLATES, required=True)
    parser.add_argument("--lookback-days", type=int, default=20)
    parser.add_argument("--horizon-days", type=int, default=5)
    parser.add_argument("--threshold-ticks", type=int, default=50)
    parser.add_argument("--engine", choices=("template", "llm"), default="template")
    parser.add_argument("--model-config-database", type=Path)
    parser.add_argument("--model-secrets-dir", type=Path)
    parser.add_argument("--agent-id", default="A02")
    parser.add_argument("--actor", default="HUMAN-LOCAL")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.engine == "llm":
        if args.model_config_database is None or args.model_secrets_dir is None:
            parser.error("--engine llm requires --model-config-database and --model-secrets-dir")
        try:
            _run_llm(args)
        except LlmHypothesisRejected as exc:
            print(f"错误：{exc}", file=sys.stderr)
            raise SystemExit(2) from exc
        return
    try:
        _run_template(args)
    except HypothesisTemplateRejected as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc


if __name__ == "__main__":
    main()
