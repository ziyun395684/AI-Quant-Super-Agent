"""Deterministic local strategy logic design, code generation, self-test and repair.

This is a template-driven local slice: it does not call an AI model and does not claim a
production strategy generator.  Generated code is rendered from a small rule catalog,
checked by the existing AST static guard, and exercised by a restricted AST interpreter
(no ``exec``/``eval`` of generated code) against fixed deterministic signal, position and
risk vectors.  Repair is limited to mechanical normalization of parameters and line
endings; unsafe or semantically broken code stays failed and is reported as such.
"""

from __future__ import annotations

import ast
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from poc.research.local_strategy_registry import (
    LocalStrategyRegistry,
    StrategyRegistryRejected,
    StrategyVersion,
    register_strategy_version,
    validate_strategy_code,
)

FORGE_FORMAT = "aqs-local-strategy-forge-v1"
MODES = ("breakout", "reversion")
_MAX_STEPS = 2000
_NO_RETURN = object()
_SAFE_CALLS = ("int", "abs", "len", "min", "max")


class ForgeRejected(ValueError):
    """The strategy logic spec or candidate code cannot be forged or self-tested."""


@dataclass(frozen=True, slots=True)
class StrategyLogic:
    mode: str
    threshold_ticks: int
    fee_per_change: int
    initial_cash: int
    max_drawdown_pct: int
    entry_rule: str
    exit_rule: str
    risk_rule: str
    reference_field: str = "reference_ticks"


@dataclass(frozen=True, slots=True)
class SelfTestResult:
    name: str
    passed: bool
    detail: str


@dataclass(frozen=True, slots=True)
class ForgedStrategy:
    logic: StrategyLogic
    code: str
    code_digest: str
    tests: tuple[SelfTestResult, ...]
    repairs: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return all(test.passed for test in self.tests)


def _bounded_int(value: object, label: str, *, low: int, high: int) -> int:
    if type(value) is not int or value < low or value > high:
        raise ForgeRejected(f"{label} must be an integer in {low}..{high}")
    return value


def design_strategy_logic(
    *,
    mode: str = "breakout",
    threshold_ticks: int = 20,
    fee_per_change: int = 5,
    initial_cash: int = 100_000,
    max_drawdown_pct: int = 20,
    reference_field: str = "reference_ticks",
) -> StrategyLogic:
    """Derive one deterministic rule description from declared spec parameters."""
    if reference_field not in ("reference_ticks", "prior_open_ticks"):
        raise ForgeRejected("unknown strategy reference field")
    reference = "参考收盘价" if reference_field == "reference_ticks" else "上一交易日开盘价"
    if mode not in MODES:
        raise ForgeRejected(f"mode must be one of: {', '.join(MODES)}")
    threshold = _bounded_int(threshold_ticks, "threshold_ticks", low=1, high=10_000)
    fee = _bounded_int(fee_per_change, "fee_per_change", low=0, high=1_000_000)
    cash = _bounded_int(initial_cash, "initial_cash", low=1, high=1_000_000_000_000)
    drawdown = _bounded_int(max_drawdown_pct, "max_drawdown_pct", low=1, high=100)
    if mode == "breakout":
        entry = f"收盘价较{reference}上涨 ≥ {threshold} 跳产生 BUY，下跌 ≥ {threshold} 跳产生 SELL"
    else:
        entry = f"收盘价较{reference}下跌 ≥ {threshold} 跳产生 BUY，上涨 ≥ {threshold} 跳产生 SELL"
    return StrategyLogic(
        mode=mode,
        threshold_ticks=threshold,
        fee_per_change=fee,
        initial_cash=cash,
        max_drawdown_pct=drawdown,
        entry_rule=entry,
        exit_rule="空仓遇 BUY 开多（OPEN_LONG），持多遇 SELL 平仓（CLOSE_LONG），其余保持",
        risk_rule=f"回撤百分比 ≤ {drawdown}% 时允许继续持有或开仓",
        reference_field=reference_field,
    )


def logic_parameters(logic: StrategyLogic) -> dict[str, object]:
    return {
        "initial_cash": logic.initial_cash,
        "threshold_ticks": logic.threshold_ticks,
        "fee_per_change": logic.fee_per_change,
        "mode": logic.mode,
        "max_drawdown_pct": logic.max_drawdown_pct,
    }


