"""Role-model-generated statements for local synthetic research discussions.

Each participant uses its own role model configuration. The model receives the topic,
goal, end condition and recorded statements, must answer with exactly one JSON object
``{"claim": "..."}``, and the validated claim is posted through the existing bounded
discussion store so statement/round rules stay unchanged.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from poc.model_gateway.role_router import (
    RoleCallFailed,
    RoleCallRejected,
    RoleMessage,
    RoleModelRouter,
    messages_digest,
)
from poc.scheduler.agent_roster import ROLES, AgentId
from poc.scheduler.discussion import DiscussionStatus, SyntheticDiscussion

DISCUSSION_STATEMENT_FORMAT = "aqs-discussion-role-statement-v1"
CLAIM_MIN = 3
CLAIM_MAX = 2000
_MAX_CONTEXT_STATEMENTS = 20
_MAX_CONTEXT_CLAIM_CHARS = 300
_FORBIDDEN_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class DiscussionModelRejected(ValueError):
    """The role model cannot produce a valid statement for this discussion."""


@dataclass(frozen=True, slots=True)
class DiscussionModelStatement:
    session_id: str
    agent_id: str
    provider: str
    model: str
    claim: str
    statement_id: str
    round_no: int
    signature: str
    prompt_digest: str
    response_digest: str
    latency_ms: int
    evidence_refs: tuple[str, ...]


def build_discussion_messages(session: dict[str, Any], agent_id: AgentId) -> list[RoleMessage]:
    """Build the role/system and discussion/user prompt for one participant."""
    if not isinstance(agent_id, AgentId):
        raise DiscussionModelRejected("agent_id must be a typed AgentId")
    if not isinstance(session, dict):
        raise DiscussionModelRejected("session must be a discussion snapshot")
    role = ROLES[agent_id]
    system = (
        f"你是 AQS 本地研究协作讨论中的 {role.agent_id.value} {role.name}"
        f"（{role.responsibility}）。请基于讨论主题、目标、结束条件与已有发言，"
        "提出一条推进讨论的新观点或新的证据请求。要求："
        '1) 只输出一个 JSON 对象，格式为 {"claim": "..."}，不要输出其他文字或代码块标记；'
        f"2) claim 长度 {CLAIM_MIN} 到 {CLAIM_MAX} 个字符，单行文本；"
        "3) 不要重复已有结论；不得声称已运行回测、已验证假设或给出投资建议；"
        "4) 不得编造未提供的市场数据或回测结果。"
    )
    statements = session.get("statements") or []
    recent = list(statements)[-_MAX_CONTEXT_STATEMENTS:]
    rendered: list[str] = []
    for item in recent:
        claim = str(item.get("claim", "")).replace("\n", " ")
        if len(claim) > _MAX_CONTEXT_CLAIM_CHARS:
            claim = claim[:_MAX_CONTEXT_CLAIM_CHARS] + "…"
        refs = item.get("evidence_refs") or []
        ref_text = "、".join(str(ref) for ref in refs) if refs else "无"
        rendered.append(
            f"[第 {item.get('round')} 轮] {item.get('agent_id')}（证据：{ref_text}）：{claim}"
        )
    participants = ", ".join(sorted(str(agent) for agent in session.get("participants", ())))
    history = "\n".join(rendered) if rendered else "（暂无发言）"
    user = (
        f"讨论主题：{session.get('topic')}\n"
        f"讨论目标：{session.get('goal')}\n"
        f"结束条件：{session.get('end_condition')}\n"
        f"参与角色：{participants}\n"
        f"当前轮次：第 {session.get('round')} 轮 / 最多 {session.get('max_rounds')} 轮\n"
        f"已有发言：\n{history}\n"
        '请输出 JSON：{"claim": "..."}'
    )
    return [RoleMessage("system", system), RoleMessage("user", user)]


def _strip_single_fence(content: str) -> str:
    text = content.strip()
    if not text.startswith("```"):
        return text
    lines = text.splitlines()
    if len(lines) < 3 or lines[-1].strip() != "```":
        raise DiscussionModelRejected("模型输出代码块不完整")
    header = lines[0].strip().lower()
    if header not in {"```", "```json"}:
        raise DiscussionModelRejected("模型输出代码块语言标记不受支持")
    return "\n".join(lines[1:-1]).strip()


def parse_llm_claim(content: object) -> str:
    """Strictly parse one ``{"claim": "..."}`` JSON object from model output."""
    if not isinstance(content, str):
        raise DiscussionModelRejected("模型输出必须是字符串")
    text = _strip_single_fence(content)
    if not text:
        raise DiscussionModelRejected("模型输出为空")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DiscussionModelRejected("模型输出不是合法 JSON") from exc
    if not isinstance(data, dict) or set(data) != {"claim"}:
        raise DiscussionModelRejected('模型输出必须是仅含 "claim" 的 JSON 对象')
    claim = data["claim"]
    if not isinstance(claim, str):
        raise DiscussionModelRejected("claim 必须是字符串")
    cleaned = claim.strip()
    if not CLAIM_MIN <= len(cleaned) <= CLAIM_MAX:
        raise DiscussionModelRejected(f"claim 长度必须在 {CLAIM_MIN}-{CLAIM_MAX} 个字符之间")
    if _FORBIDDEN_CONTROL.search(cleaned):
        raise DiscussionModelRejected("claim 不能包含控制字符或换行")
    return cleaned


def generate_statement_with_role_model(
    discussion: SyntheticDiscussion,
    session_id: str,
    agent_id: AgentId,
    router: RoleModelRouter,
    *,
    evidence_refs: tuple[str, ...] = (),
    actor: str = "HUMAN-LOCAL",
    now: datetime | None = None,
) -> DiscussionModelStatement:
    """Generate one participant statement with its role model and record it."""
    if not isinstance(discussion, SyntheticDiscussion):
        raise DiscussionModelRejected("discussion must be a SyntheticDiscussion")
    if not isinstance(router, RoleModelRouter):
        raise DiscussionModelRejected("router must be a RoleModelRouter")
    if not isinstance(agent_id, AgentId):
        raise DiscussionModelRejected("agent_id must be a typed AgentId")
    if not isinstance(evidence_refs, tuple) or any(
        not isinstance(ref, str) or not ref.strip() for ref in evidence_refs
    ):
        raise DiscussionModelRejected("evidence_refs must be a tuple of non-empty strings")
    session = discussion.load(session_id)
    if session["status"] is not DiscussionStatus.OPEN:
        raise DiscussionModelRejected(f"discussion is not open (status={session['status'].value})")
    if str(agent_id) not in session["participants"]:
        raise DiscussionModelRejected(f"{agent_id.value} is not a declared participant")
    messages = build_discussion_messages(session, agent_id)
    prompt_digest = messages_digest(messages)
    try:
        reply = router.invoke(agent_id, messages, actor=actor, now=now)
    except RoleCallRejected as exc:
        raise DiscussionModelRejected(f"角色模型不可用：{exc}") from exc
    except RoleCallFailed as exc:
        raise DiscussionModelRejected(f"模型调用失败：{exc}") from exc
    claim = parse_llm_claim(reply.content)
    posted = discussion.statement(session_id, agent_id, claim, evidence_refs, now=now)
    return DiscussionModelStatement(
        session_id=session_id,
        agent_id=agent_id.value,
        provider=reply.provider,
        model=reply.model,
        claim=claim,
        statement_id=str(posted["statement_id"]),
        round_no=int(posted["round"]),
        signature=str(posted["signature"]),
        prompt_digest=prompt_digest,
        response_digest=reply.response_digest,
        latency_ms=reply.latency_ms,
        evidence_refs=evidence_refs,
    )
