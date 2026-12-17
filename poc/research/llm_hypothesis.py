"""Model-assisted local research-hypothesis candidates with deterministic fallback.

The candidate is still filled from local daily-bar metadata and declared template
parameters. A role-configured model (default A02 Research Agent) may rewrite the template
seed statement into one JSON ``{"statement": "..."}`` object; the output is schema-checked
and any transport or schema failure falls back deterministically to the local template
candidate with the reason recorded. Model output is never treated as validated evidence,
preregistration or human confirmation.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
from typing import Any

from poc.model_gateway.role_router import (
    RoleCallFailed,
    RoleCallRejected,
    RoleMessage,
    RoleModelRouter,
    messages_digest,
)
from poc.research.local_hypothesis_templates import (
    HypothesisTemplateRejected,
    LocalHypothesisCandidate,
    candidate_digest,
    generate_hypothesis_candidate,
)
from poc.scheduler.agent_roster import ROLES, AgentId

LLM_HYPOTHESIS_FORMAT = "aqs-local-hypothesis-llm-v1"
GENERATION_FORMAT = "aqs-local-hypothesis-generation-v1"
DEFAULT_AGENT = AgentId.A02
STATEMENT_MIN = 10
STATEMENT_MAX = 600
_FORBIDDEN_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class LlmHypothesisRejected(ValueError):
    """The model-assisted hypothesis request is invalid or the role model is unavailable."""


@dataclass(frozen=True, slots=True)
class HypothesisGeneration:
    candidate: LocalHypothesisCandidate
    engine: str
    agent_id: str
    provider: str | None
    model: str | None
    prompt_digest: str
    response_digest: str | None
    fallback_reason: str | None
    latency_ms: int | None


def _validate_agent(agent_id: object) -> AgentId:
    if isinstance(agent_id, AgentId):
        return agent_id
    if not isinstance(agent_id, str):
        raise LlmHypothesisRejected("agent_id must be an agent id such as A02")
    try:
        return AgentId(agent_id)
    except ValueError as exc:
        raise LlmHypothesisRejected(f"unknown agent id: {agent_id}") from exc


def build_hypothesis_messages(
    candidate: LocalHypothesisCandidate, agent_id: AgentId = DEFAULT_AGENT
) -> list[RoleMessage]:
    """Build the role/system and metadata/user prompt for one candidate seed."""
    if not isinstance(candidate, LocalHypothesisCandidate):
        raise LlmHypothesisRejected("candidate must be a LocalHypothesisCandidate")
    role = ROLES[_validate_agent(agent_id)]
    system = (
        f"你是 AQS 本地研究系统中的 {role.agent_id.value} {role.name}（{role.responsibility}）。"
        "你的任务是把给定的确定性假设模板元数据改写为一条可检验的中文研究假设陈述。"
        "要求：1) 只描述待检验假设，不声称已获验证，不给出概率、收益保证或投资建议；"
        "2) 保留标的、回看天数、预测天数与阈值 tick 数值；"
        '3) 只输出一个 JSON 对象，格式为 {"statement": "..."}，不要输出其他文字或代码块标记；'
        f"4) statement 长度 {STATEMENT_MIN} 到 {STATEMENT_MAX} 个字符，单行中文。"
    )
    user = (
        f"标的：{candidate.instrument}\n"
        f"周期：{candidate.timeframe}\n"
        f"模板：{candidate.template}（{candidate.template_label}）\n"
        f"回看交易日：{candidate.lookback_days}\n"
        f"预测交易日：{candidate.horizon_days}\n"
        f"阈值 tick：{candidate.threshold_ticks}\n"
        f"日线数：{candidate.bar_count}；区间：{candidate.first_day} 至 {candidate.last_day}\n"
        f"模板参考陈述（仅作语义参考，可改写但不得改变参数含义）：{candidate.statement}\n"
        '请输出 JSON：{"statement": "..."}'
    )
    return [RoleMessage("system", system), RoleMessage("user", user)]


def _strip_single_fence(content: str) -> str:
    text = content.strip()
    if not text.startswith("```"):
        return text
    lines = text.splitlines()
    if len(lines) < 3 or lines[-1].strip() != "```":
        raise LlmHypothesisRejected("模型输出代码块不完整")
    header = lines[0].strip().lower()
    if header not in {"```", "```json"}:
        raise LlmHypothesisRejected("模型输出代码块语言标记不受支持")
    return "\n".join(lines[1:-1]).strip()


def parse_llm_statement(content: object) -> str:
    """Strictly parse one ``{"statement": "..."}`` JSON object from model output."""
    if not isinstance(content, str):
        raise LlmHypothesisRejected("模型输出必须是字符串")
    text = _strip_single_fence(content)
    if not text:
        raise LlmHypothesisRejected("模型输出为空")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LlmHypothesisRejected("模型输出不是合法 JSON") from exc
    if not isinstance(data, dict) or set(data) != {"statement"}:
        raise LlmHypothesisRejected('模型输出必须是仅含 "statement" 的 JSON 对象')
    statement = data["statement"]
    if not isinstance(statement, str):
        raise LlmHypothesisRejected("statement 必须是字符串")
    cleaned = statement.strip()
    if not STATEMENT_MIN <= len(cleaned) <= STATEMENT_MAX:
        raise LlmHypothesisRejected(
            f"statement 长度必须在 {STATEMENT_MIN}-{STATEMENT_MAX} 个字符之间"
        )
    if _FORBIDDEN_CONTROL.search(cleaned):
        raise LlmHypothesisRejected("statement 不能包含控制字符或换行")
    return cleaned


def _llm_candidate_id(
    agent_id: str,
    provider: str,
    model: str,
    base: LocalHypothesisCandidate,
    statement: str,
) -> str:
    payload = json.dumps(
        [
            LLM_HYPOTHESIS_FORMAT,
            agent_id,
            provider,
            model,
            base.template,
            base.instrument,
            base.timeframe,
            base.lookback_days,
            base.horizon_days,
            base.threshold_ticks,
            statement,
            base.source_digest,
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return f"CAND-{sha256(payload.encode('utf-8')).hexdigest()[:12].upper()}"


def generate_hypothesis_with_model(
    csv_path: Path,
    *,
    router: RoleModelRouter,
    agent_id: str | AgentId = DEFAULT_AGENT,
    template: str = "momentum",
    lookback_days: int = 20,
    horizon_days: int = 5,
    threshold_ticks: int = 50,
    fallback: bool = True,
    actor: str = "HUMAN-LOCAL",
) -> HypothesisGeneration:
    """Generate a candidate statement with the role's model or fall back to the template."""
    if not isinstance(router, RoleModelRouter):
        raise LlmHypothesisRejected("router must be a RoleModelRouter")
    agent = _validate_agent(agent_id)
    if not isinstance(fallback, bool):
        raise LlmHypothesisRejected("fallback must be a boolean")
    try:
        base = generate_hypothesis_candidate(
            csv_path,
            template=template,
            lookback_days=lookback_days,
            horizon_days=horizon_days,
            threshold_ticks=threshold_ticks,
        )
    except HypothesisTemplateRejected as exc:
        raise LlmHypothesisRejected(str(exc)) from exc
    messages = build_hypothesis_messages(base, agent)
    prompt_digest = messages_digest(messages)
    try:
        reply = router.invoke(agent, messages, actor=actor)
    except RoleCallRejected as exc:
        raise LlmHypothesisRejected(f"角色模型不可用：{exc}") from exc
    except RoleCallFailed as exc:
        if not fallback:
            raise LlmHypothesisRejected(f"模型调用失败：{exc}") from exc
        return HypothesisGeneration(
            candidate=base,
            engine="template_fallback",
            agent_id=agent.value,
            provider=None,
            model=None,
            prompt_digest=prompt_digest,
            response_digest=None,
            fallback_reason=f"call_failed: {exc}",
            latency_ms=None,
        )
    try:
        statement = parse_llm_statement(reply.content)
    except LlmHypothesisRejected as exc:
        if not fallback:
            raise
        return HypothesisGeneration(
            candidate=base,
            engine="template_fallback",
            agent_id=agent.value,
            provider=reply.provider,
            model=reply.model,
            prompt_digest=prompt_digest,
            response_digest=reply.response_digest,
            fallback_reason=f"invalid_output: {exc}",
            latency_ms=reply.latency_ms,
        )
    candidate = replace(
        base,
        candidate_id=_llm_candidate_id(agent.value, reply.provider, reply.model, base, statement),
        statement=statement,
    )
    return HypothesisGeneration(
        candidate=candidate,
        engine="llm",
        agent_id=agent.value,
        provider=reply.provider,
        model=reply.model,
        prompt_digest=prompt_digest,
        response_digest=reply.response_digest,
        fallback_reason=None,
        latency_ms=reply.latency_ms,
    )