def generate_strategy_code(logic: StrategyLogic) -> str:
    """Render interface-compliant strategy code from a designed logic spec."""
    parameters = json.dumps(logic_parameters(logic), ensure_ascii=False)
    return (
        f"PARAMETERS = {parameters}\n"
        "\n"
        "\n"
        "def generate_signal(context):\n"
        '    close_ticks = int(context["close_ticks"])\n'
        f"    reference_ticks = int(context[{json.dumps(logic.reference_field)}])\n"
        "    change_ticks = close_ticks - reference_ticks\n"
        '    threshold_ticks = PARAMETERS["threshold_ticks"]\n'
        '    if PARAMETERS["mode"] == "breakout":\n'
        "        if change_ticks >= threshold_ticks:\n"
        '            return "BUY"\n'
        "        if change_ticks <= -threshold_ticks:\n"
        '            return "SELL"\n'
        '        return "HOLD"\n'
        "    if change_ticks <= -threshold_ticks:\n"
        '        return "BUY"\n'
        "    if change_ticks >= threshold_ticks:\n"
        '        return "SELL"\n'
        '    return "HOLD"\n'
        "\n"
        "\n"
        "def manage_position(signal, state):\n"
        '    units = int(state["units"])\n'
        '    if signal == "BUY" and units == 0:\n'
        '        return "OPEN_LONG"\n'
        '    if signal == "SELL" and units > 0:\n'
        '        return "CLOSE_LONG"\n'
        '    return "HOLD"\n'
        "\n"
        "\n"
        "def check_risk(state):\n"
        '    drawdown_pct = int(state["drawdown_pct"])\n'
        '    return drawdown_pct <= PARAMETERS["max_drawdown_pct"]\n'
    )


