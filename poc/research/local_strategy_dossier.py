"""Deterministic local strategy dossier documents from the local strategy registry.

The dossier restates what the local registry already stores for one immutable
version: the exact registered source code, the literal ``PARAMETERS`` mapping and
deterministic risk/applicability notes derived from those parameters.  It does not
run the strategy, does not invent backtest results and is not a formal delivery
dossier (DEL-001/002/003/009 formal acceptance stays in phase two).
"""

from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from poc.research.local_strategy_registry import (
    LocalStrategyRegistry,
    StrategyCodeRejected,
    StrategyRegistryRejected,
    StrategyVersion,
    validate_strategy_code,
)

DOSSIER_FORMAT = "aqs-local-strategy-dossier-v1"
REQUIRED_INTERFACES = ("generate_signal", "manage_position", "check_risk")
_FENCE_RUN = re.compile(r"`+")


class DossierRejected(ValueError):
    """The requested strategy version cannot be turned into an honest local dossier."""


@dataclass(frozen=True, slots=True)
class LocalStrategyDossier:
    strategy_id: str
    version: int
    code_digest: str
    parent_version: int | None
    message: str
    created_at: str
    parameters: dict[str, object]
    interfaces: tuple[str, ...]
    source_code: str
    predecessor_count: int
    iteration_count: int


def _parse_module(code: object) -> ast.Module:
    if not isinstance(code, str) or not code.strip():
        raise DossierRejected("strategy code must be a non-empty string")
    try:
        return ast.parse(code)
    except SyntaxError as exc:
        raise DossierRejected("strategy code is not valid Python") from exc


def _parameters_node(module: ast.Module) -> ast.expr:
    found: list[ast.expr] = []
    for node in module.body:
        if isinstance(node, ast.Assign):
            if any(
                isinstance(target, ast.Name) and target.id == "PARAMETERS"
                for target in node.targets
            ):
                found.append(node.value)
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "PARAMETERS"
        ):
            if node.value is None:
                raise DossierRejected("PARAMETERS assignment has no value")
            found.append(node.value)
    if not found:
        raise DossierRejected("PARAMETERS assignment is missing")
    if len(found) > 1:
        raise DossierRejected("PARAMETERS must be assigned exactly once")
    return found[0]


def extract_strategy_parameters(code: str) -> dict[str, object]:
    """Read the literal ``PARAMETERS`` mapping without executing the strategy code."""
    node = _parameters_node(_parse_module(code))
    try:
        value = ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError) as exc:
        raise DossierRejected("PARAMETERS must be a literal mapping") from exc
    if not isinstance(value, dict):
        raise DossierRejected("PARAMETERS must be a literal mapping")
    if not value:
        raise DossierRejected("PARAMETERS must not be empty")
    for key in value:
        if not isinstance(key, str) or not key.strip():
            raise DossierRejected("PARAMETERS keys must be non-empty strings")
        if any(ord(ch) < 32 for ch in key):
            raise DossierRejected("PARAMETERS keys must not contain control characters")
    try:
        json.dumps(value, sort_keys=True, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise DossierRejected("PARAMETERS values must be JSON-compatible") from exc
    return dict(value)


def detect_strategy_interfaces(code: str) -> tuple[str, ...]:
    """Return the required top-level interface functions actually defined in the code."""
    module = _parse_module(code)
    defined = {
        node.name
        for node in module.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    }
    return tuple(name for name in REQUIRED_INTERFACES if name in defined)


def _verified_record(
    registry: LocalStrategyRegistry, strategy_id: str, version: int
) -> StrategyVersion:
    if not isinstance(registry, LocalStrategyRegistry):
        raise DossierRejected("registry must be a LocalStrategyRegistry")
    if not isinstance(strategy_id, str) or not strategy_id.strip():
        raise DossierRejected("strategy id must be a non-empty string")
    if type(version) is not int or version <= 0:
        raise DossierRejected("version must be a positive integer")
    try:
        record = registry.get_version(strategy_id, version)
    except KeyError as exc:
        raise DossierRejected(f"strategy version not found: {strategy_id} v{version}") from exc
    except StrategyRegistryRejected as exc:
        raise DossierRejected(str(exc)) from exc
    try:
        normalized, digest = validate_strategy_code(record.code, require_interfaces=False)
    except StrategyCodeRejected as exc:
        raise DossierRejected(f"stored strategy code failed validation: {exc}") from exc
    if normalized != record.code or digest != record.code_digest:
        raise DossierRejected("strategy code digest mismatch")
    return record


def build_local_strategy_dossier(
    registry: LocalStrategyRegistry, strategy_id: str, version: int
) -> LocalStrategyDossier:
    """Assemble the local dossier for one immutable registered strategy version."""
    record = _verified_record(registry, strategy_id, version)
    parameters = extract_strategy_parameters(record.code)
    interfaces = detect_strategy_interfaces(record.code)
    if interfaces != REQUIRED_INTERFACES:
        raise DossierRejected("strategy code is missing required interface functions")
    versions = registry.list_versions(record.strategy_id)
    predecessors = sum(1 for item in versions if item.version < record.version)
    iterations = registry.list_iterations(record.strategy_id)
    return LocalStrategyDossier(
        strategy_id=record.strategy_id,
        version=record.version,
        code_digest=record.code_digest,
        parent_version=record.parent_version,
        message=record.message,
        created_at=record.created_at.isoformat(timespec="microseconds"),
        parameters=parameters,
        interfaces=interfaces,
        source_code=record.code,
        predecessor_count=predecessors,
        iteration_count=len(iterations),
    )


def strategy_dossier_digest(dossier: LocalStrategyDossier) -> str:
    """Return a deterministic digest over the dossier content."""
    if not isinstance(dossier, LocalStrategyDossier):
        raise DossierRejected("dossier must be a LocalStrategyDossier")
    payload = json.dumps(
        [
            DOSSIER_FORMAT,
            dossier.strategy_id,
            dossier.version,
            dossier.code_digest,
            dossier.parent_version,
            dossier.message,
            dossier.created_at,
            dossier.parameters,
            list(dossier.interfaces),
            dossier.source_code,
            dossier.predecessor_count,
            dossier.iteration_count,
        ],
        separators=(",", ":"),
        sort_keys=True,
        ensure_ascii=True,
    ).encode("ascii")
    return sha256(payload).hexdigest()


def _json_value(value: object) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)


