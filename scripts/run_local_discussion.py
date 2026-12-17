"""Run one local research-discussion round where each participant uses its role model."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from poc.model_gateway.role_model_config import RoleModelConfigService
from poc.model_gateway.role_router import RoleCallRejected, RoleModelRouter
from poc.scheduler.agent_roster import AgentId
from poc.scheduler.discussion import DiscussionRejected, SyntheticDiscussion
from poc.scheduler.discussion_llm import (
    DiscussionModelRejected,
    generate_statement_with_role_model,
)
from poc.security.model_secret_store import LocalModelSecretStore


def _parse_participants(raw: str) -> frozenset[AgentId]:
    items = [item.strip() for item in raw.split(",") if item.strip()]
    if not items:
        raise DiscussionModelRejected("--participants must list at least one agent id")
    parsed: set[AgentId] = set()
    for item in items:
        try:
            parsed.add(AgentId(item))
        except ValueError as exc:
            raise DiscussionModelRejected(f"unknown agent id: {item}") from exc
    return frozenset(parsed)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run one local discussion round where each participant uses its role model"
    )
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--topic", required=True)
    parser.add_argument("--goal", required=True)
    parser.add_argument("--end-condition", required=True)
    parser.add_argument(
        "--participants", required=True, help="comma separated agent ids, e.g. A02,A06"
    )
    parser.add_argument("--max-rounds", type=int, default=1)
    parser.add_argument("--model-config-database", type=Path, required=True)
    parser.add_argument("--model-secrets-dir", type=Path, required=True)
    parser.add_argument(
        "--evidence-ref",
        action="append",
        default=[],
        help="repeatable evidence reference id attached to each generated statement",
    )
    parser.add_argument("--actor", default="HUMAN-LOCAL")
    args = parser.parse_args()
    try:
        participants = _parse_participants(args.participants)
        secrets = LocalModelSecretStore(args.model_secrets_dir)
        service = RoleModelConfigService(args.model_config_database, secrets)
        router = RoleModelRouter(service)
        for agent in sorted(participants):
            router.preflight(agent)
        discussion = SyntheticDiscussion(args.database)
        try:
            session = discussion.open_session(
                args.topic,
                args.goal,
                args.end_condition,
                participants,
                max_rounds=args.max_rounds,
            )
            session_id = session["session_id"]
            print(f"讨论编号：{session_id}")
            for agent in sorted(participants):
                produced = generate_statement_with_role_model(
                    discussion,
                    session_id,
                    agent,
                    router,
                    evidence_refs=tuple(args.evidence_ref),
                    actor=args.actor,
                )
                print(
                    f"{produced.agent_id}（{produced.provider} / {produced.model}）："
                    f"{produced.claim}"
                )
            after = discussion.close_round(session_id)
            print(f"讨论状态：{after['status'].value}")
            if after.get("block_reason"):
                print(f"阻塞原因：{after['block_reason']}")
            print(f"当前轮次：{after['round']} / {after['max_rounds']}")
        finally:
            discussion.engine.dispose()
    except (RoleCallRejected, DiscussionModelRejected, DiscussionRejected) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc


if __name__ == "__main__":
    main()