class _Program:
    """Restricted AST interpreter for the generated strategy subset (no Python exec)."""

    def __init__(self, code: str) -> None:
        try:
            tree = ast.parse(code)
        except SyntaxError as exc:
            raise ForgeRejected(f"strategy code has invalid syntax: {exc.msg}") from exc
        self.functions: dict[str, ast.FunctionDef] = {}
        self.env: dict[str, object] = {}
        self.steps = 0
        for node in tree.body:
            if isinstance(node, ast.FunctionDef):
                self.functions[node.name] = node
            elif isinstance(node, ast.Assign):
                if len(node.targets) != 1 or not isinstance(node.targets[0], ast.Name):
                    raise ForgeRejected("unsupported top-level assignment")
                self.env[node.targets[0].id] = self._eval(node.value, self.env)
            elif isinstance(node, ast.Expr):
                value = node.value
                if not (isinstance(value, ast.Constant) and isinstance(value.value, str)):
                    raise ForgeRejected("unsupported top-level expression")
            else:
                raise ForgeRejected(f"unsupported top-level statement: {type(node).__name__}")

    def _tick(self) -> None:
        self.steps += 1
        if self.steps > _MAX_STEPS:
            raise ForgeRejected("strategy self-test step limit exceeded")

    def call(self, name: str, *args: object) -> object:
        if not isinstance(name, str):
            raise ForgeRejected("function name must be text")
        function = self.functions.get(name)
        if function is None:
            raise ForgeRejected(f"function is not defined: {name}")
        if (
            function.args.posonlyargs
            or function.args.vararg is not None
            or function.args.kwarg is not None
            or function.args.kwonlyargs
        ):
            raise ForgeRejected(f"unsupported argument syntax: {name}")
        if len(function.args.args) != len(args):
            raise ForgeRejected(
                f"function {name} expects {len(function.args.args)} arguments, got {len(args)}"
            )
        env = dict(self.env)
        for argument, value in zip(function.args.args, args, strict=True):
            env[argument.arg] = value
        result = self._block(function.body, env)
        if result is _NO_RETURN:
            raise ForgeRejected(f"function {name} did not return a value")
        return result

    def _block(self, statements: list[ast.stmt], env: dict[str, object]) -> object:
        for statement in statements:
            self._tick()
            if isinstance(statement, ast.Assign):
                if len(statement.targets) != 1 or not isinstance(statement.targets[0], ast.Name):
                    raise ForgeRejected("unsupported assignment in function")
                env[statement.targets[0].id] = self._eval(statement.value, env)
            elif isinstance(statement, ast.Return):
                if statement.value is None:
                    return None
                return self._eval(statement.value, env)
            elif isinstance(statement, ast.If):
                body = (
                    statement.body
                    if self._truthy(self._eval(statement.test, env))
                    else statement.orelse
                )
                result = self._block(body, env)
                if result is not _NO_RETURN:
                    return result
            elif isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant):
                continue
            else:
                raise ForgeRejected(
                    f"unsupported statement in self-test evaluator: {type(statement).__name__}"
                )
        return _NO_RETURN

    def _truthy(self, value: object) -> bool:
        if not isinstance(value, bool | int | str | dict):
            raise ForgeRejected("unsupported condition value")
        return bool(value)

    def _eval(self, node: ast.expr, env: dict[str, object]) -> object:
        self._tick()
        if isinstance(node, ast.Constant):
            if not isinstance(node.value, int | str | bool | None):
                raise ForgeRejected("unsupported constant in strategy code")
            return node.value
        if isinstance(node, ast.Name):
            if node.id not in env:
                raise ForgeRejected(f"name is not defined: {node.id}")
            return env[node.id]
        if isinstance(node, ast.Dict):
            result: dict[object, object] = {}
            for key_node, value_node in zip(node.keys, node.values, strict=True):
                if key_node is None:
                    raise ForgeRejected("dict unpacking is not supported")
                key = self._eval(key_node, env)
                if not isinstance(key, str):
                    raise ForgeRejected("only string dict keys are supported")
                result[key] = self._eval(value_node, env)
            return result
        if isinstance(node, ast.Subscript):
            container = self._eval(node.value, env)
            key = self._eval(node.slice, env)
            if isinstance(container, dict) and isinstance(key, str) and key in container:
                return container[key]
            if (
                isinstance(container, str | tuple)
                and isinstance(key, int)
                and not isinstance(key, bool)
            ):
                try:
                    return container[key]
                except IndexError as exc:
                    raise ForgeRejected("index out of range") from exc
            raise ForgeRejected("unsupported subscript access")
        if isinstance(node, ast.BinOp):
            left = self._eval(node.left, env)
            right = self._eval(node.right, env)
            if not isinstance(left, int) or not isinstance(right, int):
                raise ForgeRejected("arithmetic requires integers")
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            raise ForgeRejected("arithmetic operator is not supported")
        if isinstance(node, ast.UnaryOp):
            operand = self._eval(node.operand, env)
            if isinstance(node.op, ast.USub) and isinstance(operand, int):
                return -operand
            if isinstance(node.op, ast.UAdd) and isinstance(operand, int):
                return operand
            if isinstance(node.op, ast.Not):
                return not self._truthy(operand)
            raise ForgeRejected("unary operator is not supported")
        if isinstance(node, ast.BoolOp):
            if isinstance(node.op, ast.And):
                result: object = True
                for item in node.values:
                    result = self._eval(item, env)
                    if not self._truthy(result):
                        return result
                return result
            result = False
            for item in node.values:
                result = self._eval(item, env)
                if self._truthy(result):
                    return result
            return result
        if isinstance(node, ast.Compare):
            left = self._eval(node.left, env)
            for operator, comparator in zip(node.ops, node.comparators, strict=True):
                right = self._eval(comparator, env)
                if not self._compare(operator, left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in _SAFE_CALLS:
                raise ForgeRejected("only whitelisted pure builtins may be called")
            if node.keywords:
                raise ForgeRejected("keyword arguments are not supported")
            arguments = [self._eval(argument, env) for argument in node.args]
            try:
                if node.func.id == "int":
                    return int(arguments[0])
                if node.func.id == "abs":
                    return abs(arguments[0])
                if node.func.id == "len":
                    return len(arguments[0])
                if node.func.id == "min":
                    return min(arguments)
                return max(arguments)
            except (TypeError, ValueError, IndexError) as exc:
                raise ForgeRejected(f"safe call failed: {exc}") from exc
        raise ForgeRejected(f"unsupported expression: {type(node).__name__}")

    def _compare(self, operator: ast.cmpop, left: object, right: object) -> bool:
        if isinstance(operator, ast.Eq):
            return left == right
        if isinstance(operator, ast.NotEq):
            return left != right
        if not isinstance(left, int | str) or not isinstance(right, int | str):
            raise ForgeRejected("ordering comparison requires numbers or strings")
        if isinstance(operator, ast.Lt):
            return left < right
        if isinstance(operator, ast.LtE):
            return left <= right
        if isinstance(operator, ast.Gt):
            return left > right
        if isinstance(operator, ast.GtE):
            return left >= right
        raise ForgeRejected("comparison operator is not supported")


def evaluate_strategy_function(code: object, function_name: str, *args: object) -> object:
    """Run one strategy function through the restricted AST interpreter."""
    if not isinstance(code, str):
        raise ForgeRejected("strategy code must be text")
    normalized = code.replace("\r\n", "\n").replace("\r", "\n")
    return _Program(normalized).call(function_name, *args)


def _expected_signal(mode: str, change: int, threshold: int) -> str:
    if mode == "breakout":
        if change >= threshold:
            return "BUY"
        if change <= -threshold:
            return "SELL"
        return "HOLD"
    if change <= -threshold:
        return "BUY"
    if change >= threshold:
        return "SELL"
    return "HOLD"


def _static_test(code: str) -> SelfTestResult:
    try:
        normalized, digest = validate_strategy_code(code)
    except StrategyRegistryRejected as exc:
        return SelfTestResult("static_guard", False, str(exc))
    return SelfTestResult(
        "static_guard",
        True,
        f"规范代码 {len(normalized.encode('utf-8'))} 字节，摘要 {digest[:12]}",
    )


def _parameters_test(code: str, logic: StrategyLogic) -> SelfTestResult:
    expected = logic_parameters(logic)
    try:
        program = _Program(code)
    except ForgeRejected as exc:
        return SelfTestResult("parameters_match", False, str(exc))
    actual = program.env.get("PARAMETERS")
    if actual != expected:
        return SelfTestResult("parameters_match", False, f"PARAMETERS 与设计不一致：{actual!r}")
    return SelfTestResult("parameters_match", True, "PARAMETERS 与设计一致")


def _signal_test(code: str, logic: StrategyLogic) -> SelfTestResult:
    threshold = logic.threshold_ticks
    cases = [
        (threshold, _expected_signal(logic.mode, threshold, threshold)),
        (threshold - 1, _expected_signal(logic.mode, threshold - 1, threshold)),
        (0, "HOLD"),
        (-(threshold - 1), _expected_signal(logic.mode, -(threshold - 1), threshold)),
        (-threshold, _expected_signal(logic.mode, -threshold, threshold)),
    ]
    try:
        for change, expected in cases:
            context = {"reference_ticks": 1000, "close_ticks": 1000 + change}
            if logic.reference_field == "prior_open_ticks":
                context = {
                    "reference_ticks": 1001,
                    "prior_open_ticks": 1000,
                    "close_ticks": 1000 + change,
                }
            actual = evaluate_strategy_function(code, "generate_signal", context)
            if actual != expected:
                return SelfTestResult(
                    "signal_vectors",
                    False,
                    f"change={change} 期望 {expected} 实际 {actual}",
                )
    except ForgeRejected as exc:
        return SelfTestResult("signal_vectors", False, str(exc))
    return SelfTestResult("signal_vectors", True, f"{len(cases)} 组信号用例通过")


def _position_test(code: str) -> SelfTestResult:
    cases = [
        (("BUY", {"units": 0}), "OPEN_LONG"),
        (("BUY", {"units": 100}), "HOLD"),
        (("SELL", {"units": 100}), "CLOSE_LONG"),
        (("SELL", {"units": 0}), "HOLD"),
        (("HOLD", {"units": 0}), "HOLD"),
    ]
    try:
        for (signal, state), expected in cases:
            actual = evaluate_strategy_function(code, "manage_position", signal, state)
            if actual != expected:
                return SelfTestResult(
                    "position_vectors",
                    False,
                    f"signal={signal} units={state['units']} 期望 {expected} 实际 {actual}",
                )
    except ForgeRejected as exc:
        return SelfTestResult("position_vectors", False, str(exc))
    return SelfTestResult("position_vectors", True, f"{len(cases)} 组持仓用例通过")


def _risk_test(code: str, logic: StrategyLogic) -> SelfTestResult:
    limit = logic.max_drawdown_pct
    cases = [(limit, True), (limit + 1, False), (0, True)]
    try:
        for drawdown, expected in cases:
            actual = evaluate_strategy_function(code, "check_risk", {"drawdown_pct": drawdown})
            if actual is not expected:
                return SelfTestResult(
                    "risk_vectors",
                    False,
                    f"drawdown={drawdown} 期望 {expected} 实际 {actual!r}",
                )
    except ForgeRejected as exc:
        return SelfTestResult("risk_vectors", False, str(exc))
    return SelfTestResult("risk_vectors", True, f"{len(cases)} 组风控用例通过")


def run_strategy_self_tests(code: str, logic: StrategyLogic) -> tuple[SelfTestResult, ...]:
    """Run static guard, parameter, signal, position and risk checks on generated code."""
    if not isinstance(code, str):
        raise ForgeRejected("strategy code must be text")
    return (
        _static_test(code),
        _parameters_test(code, logic),
        _signal_test(code, logic),
        _position_test(code),
        _risk_test(code, logic),
    )


def repair_strategy_code(code: object, logic: StrategyLogic) -> tuple[str, tuple[str, ...]]:
    """Apply only mechanical repairs: line endings, trailing newline, PARAMETERS rewrite."""
    if not isinstance(code, str):
        raise ForgeRejected("strategy code must be text")
    normalized = code.replace("\r\n", "\n").replace("\r", "\n")
    notes: list[str] = []
    if normalized != code:
        notes.append("已规范化换行为 LF")
    if normalized and not normalized.endswith("\n"):
        normalized += "\n"
        notes.append("已补末尾换行")
    try:
        tree = ast.parse(normalized)
    except SyntaxError:
        return normalized, tuple(notes)
    expected = logic_parameters(logic)
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == "PARAMETERS"
        ):
            try:
                current = ast.literal_eval(node.value)
            except (ValueError, SyntaxError):
                current = None
            if current != expected:
                lines = normalized.splitlines()
                start = node.lineno - 1
                end = node.end_lineno if node.end_lineno is not None else node.lineno
                lines[start:end] = [f"PARAMETERS = {json.dumps(expected, ensure_ascii=False)}"]
                normalized = "\n".join(lines) + "\n"
                notes.append("已用规范参数重写 PARAMETERS")
            return normalized, tuple(notes)
    return normalized, tuple(notes)