def _fence(code: str) -> str:
    longest = max((len(match.group(0)) for match in _FENCE_RUN.finditer(code)), default=0)
    return "`" * max(3, longest + 1)


def _logic_lines(parameters: dict[str, object]) -> list[str]:
    lines: list[str] = []
    if "mode" in parameters:
        mode = parameters["mode"]
        label = {"breakout": "突破", "reversion": "回归"}.get(str(mode), "自定义")
        lines.append(f"- 模式：`{mode!r}`（{label}）")
    if "threshold_ticks" in parameters:
        lines.append(
            f"- 触发阈值：`threshold_ticks={_json_value(parameters['threshold_ticks'])}` tick"
        )
    if "fee_per_change" in parameters:
        lines.append(
            f"- 调仓费用参数：`fee_per_change={_json_value(parameters['fee_per_change'])}`"
        )
    if "initial_cash" in parameters:
        lines.append(f"- 初始资金参数：`initial_cash={_json_value(parameters['initial_cash'])}`")
    if "max_drawdown_pct" in parameters:
        lines.append(
            f"- 回撤约束参数：`max_drawdown_pct={_json_value(parameters['max_drawdown_pct'])}`"
        )
    known = {"mode", "threshold_ticks", "fee_per_change", "initial_cash", "max_drawdown_pct"}
    others = sorted(key for key in parameters if key not in known)
    if others:
        lines.append("- 其他参数：" + "、".join(f"`{key}`" for key in others))
    if not lines:
        lines.append("- 未声明特定逻辑参数，逻辑以注册源代码为准。")
    return lines


