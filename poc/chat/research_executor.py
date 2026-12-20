"""Execute typed chat-created research requests as real local research runs.

The executor re-resolves the instrument inside the configured read-only data
directories, runs the existing local registration/experiment ledger, writes a
Markdown report and returns a digest-bound summary. It never calls a model,
places orders, or invents missing market data.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from poc.backtest.synthetic_close_accounting import FixedThreshold
from poc.chat.instrument_resolver import InstrumentResolver, ResolvedInstrument
from poc.data.local_daily import SHANGHAI, LocalDailyRejected, read_daily_csv
from poc.data.tdx_futures_daily import (
    TdxFuturesRejected,
    TdxFuturesSeries,
    parse_tdx_futures_day,
)
from poc.research.local_daily_experiment import (
    RESULT_FORMAT as STOCK_EXPERIMENT_FORMAT,
)
from poc.research.local_daily_experiment import run_registered_local_experiment
from poc.research.local_futures_research import (
    LocalFuturesResearchRejected,
    run_registered_futures_experiment,
)
from poc.research.synthetic_experiment_register import (
    OutcomeKind,
    SyntheticExperimentRegister,
)
from poc.scheduler.task_requests import (
    TaskExecutionResult,
    TaskRequest,
    failure_result,
)

DEFAULT_INITIAL_CASH = 1_000_000
DEFAULT_FEE_PER_CHANGE = 0
DEFAULT_WINDOW_BARS = 250
_TASK_ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
_CLEAN_ID = re.compile(r"[^A-Z0-9]+")


class ResearchExecutionRejected(ValueError):
    """The stored research task cannot be executed without guessing."""


@dataclass(frozen=True, slots=True)
class _StockMetrics:
    total_return: Fraction
    max_drawdown: Fraction
    total_fees: int


def _pct(value: Fraction) -> str:
    try:
        amount = Decimal(value.numerator) / Decimal(value.denominator) * 100
    except (InvalidOperation, ZeroDivisionError) as exc:
        raise ResearchExecutionRejected("invalid return fraction") from exc
    return f"{amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}%"


def _price_ticks(price: Decimal, *, label: str) -> int:
    scaled = price * 100
    if scaled != scaled.to_integral_value() or scaled <= 0:
        raise ResearchExecutionRejected(f"{label} is not a positive one-cent price")
    return int(scaled)


def _protocol_ids(task_id: str) -> tuple[str, str]:
    if not isinstance(task_id, str) or _TASK_ID.fullmatch(task_id) is None:
        raise ResearchExecutionRejected("invalid task id")
    clean = _CLEAN_ID.sub("-", task_id.upper()).strip("-")
    if not clean or len(clean) > 34:
        clean = sha256(task_id.encode("utf-8")).hexdigest()[:16].upper()
    protocol_id = f"SYNTH-CHAT-{clean}"
    return protocol_id, f"{protocol_id}-A1"


def _parse_stock_metrics(payload: bytes) -> _StockMetrics:
    try:
        data = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ResearchExecutionRejected("股票实验证据不是合法 JSON") from exc
    if not isinstance(data, list) or len(data) < 7 or data[0] != STOCK_EXPERIMENT_FORMAT:
        raise ResearchExecutionRejected("股票实验证据格式不受支持")
    try:
        total_fees = data[4]
        numerator, denominator = data[5]
        dd_numerator, dd_denominator = data[6]
        if type(total_fees) is not int or total_fees < 0:
            raise ValueError("invalid fees")
        metrics = _StockMetrics(
            Fraction(int(numerator), int(denominator)),
            Fraction(int(dd_numerator), int(dd_denominator)),
            total_fees,
        )
    except (TypeError, ValueError, ZeroDivisionError) as exc:
        raise ResearchExecutionRejected("股票实验证据指标字段不合法") from exc
    return metrics


def _futures_report(
    *,
    task_id: str,
    protocol_id: str,
    attempt_id: str,
    resolved: ResolvedInstrument,
    series: TdxFuturesSeries,
    config: FixedThreshold,
    bar_count: int,
    first_day: date,
    last_day: date,
    total_return: Fraction,
    max_drawdown: Fraction,
    total_fees: int,
    digest: str,
) -> str:
    boundary = (
        "主连合约按通达信 L9 序列直接拼接，未做换月复权、换月成本或跳空处理；"
        "未建模合约乘数、最小变动价位、保证金与夜盘归属。"
        "EXPLORATORY / NOT_EVALUATED：本报告仅为主连价格特征的本地固定阈值夹具运行记录，"
        "不是可执行的期货资金曲线，不构成投资建议或正式策略验证。"
    )
    return "\n".join(
        [
            f"# 本地期货日线研究：{resolved.display_name}",
            "",
            f"> 边界：{boundary}",
            "",
            "## 数据与配置",
            "",
            f"- 合约：`{resolved.contract}`（{series.exchange}，主力连续 `{series.symbol}`）",
            f"- 来源文件：`{resolved.source_name}`；SHA-256：`{series.sha256}`",
            (
                f"- 样本：{bar_count} 根日线，{first_day.isoformat()} 至 {last_day.isoformat()}"
                f"（单次群聊研究默认最近 {DEFAULT_WINDOW_BARS} 个交易日）"
            ),
            (
                f"- 夹具配置：初始资金 {config.initial_cash} 元；阈值 {config.threshold_ticks} 分"
                f"（首个交易日收盘价，收盘不低于该价时目标持仓 1 单位，否则空仓）；"
                f"每单位变动费用 {config.fee_per_change}"
            ),
            f"- 任务：`{task_id}`；协议：`{protocol_id}`；尝试：`{attempt_id}`",
            "",
            "## 结果",
            "",
            "- 状态：`COMPLETED`",
            f"- 总收益：{_pct(total_return)}",
            f"- 最大回撤：{_pct(max_drawdown)}",
            f"- 累计费用：{total_fees}",
            f"- 证据摘要：`{digest}`",
            "",
            "## 使用边界",
            "",
            "- 证据已写入本地实验登记库，可被本地只读控制台与研究资产查询读取。",
            (
                "- 结果只证明本地研究链在该数据与参数下完成了一次可复现运行；"
                "不代表假设被验证、策略可实盘或可产生收益。"
            ),
            "",
        ]
    )


def _stock_report(
    *,
    task_id: str,
    protocol_id: str,
    attempt_id: str,
    resolved: ResolvedInstrument,
    csv_path: Path,
    config: FixedThreshold,
    bar_count: int,
    first_day: date,
    last_day: date,
    total_return: Fraction,
    max_drawdown: Fraction,
    total_fees: int,
    digest: str,
) -> str:
    boundary = (
        "本报告使用本地 A 股日线 CSV 驱动固定阈值夹具，未计真实滑点、税费差异、"
        "涨跌停或停牌约束；仅为本地研究链运行记录，不构成投资建议或正式策略验证。"
    )
    return "\n".join(
        [
            f"# 本地股票日线研究：{resolved.display_name}",
            "",
            f"> 边界：{boundary}",
            "",
            "## 数据与配置",
            "",
            f"- 标的：`{resolved.code}`；来源文件：`{csv_path.name}`",
            (
                f"- 样本：{bar_count} 根日线，{first_day.isoformat()} 至 {last_day.isoformat()}"
                f"（单次群聊研究默认最近 {DEFAULT_WINDOW_BARS} 个交易日）"
            ),
            (
                f"- 夹具配置：初始资金 {config.initial_cash} 元；阈值 {config.threshold_ticks} 分"
                f"（首个交易日收盘价，收盘不低于该价时目标持仓 1 单位，否则空仓）；"
                f"每单位变动费用 {config.fee_per_change}"
            ),
            f"- 任务：`{task_id}`；协议：`{protocol_id}`；尝试：`{attempt_id}`",
            "",
            "## 结果",
            "",
            "- 状态：`COMPLETED`",
            f"- 总收益：{_pct(total_return)}",
            f"- 最大回撤：{_pct(max_drawdown)}",
            f"- 累计费用：{total_fees}",
            f"- 证据摘要：`{digest}`",
            "",
            "## 使用边界",
            "",
            "- 证据已写入本地实验登记库，可被本地只读控制台与研究资产查询读取。",
            (
                "- 结果只证明本地研究链在该数据与参数下完成了一次可复现运行；"
                "不代表假设被验证、策略可实盘或可产生收益。"
            ),
            "",
        ]
    )


class LocalResearchExecutor:
    """Run typed local research requests against configured read-only data."""

    def __init__(
        self,
        *,
        tdx_futures_dir: Path | str,
        stock_csv_dir: Path | str,
        register_database: Path | str,
        out_dir: Path | str,
    ) -> None:
        self._resolver = InstrumentResolver(
            tdx_futures_dir=tdx_futures_dir,
            stock_csv_dir=stock_csv_dir,
        )
        self._register_database = Path(register_database)
        self._out_dir = Path(out_dir)

    @property
    def resolver(self) -> InstrumentResolver:
        return self._resolver

    def _write_report(self, task_id: str, content: str) -> Path:
        self._out_dir.mkdir(parents=True, exist_ok=True)
        path = self._out_dir / f"{task_id}.md"
        path.write_text(content, encoding="utf-8")
        return path

    def _execute_research(self, task_id: str, request: TaskRequest) -> TaskExecutionResult:
        payload = request.payload
        if not isinstance(payload, dict) or set(payload) != {"market", "instrument", "contract"}:
            return failure_result("研究请求字段不完整或包含未知字段")
        market, instrument, planned_contract = (
            payload["market"],
            payload["instrument"],
            payload["contract"],
        )
        if not all(
            isinstance(value, str) and value.strip()
            for value in (market, instrument, planned_contract)
        ):
            return failure_result("研究请求字段必须是非空字符串")
        resolution = self._resolver.resolve(market, instrument)
        if resolution.resolved is None:
            detail = resolution.issue or "无法解析品种"
            if resolution.candidates:
                detail += f"；候选：{'、'.join(resolution.candidates[:12])}"
            return failure_result(f"本地研究失败：{detail}")
        resolved = resolution.resolved
        if resolved.contract != planned_contract:
            return failure_result("本地研究失败：品种解析结果与任务创建时不一致")
        try:
            protocol_id, attempt_id = _protocol_ids(task_id)
        except ResearchExecutionRejected as exc:
            return failure_result(f"本地研究失败：{exc}")
        self._register_database.parent.mkdir(parents=True, exist_ok=True)
        if resolved.market == "futures":
            return self._run_futures(task_id, resolved, protocol_id, attempt_id)
        return self._run_stock(task_id, resolved, protocol_id, attempt_id)

    def _run_futures(
        self,
        task_id: str,
        resolved: ResolvedInstrument,
        protocol_id: str,
        attempt_id: str,
    ) -> TaskExecutionResult:
        source_path = self._resolver.tdx_futures_dir / resolved.source_name
        try:
            series = parse_tdx_futures_day(source_path)
        except (TdxFuturesRejected, OSError) as exc:
            return failure_result(f"本地研究失败：期货日线解析失败：{exc}")
        selected = series.bars[-DEFAULT_WINDOW_BARS:]
        if len(selected) < 2:
            return failure_result("本地研究失败：期货日线不足两个交易日，无法运行夹具")
        window_start = datetime(
            selected[0].trading_day.year,
            selected[0].trading_day.month,
            selected[0].trading_day.day,
            15,
            0,
            tzinfo=SHANGHAI,
        )
        try:
            config = FixedThreshold(
                DEFAULT_INITIAL_CASH,
                _price_ticks(selected[0].close, label="首个交易日收盘价"),
                DEFAULT_FEE_PER_CHANGE,
            )
            result = run_registered_futures_experiment(
                series,
                register_path=self._register_database,
                protocol_id=protocol_id,
                attempt_id=attempt_id,
                config=config,
                start=window_start,
            )
        except (LocalFuturesResearchRejected, OSError, ValueError) as exc:
            return failure_result(f"本地研究失败：{exc}")
        if result.outcome.kind is not OutcomeKind.COMPLETED or result.evidence_digest is None:
            return failure_result(
                f"本地研究失败：期货夹具未完成（状态 {result.outcome.kind.value}）"
            )
        assert result.total_return is not None
        assert result.max_drawdown is not None
        assert result.total_fees is not None
        report = _futures_report(
            task_id=task_id,
            protocol_id=protocol_id,
            attempt_id=attempt_id,
            resolved=resolved,
            series=series,
            config=config,
            bar_count=result.bar_count,
            first_day=result.first_day,
            last_day=result.last_day,
            total_return=result.total_return,
            max_drawdown=result.max_drawdown,
            total_fees=result.total_fees,
            digest=result.evidence_digest,
        )
        report_path = self._write_report(task_id, report)
        summary = (
            f"{resolved.display_name} 本地日线研究完成：{result.bar_count} 根"
            f"（{result.first_day.isoformat()} 至 {result.last_day.isoformat()}），"
            f"固定阈值夹具总收益 {_pct(result.total_return)}、"
            f"最大回撤 {_pct(result.max_drawdown)}（主连未复权，仅本地夹具）；"
            f"报告 {report_path}"
        )
        return TaskExecutionResult(
            ok=True,
            digest=result.evidence_digest,
            summary=summary,
            report_path=str(report_path),
            evidence_digest=result.evidence_digest,
        )

    def _run_stock(
        self,
        task_id: str,
        resolved: ResolvedInstrument,
        protocol_id: str,
        attempt_id: str,
    ) -> TaskExecutionResult:
        csv_path = self._resolver.stock_csv_dir / resolved.source_name
        try:
            bars = read_daily_csv(csv_path)
        except (LocalDailyRejected, OSError) as exc:
            return failure_result(f"本地研究失败：股票日线解析失败：{exc}")
        if not bars or any(bar.instrument != f"SYN_{resolved.code}" for bar in bars):
            return failure_result("本地研究失败：股票文件内容与请求代码不一致")
        selected = bars[-DEFAULT_WINDOW_BARS:]
        if len(selected) < 2:
            return failure_result("本地研究失败：股票日线不足两个交易日，无法运行夹具")
        try:
            config = FixedThreshold(
                DEFAULT_INITIAL_CASH,
                _price_ticks(selected[0].close, label="首个交易日收盘价"),
                DEFAULT_FEE_PER_CHANGE,
            )
            outcome, evidence_id = run_registered_local_experiment(
                csv_path,
                register_path=self._register_database,
                protocol_id=protocol_id,
                attempt_id=attempt_id,
                config=config,
                start=selected[0].available_at,
            )
        except (OSError, ValueError) as exc:
            return failure_result(f"本地研究失败：{exc}")
        if outcome.kind is not OutcomeKind.COMPLETED or evidence_id is None:
            return failure_result(f"本地研究失败：股票夹具未完成（状态 {outcome.kind.value}）")
        try:
            metrics = _parse_stock_metrics(
                SyntheticExperimentRegister(self._register_database).evidence(evidence_id)
            )
        except (KeyError, ValueError, ResearchExecutionRejected) as exc:
            return failure_result(f"本地研究失败：无法读取股票实验证据：{exc}")
        first_day = selected[0].available_at.date()
        last_day = selected[-1].available_at.date()
        report = _stock_report(
            task_id=task_id,
            protocol_id=protocol_id,
            attempt_id=attempt_id,
            resolved=resolved,
            csv_path=csv_path,
            config=config,
            bar_count=len(bars),
            first_day=first_day,
            last_day=last_day,
            total_return=metrics.total_return,
            max_drawdown=metrics.max_drawdown,
            total_fees=metrics.total_fees,
            digest=evidence_id,
        )
        report_path = self._write_report(task_id, report)
        summary = (
            f"{resolved.display_name} 本地日线研究完成：{len(selected)} 根"
            f"（{first_day.isoformat()} 至 {last_day.isoformat()}），"
            f"固定阈值夹具总收益 {_pct(metrics.total_return)}、"
            f"最大回撤 {_pct(metrics.max_drawdown)}（仅本地夹具）；"
            f"报告 {report_path}"
        )
        return TaskExecutionResult(
            ok=True,
            digest=evidence_id,
            summary=summary,
            report_path=str(report_path),
            evidence_digest=evidence_id,
        )

    def execute(self, task_id: str, request: TaskRequest) -> TaskExecutionResult:
        """Execute one stored task request; never raises for data/tool failures."""
        if not isinstance(task_id, str) or not isinstance(request, TaskRequest):
            return failure_result("本地研究失败：无效任务请求")
        if request.kind != "research":
            return failure_result(f"本地研究失败：不支持的工具类型 {request.kind}")
        try:
            return self._execute_research(task_id, request)
        except (OSError, ValueError) as exc:
            return failure_result(f"本地研究失败：{type(exc).__name__}: {exc}")