def forge_strategy(
    *,
    mode: str = "breakout",
    threshold_ticks: int = 20,
    fee_per_change: int = 5,
    initial_cash: int = 100_000,
    max_drawdown_pct: int = 20,
    candidate_code: str | None = None,
    reference_field: str = "reference_ticks",
) -> ForgedStrategy:
    """Design -> generate/candidate -> self-test -> at most one mechanical repair."""
    logic = design_strategy_logic(
        mode=mode,
        threshold_ticks=threshold_ticks,
        fee_per_change=fee_per_change,
        initial_cash=initial_cash,
        max_drawdown_pct=max_drawdown_pct,
        reference_field=reference_field,
    )
    code = generate_strategy_code(logic) if candidate_code is None else candidate_code
    if not isinstance(code, str):
        raise ForgeRejected("candidate code must be text")
    tests = run_strategy_self_tests(code, logic)
    repairs: tuple[str, ...] = ()
    if not all(test.passed for test in tests):
        repaired, notes = repair_strategy_code(code, logic)
        if notes and repaired != code:
            code = repaired
            repairs = notes
            tests = run_strategy_self_tests(code, logic)
    normalized = code.replace("\r\n", "\n").replace("\r", "\n")
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    return ForgedStrategy(
        logic=logic,
        code=normalized,
        code_digest=digest,
        tests=tests,
        repairs=repairs,
    )