def _risk_lines(parameters: dict[str, object]) -> list[str]:
    lines = [
        "- 适用范围：仅限本地个人研究（本地合成夹具或本地日线 PIT 快照），不得用于实盘、真实订单、真实资金或对外生产接口。",
        "- 收益不确定性：历史回测与样本外结果不代表未来表现，本档案不提供任何收益保证。",
    ]
    if "fee_per_change" in parameters:
        lines.append(
            "- 费用敏感性：已声明 `fee_per_change="
            f"{_json_value(parameters['fee_per_change'])}`，费用变化会直接改变盈亏；使用前应以交易成本压力测试复核多档费用倍数。"
        )
    else:
        lines.append(
            "- 费用敏感性：未声明 `fee_per_change`，使用前应补充费用参数并做交易成本压力测试。"
        )
    if "max_drawdown_pct" in parameters:
        lines.append(
            "- 回撤约束：已声明 `max_drawdown_pct="
            f"{_json_value(parameters['max_drawdown_pct'])}`，应在本地回测与样本外评估中核对触发后的实际行为。"
        )
    else:
        lines.append("- 回撤约束：未声明 `max_drawdown_pct`，使用前应补充最大回撤上限等风控约束。")
    if "threshold_ticks" in parameters:
        lines.append(
            "- 参数变更：修改 `threshold_ticks` 等任何参数后必须重新通过自检并登记新版本，不得沿用本档案。"
        )
    else:
        lines.append("- 参数变更：修改任何参数后必须重新通过自检并登记新版本，不得沿用本档案。")
    lines.extend(
        [
            "- 适用条件：仅代码摘要与本档案一致的已登记版本可用；数据来源须已获本地使用授权且 PIT 口径一致。",
            "- 停用条件：代码摘要不符、参数越界或缺失、回测/样本外证据不支持时不得引用本档案；本地通过不等于正式验收。",
        ]
    )
    return lines


def render_local_strategy_dossier_markdown(dossier: LocalStrategyDossier) -> str:
    """Render the dossier as deterministic Chinese Markdown with explicit limits."""
    if not isinstance(dossier, LocalStrategyDossier):
        raise DossierRejected("dossier must be a LocalStrategyDossier")
    digest = strategy_dossier_digest(dossier)
    parent = "无（首个版本）" if dossier.parent_version is None else f"v{dossier.parent_version}"
    message = dossier.message or "（未填写）"
    fence = _fence(dossier.source_code)
    parameter_rows = [
        f"| `{key}` | `{_json_value(dossier.parameters[key])}` |"
        for key in sorted(dossier.parameters)
    ]
    lines = [
        f"# 本地策略研究档案：{dossier.strategy_id} v{dossier.version}",
        "",
        (
            "本档案为本地合成交付文档切片：只重述本地策略注册中心中已登记的不可变版本、"
            "`PARAMETERS` 字面参数与静态接口，不运行策略、不补充任何未记录的回测结果；"
            "不构成正式交付档案（DEL-001/002/003/009 正式验收留二期）。"
        ),
        "",
        f"- 档案格式：`{DOSSIER_FORMAT}`",
        f"- 档案摘要：`{digest}`",
        "",
        "## 1. 策略说明书",
        "",
        f"- 策略编号：`{dossier.strategy_id}`",
        f"- 登记版本：v{dossier.version}（父版本：{parent}）",
        f"- 登记备注：{message}",
        f"- 登记时间：{dossier.created_at}",
        f"- 代码摘要：`{dossier.code_digest}`",
        "- 接口清单：" + "、".join(f"`{name}`" for name in dossier.interfaces),
        "",
        "### 逻辑概要（由已登记参数确定性重述）",
        "",
        *_logic_lines(dossier.parameters),
        "",
        "## 2. 参数及运行配置",
        "",
        "| 参数 | 值 |",
        "| --- | --- |",
        *parameter_rows,
        "",
        "- 运行口径：本地固定收盘夹具 / 本地日线 PIT 回测，下一收盘成交，仅合成账本。",
        f"- 参数来源：本地策略注册中心 v{dossier.version} 源代码中的 `PARAMETERS` 字面量。",
        "",
        "## 3. 完整策略源代码",
        "",
        f"以下代码与本地注册中心 v{dossier.version} 原样一致（代码摘要 `{dossier.code_digest}`）：",
        "",
        f"{fence}python",
        dossier.source_code.rstrip("\n"),
        fence,
        "",
        "## 4. 风险及适用条件说明书",
        "",
        *_risk_lines(dossier.parameters),
        "",
        "## 附录：版本沿革",
        "",
        f"- 前序版本数：{dossier.predecessor_count}",
        f"- 已登记研究迭代数：{dossier.iteration_count}",
        "",
    ]
    return "\n".join(lines)


def write_local_strategy_dossier(
    registry_path: Path, strategy_id: str, version: int
) -> LocalStrategyDossier:
    """Build a dossier from a registry database path."""
    if not isinstance(registry_path, Path):
        raise DossierRejected("registry path must be a Path")
    if not registry_path.exists():
        raise DossierRejected(f"strategy registry database not found: {registry_path}")
    try:
        registry = LocalStrategyRegistry(registry_path)
    except StrategyRegistryRejected as exc:
        raise DossierRejected(str(exc)) from exc
    return build_local_strategy_dossier(registry, strategy_id, version)