def generation_evidence(result: HypothesisGeneration) -> bytes:
    """Canonical bytes describing how one candidate was generated."""
    if not isinstance(result, HypothesisGeneration):
        raise LlmHypothesisRejected("result must be a HypothesisGeneration")
    if not isinstance(result.candidate, LocalHypothesisCandidate):
        raise LlmHypothesisRejected("result.candidate must be a LocalHypothesisCandidate")
    payload: dict[str, Any] = {
        "format": GENERATION_FORMAT,
        "engine": result.engine,
        "candidate_id": result.candidate.candidate_id,
        "candidate_digest": candidate_digest(result.candidate),
        "agent_id": result.agent_id,
        "provider": result.provider,
        "model": result.model,
        "prompt_digest": result.prompt_digest,
        "response_digest": result.response_digest,
        "fallback_reason": result.fallback_reason,
        "template": result.candidate.template,
        "instrument": result.candidate.instrument,
        "source_digest": result.candidate.source_digest,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "ascii"
    )


def generation_digest(result: HypothesisGeneration) -> str:
    return sha256(generation_evidence(result)).hexdigest()


def render_generation_markdown(result: HypothesisGeneration) -> str:
    """Render one generation result with provenance, fallback reason and usage boundary."""
    if not isinstance(result, HypothesisGeneration):
        raise LlmHypothesisRejected("result must be a HypothesisGeneration")
    candidate = result.candidate
    if result.engine == "llm":
        boundary = (
            f"本候选由本地配置的角色模型（{result.agent_id} / {result.provider} / "
            f"{result.model}）依据本地模板元数据生成假设陈述，输出已通过严格 JSON schema 校验；"
            "模型输出不根据历史收益验证假设，不构成预注册或人工确认，使用前须由人工确认并通过"
            "本地研究课题登记流程登记为 `HYP-` 研究课题。"
        )
        engine_label = "角色模型生成（llm）"
    else:
        boundary = (
            f"模型调用或输出校验未通过，已确定性回退到本地模板（原因：{result.fallback_reason}）；"
            "回退结果不含任何模型生成内容，不构成 AI 验证结论、预注册或人工确认，使用前须由人工"
            "确认并登记为 `HYP-` 研究课题。"
        )
        engine_label = "本地模板回退（template_fallback）"
    threshold_yuan = f"{candidate.threshold_ticks / 100:.2f}"
    lines = [
        f"# 本地研究假设生成：{candidate.candidate_id}",
        "",
        boundary,
        "",
        f"- 候选编号：`{candidate.candidate_id}`",
        f"- 生成方式：{engine_label}",
        f"- 角色：`{result.agent_id}`",
    ]
    if result.provider is not None and result.model is not None:
        lines.append(f"- 模型：`{result.provider}` / `{result.model}`")
    if result.fallback_reason is not None:
        lines.append(f"- 回退原因：`{result.fallback_reason}`")
    lines.extend(
        [
            f"- 模板：`{candidate.template}`（{candidate.template_label}）",
            f"- 标的 / 周期：`{candidate.instrument}` / `{candidate.timeframe}`",
            (
                f"- 生成参数：回看 {candidate.lookback_days} 个交易日、"
                f"预测 {candidate.horizon_days} 个交易日、"
                f"阈值 {candidate.threshold_ticks} tick（{threshold_yuan} 元）"
            ),
            (
                f"- 数据来源摘要：`{candidate.source_digest}`；"
                f"日线数 {candidate.bar_count}；区间 {candidate.first_day} 至 {candidate.last_day}"
            ),
            f"- 提示词摘要：`{result.prompt_digest}`",
        ]
    )
    if result.response_digest is not None:
        lines.append(f"- 模型响应摘要：`{result.response_digest}`")
    lines.extend(
        [
            f"- 候选证据摘要：`{candidate_digest(candidate)}`",
            f"- 生成证据摘要：`{generation_digest(result)}`",
            "",
            "## 假设陈述",
            "",
            f"> {candidate.statement}",
            "",
            "## 使用边界",
            "",
            "- 仅描述待检验假设候选，不含验证结论、概率或收益保证。",
            "- 历史数据只用于确认来源与样本区间，不代表假设已被数据支持。",
            "- 模型生成或模板回退结果均须人工确认后才能登记为研究课题。",
            "",
        ]
    )
    return "\n".join(lines)