def render_forge_markdown(forged: ForgedStrategy) -> str:
    logic = forged.logic
    passed = sum(1 for test in forged.tests if test.passed)
    lines = [
        "# 本地策略逻辑设计与代码生成自检",
        "",
        (
            "本结果由确定性模板与受限 AST 解释器自检产生，不调用 AI 或模型，"
            "不代表正式策略设计、代码生成或 RES-005/RES-006/RES-007 正式验收。"
        ),
        "",
        f"- 模式：{logic.mode}",
        (
            f"- 参数：initial_cash={logic.initial_cash}, threshold_ticks={logic.threshold_ticks}, "
            f"fee_per_change={logic.fee_per_change}, max_drawdown_pct={logic.max_drawdown_pct}"
        ),
        f"- 入场逻辑：{logic.entry_rule}",
        f"- 出场逻辑：{logic.exit_rule}",
        f"- 风控逻辑：{logic.risk_rule}",
        f"- 自检：{passed}/{len(forged.tests)} 通过（{'通过' if forged.passed else '未通过'}）",
        f"- 修复记录：{'；'.join(forged.repairs) if forged.repairs else '无'}",
        f"- 代码摘要：{forged.code_digest}",
        "",
        "| 自检项 | 结果 | 说明 |",
        "|---|---|---|",
    ]
    for test in forged.tests:
        lines.append(
            f"| {test.name} | {'通过' if test.passed else '未通过'} | "
            f"{test.detail.replace('|', '/')} |"
        )
    lines.append("")
    return "\n".join(lines)


def register_forged_strategy(
    database_path: Path,
    strategy_id: str,
    forged: ForgedStrategy,
    *,
    message: str = "",
) -> tuple[StrategyVersion, bool]:
    """Register a passing forged strategy version through the local strategy registry."""
    if not forged.passed:
        raise ForgeRejected("cannot register a strategy that failed self-tests")
    if not isinstance(database_path, Path):
        raise ForgeRejected("database path must be a pathlib.Path")
    registry = LocalStrategyRegistry(database_path)
    return register_strategy_version(registry, strategy_id, forged.code, message=message)
