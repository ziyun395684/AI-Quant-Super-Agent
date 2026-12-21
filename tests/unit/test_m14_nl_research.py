"""Local verification: natural-language chat -> A00 plan -> local research run."""

from __future__ import annotations

import json
import sqlite3
import struct
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from poc.backtest.synthetic_close_accounting import FixedThreshold
from poc.chat.instrument_resolver import InstrumentResolver
from poc.chat.nl_planner import (
    PlanRejected,
    build_planner_messages,
    parse_chat_plan,
    plan_chat_message,
)
from poc.chat.public_chat import PublicChat
from poc.chat.public_chat_service import create_app
from poc.chat.research_executor import LocalResearchExecutor
from poc.chat.task_execution import LocalTaskRunner
from poc.data.tdx_futures_daily import parse_tdx_futures_day
from poc.model_gateway.role_model_config import RoleModelConfigService
from poc.model_gateway.role_router import RoleCallFailed, RoleCallRejected, RoleModelRouter
from poc.research.local_futures_research import (
    LocalFuturesResearchRejected,
    run_registered_futures_experiment,
)
from poc.research.synthetic_experiment_register import (
    OutcomeKind,
    SyntheticExperimentRegister,
)
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.task_requests import (
    TaskExecutionResult,
    TaskRequest,
    TaskRequestRejected,
    failure_result,
    load_task_request,
    load_task_result,
    record_task_result,
    save_task_request,
)
from poc.scheduler.task_state import TaskState
from poc.security.model_secret_store import LocalModelSecretStore

NOW = datetime(2026, 12, 16, 10, 0, tzinfo=UTC)
_FIXTURE_PREFIX = "sk"
SECRET = f"{_FIXTURE_PREFIX}-fixture-nl-plan-0001-zzzz"
HEADER = "日期,股票代码,开盘,收盘,最高,最低,成交量\n"
STOCK_ROWS = (
    "2021-01-04,600000,7.20,7.30,7.30,7.20,1000\n"
    "2021-01-05,600000,7.30,7.40,7.40,7.30,1000\n"
    "2021-01-06,600000,7.40,7.50,7.50,7.40,1000\n"
    "2021-01-07,600000,7.50,7.35,7.50,7.30,1000\n"
    "2021-01-08,600000,7.35,7.45,7.45,7.35,1000\n"
    "2021-01-11,600000,7.45,7.55,7.55,7.45,1000\n"
)
FUTURES_BARS = (
    ("2026-12-01", 3900.0, 3920.0, 3890.0, 3910.0),
    ("2026-12-02", 3910.0, 3930.0, 3905.0, 3920.0),
    ("2026-12-03", 3920.0, 3940.0, 3915.0, 3930.0),
    ("2026-12-04", 3915.0, 3935.0, 3900.0, 3925.0),
    ("2026-12-05", 3925.0, 3950.0, 3920.0, 3940.0),
    ("2026-12-08", 3940.0, 3970.0, 3930.0, 3960.0),
)


def _record(day: str, opened: float, high: float, low: float, closed: float) -> bytes:
    return struct.pack(
        "<I4f2iI",
        int(day.replace("-", "")),
        opened,
        high,
        low,
        closed,
        1000,
        500,
        0,
    )


def _write_futures(directory: Path, name: str = "30#RBL9.day", bars=FUTURES_BARS) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_bytes(b"".join(_record(*row) for row in bars))
    return path


class FakeTransport:
    def __init__(self, replies: list[str] | None = None, *, status: int = 200) -> None:
        self.replies = list(replies or [])
        self.status = status
        self.calls: list[dict] = []

    def __call__(self, url, payload, headers, timeout):
        self.calls.append({"url": url, "payload": payload, "headers": dict(headers)})
        if self.status != 200:
            return self.status, b'{"error":{"message":"upstream unavailable"}}'
        content = self.replies.pop(0) if self.replies else '{"action":"none"}'
        body = {
            "choices": [{"message": {"role": "assistant", "content": content}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 8},
        }
        return 200, json.dumps(body).encode("utf-8")


def _service(tmp_path: Path, *, configure: bool = True) -> RoleModelConfigService:
    tmp_path.mkdir(parents=True, exist_ok=True)
    service = RoleModelConfigService(
        tmp_path / "config.sqlite3", LocalModelSecretStore(tmp_path / "secrets")
    )
    if configure:
        service.update_role(
            "A00",
            provider="deepseek",
            base_url="https://api.deepseek.com/v1",
            model="deepseek-flash",
            enabled=True,
            api_key=SECRET,
            actor="HUMAN-LOCAL",
        )
    return service


def _router(
    tmp_path: Path, replies: list[str] | None = None, *, configure: bool = True, status: int = 200
):
    service = _service(tmp_path, configure=configure)
    transport = FakeTransport(replies, status=status)
    return RoleModelRouter(service, transport=transport), transport, service


def _build_app(
    tmp_path: Path,
    *,
    replies: list[str] | None = None,
    configure_model: bool = True,
    status: int = 200,
    bars: int = len(FUTURES_BARS),
    include_if: bool = False,
    include_tdx: bool = True,
    default_router: bool = False,
):
    tmp_path.mkdir(parents=True, exist_ok=True)
    tdx = tmp_path / "tdx"
    stocks = tmp_path / "stocks"
    if include_tdx:
        if bars:
            _write_futures(tdx, bars=FUTURES_BARS[:bars])
        else:
            tdx.mkdir(parents=True, exist_ok=True)
    if include_if:
        _write_futures(tdx, "47#IFL9.day", bars=FUTURES_BARS[:2])
        _write_futures(tdx, "47#IHL9.day", bars=FUTURES_BARS[:2])
    stocks.mkdir(parents=True, exist_ok=True)
    (stocks / "600000.csv").write_text(HEADER + STOCK_ROWS, encoding="utf-8")
    router, transport, service = _router(
        tmp_path, replies, configure=configure_model, status=status
    )
    if default_router:
        router = RoleModelRouter(service)
    tasks = tmp_path / "tasks.sqlite3"
    research = tmp_path / "research.sqlite3"
    out = tmp_path / "out"
    app = create_app(
        tmp_path / "chat.sqlite3",
        poll_seconds=0.02,
        tasks_database=tasks,
        research_database=research,
        model_router=router,
        tdx_futures_dir=tdx,
        stock_csv_dir=stocks,
        research_out_dir=out,
    )
    return SimpleNamespace(
        app=app,
        client=TestClient(app),
        transport=transport,
        service=service,
        tdx=tdx,
        stocks=stocks,
        out=out,
        tasks=tasks,
        research=research,
    )


def _journal(path: Path) -> SyntheticTaskJournal:
    return SyntheticTaskJournal(create_engine(f"sqlite+pysqlite:///{path}"))


def _messages(client: TestClient) -> list[dict]:
    return client.get("/api/chat/messages").json()["messages"]


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (
            '{"action":"research","market":"futures","instrument":"螺纹钢"}',
            ("research", "futures", "螺纹钢"),
        ),
        (
            '```json\n{"action":"research","market":"stock","instrument":"600000"}\n```',
            ("research", "stock", "600000"),
        ),
        ('```\n{"action":"none"}\n```', ("none", None, None)),
        ('{"action":"none"}', ("none", None, None)),
    ],
)
def test_parse_chat_plan_accepts_only_typed_plans(content, expected):
    plan = parse_chat_plan(content)
    assert (plan.action, plan.market, plan.instrument) == expected


@pytest.mark.parametrize(
    ("content", "match"),
    [
        ("not json", "不是合法 JSON"),
        ("[]", "必须是 JSON 对象"),
        ('{"action":"none","market":"futures"}', "只能包含"),
        ('{"action":"trade"}', "只能是"),
        ('{"action":"research","market":"futures"}', "必须且只能包含"),
        ('{"action":"research","market":"crypto","instrument":"RB"}', "market"),
        ('{"action":"research","market":"futures","instrument":""}', "长度"),
        ('{"action":"research","market":"futures","instrument":"' + "x" * 33 + '"}', "长度"),
        ('{"action":"research","market":"futures","instrument":"RB\\nX"}', "control|换行"),
        ('{"action":"research","market":"futures","instrument":"RB","extra":1}', "必须且只能包含"),
    ],
)
def test_parse_chat_plan_rejects_malformed_output(content, match):
    with pytest.raises(PlanRejected, match=match):
        parse_chat_plan(content)


def test_parse_chat_plan_rejects_non_string_and_empty_messages():
    with pytest.raises(PlanRejected, match="字符串"):
        parse_chat_plan({"action": "none"})
    with pytest.raises(PlanRejected, match="为空"):
        parse_chat_plan("   ")
    with pytest.raises(PlanRejected, match="聊天文本"):
        build_planner_messages("   ")
    with pytest.raises(PlanRejected, match="控制字符"):
        build_planner_messages("hello\x01")


def test_plan_chat_message_invokes_a00_and_records_audit(tmp_path: Path):
    router, transport, service = _router(
        tmp_path, ['{"action":"research","market":"futures","instrument":"螺纹钢"}']
    )
    plan = plan_chat_message("帮我研究一下螺纹钢主力", router, actor="HUMAN-LOCAL")

    assert (plan.action, plan.market, plan.instrument) == ("research", "futures", "螺纹钢")
    assert len(transport.calls) == 1
    call = transport.calls[0]
    assert call["url"] == "https://api.deepseek.com/v1/chat/completions"
    assert call["payload"]["model"] == "deepseek-flash"
    assert call["headers"]["Authorization"] == f"Bearer {SECRET}"
    messages = call["payload"]["messages"]
    assert messages[0]["role"] == "system"
    assert "严格 JSON" in messages[0]["content"]
    assert "帮我研究一下螺纹钢主力" in messages[1]["content"]
    audits = service.list_audits(agent_id="A00")
    invoked = [row for row in audits if row["action"] == "invoked"]
    assert len(invoked) == 1
    assert invoked[0]["actor"] == "HUMAN-LOCAL"
    assert invoked[0]["detail"]["ok"] is True
    assert invoked[0]["detail"]["model"] == "deepseek-flash"
    assert SECRET not in json.dumps(invoked, ensure_ascii=False)


def test_plan_chat_message_surfaces_configuration_and_transport_failures(tmp_path: Path):
    router, _transport, _service = _router(tmp_path / "unconfigured", [], configure=False)
    with pytest.raises(RoleCallRejected, match="A00 的模型尚未配置"):
        plan_chat_message("研究螺纹钢", router)

    failing, _transport, _service = _router(tmp_path / "failing", [], status=500)
    with pytest.raises(RoleCallFailed, match="HTTP 500"):
        plan_chat_message("研究螺纹钢", failing)

    invalid, _transport, _service = _router(tmp_path / "invalid", ["oops"])
    with pytest.raises(PlanRejected, match="不是合法 JSON"):
        plan_chat_message("研究螺纹钢", invalid)


def test_resolver_maps_futures_aliases_codes_and_ambiguity(tmp_path: Path):
    tdx = tmp_path / "tdx"
    _write_futures(tdx, "30#RBL9.day", bars=FUTURES_BARS[:2])
    _write_futures(tdx, "47#IFL9.day", bars=FUTURES_BARS[:2])
    _write_futures(tdx, "47#IHL9.day", bars=FUTURES_BARS[:2])
    resolver = InstrumentResolver(tdx_futures_dir=tdx, stock_csv_dir=tmp_path / "stocks")

    for text in (
        "螺纹钢",
        "螺纹钢主力",
        "螺纹钢主力连续",
        "rb",
        "RB",
        "RBL9",
        "30#RBL9",
        "30#RBL9.day",
    ):
        resolution = resolver.resolve("futures", text)
        assert resolution.ok, (text, resolution.issue)
        assert resolution.resolved is not None
        assert resolution.resolved.contract == "30#RBL9"
        assert resolution.resolved.code == "RB"
        assert resolution.resolved.display_name == "螺纹钢主力连续（30#RBL9）"
        assert resolution.resolved.source_name == "30#RBL9.day"

    single = resolver.resolve("futures", "沪深300")
    assert single.resolved is not None and single.resolved.code == "IF"

    ambiguous = resolver.resolve("futures", "股指")
    assert ambiguous.resolved is None
    assert "多个期货品种" in (ambiguous.issue or "")
    assert ambiguous.candidates == ("IF（沪深300）", "IH（上证50）")

    unknown = resolver.resolve("futures", "不存在的品种")
    assert unknown.resolved is None
    assert "未在本地期货主力连续数据中找到" in (unknown.issue or "")

    missing = InstrumentResolver(
        tdx_futures_dir=tmp_path / "missing", stock_csv_dir=tmp_path / "stocks"
    ).resolve("futures", "螺纹钢")
    assert missing.resolved is None
    assert "目录不存在或未挂载" in (missing.issue or "")


def test_resolver_maps_stock_codes_and_rejects_bad_inputs(tmp_path: Path):
    stocks = tmp_path / "stocks"
    stocks.mkdir()
    (stocks / "600000.csv").write_text(HEADER + STOCK_ROWS, encoding="utf-8")
    resolver = InstrumentResolver(tdx_futures_dir=tmp_path / "tdx", stock_csv_dir=stocks)

    for text in ("600000", "sh600000", "SH600000"):
        resolution = resolver.resolve("stock", text)
        assert resolution.ok, resolution.issue
        assert resolution.resolved is not None
        assert resolution.resolved.contract == "600000"
        assert resolution.resolved.display_name == "股票 600000"
        assert resolution.resolved.source_name == "600000.csv"

    name_only = resolver.resolve("stock", "贵州茅台")
    assert name_only.resolved is None
    assert "需要 6 位股票代码" in (name_only.issue or "")

    missing_code = resolver.resolve("stock", "600519")
    assert missing_code.resolved is None
    assert "未找到本地股票日线文件" in (missing_code.issue or "")

    traversal = resolver.resolve("stock", "../600000")
    assert traversal.resolved is None

    missing_dir = InstrumentResolver(
        tdx_futures_dir=tmp_path / "tdx", stock_csv_dir=tmp_path / "missing"
    ).resolve("stock", "600000")
    assert missing_dir.resolved is None
    assert "目录不存在或未挂载" in (missing_dir.issue or "")


def test_futures_experiment_registers_evidence_and_is_repeatable(tmp_path: Path):
    series = parse_tdx_futures_day(_write_futures(tmp_path / "tdx"))
    cfg = FixedThreshold(1_000_000, 391_000, 0)
    database = tmp_path / "research.sqlite3"
    first = run_registered_futures_experiment(
        series,
        register_path=database,
        protocol_id="SYNTH-NL-FUT-1",
        attempt_id="SYNTH-NL-FUT-1-A1",
        config=cfg,
    )
    assert first.outcome.kind is OutcomeKind.COMPLETED
    assert first.evidence_digest is not None and len(first.evidence_digest) == 64
    assert first.contract == "30#RBL9"
    assert first.exchange == "上期所"
    assert first.bar_count == len(FUTURES_BARS)
    assert (first.first_day.isoformat(), first.last_day.isoformat()) == (
        "2026-12-01",
        "2026-12-08",
    )
    assert first.total_return is not None and first.total_return > 0
    assert first.max_drawdown is not None and first.max_drawdown >= 0
    register = SyntheticExperimentRegister(database)
    protocol = register.protocol("SYNTH-NL-FUT-1")
    assert protocol.hypothesis_ref
    assert len(protocol.snapshot_ids) == len(FUTURES_BARS)
    attempts = register.attempts("SYNTH-NL-FUT-1")
    assert len(attempts) == 1 and attempts[0].outcome is not None
    assert attempts[0].outcome.kind is OutcomeKind.COMPLETED
    assert attempts[0].outcome.detail == first.evidence_digest
    evidence = register.evidence(first.evidence_digest)
    assert json.loads(evidence)[0] == "aqs-local-futures-close-experiment-v1"
    assert SECRET not in evidence.decode("ascii")

    second = run_registered_futures_experiment(
        series,
        register_path=database,
        protocol_id="SYNTH-NL-FUT-1",
        attempt_id="SYNTH-NL-FUT-1-A1",
        config=cfg,
    )
    assert second.evidence_digest == first.evidence_digest


def test_futures_experiment_validates_inputs_and_window(tmp_path: Path):
    two = parse_tdx_futures_day(_write_futures(tmp_path / "two", bars=FUTURES_BARS[:2]))
    cfg = FixedThreshold(1_000_000, 391_000, 0)
    with pytest.raises(LocalFuturesResearchRejected, match="at least two trading days"):
        run_registered_futures_experiment(
            two,
            register_path=tmp_path / "r.sqlite3",
            protocol_id="SYNTH-NL-FUT-2",
            attempt_id="SYNTH-NL-FUT-2-A1",
            config=cfg,
            start=datetime(2026, 12, 8, 0, 0, tzinfo=UTC),
        )
    with pytest.raises(LocalFuturesResearchRejected, match="timezone-aware"):
        run_registered_futures_experiment(
            two,
            register_path=tmp_path / "r.sqlite3",
            protocol_id="SYNTH-NL-FUT-2",
            attempt_id="SYNTH-NL-FUT-2-A1",
            config=cfg,
            start=datetime(2026, 12, 1, 0, 0),
        )
    with pytest.raises(LocalFuturesResearchRejected, match="typed TDX"):
        run_registered_futures_experiment(
            object(),  # type: ignore[arg-type]
            register_path=tmp_path / "r.sqlite3",
            protocol_id="SYNTH-NL-FUT-2",
            attempt_id="SYNTH-NL-FUT-2-A1",
            config=cfg,
        )


def test_research_executor_runs_futures_and_writes_report(tmp_path: Path):
    tdx = tmp_path / "tdx"
    _write_futures(tdx)
    executor = LocalResearchExecutor(
        tdx_futures_dir=tdx,
        stock_csv_dir=tmp_path / "stocks",
        register_database=tmp_path / "research.sqlite3",
        out_dir=tmp_path / "out",
    )
    request = TaskRequest(
        "RESEARCH-AAAABBBB",
        "research",
        {"market": "futures", "instrument": "螺纹钢", "contract": "30#RBL9"},
    )
    result = executor.execute("RESEARCH-AAAABBBB", request)

    assert result.ok is True
    assert result.evidence_digest == result.digest
    assert len(result.digest) == 64
    report = Path(result.report_path or "")
    assert report == tmp_path / "out" / "RESEARCH-AAAABBBB.md"
    text = report.read_text(encoding="utf-8")
    assert "30#RBL9" in text and "螺纹钢主力连续" in text
    assert "未做换月复权" in text and "不构成投资建议" in text
    assert "EXPLORATORY / NOT_EVALUATED" in text and "不是可执行的期货资金曲线" in text
    assert result.digest in text
    assert "总收益" in result.summary and "最大回撤" in result.summary
    assert str(report) in result.summary


def test_research_executor_runs_stock_and_reports_failures(tmp_path: Path):
    tdx = tmp_path / "tdx"
    _write_futures(tdx)
    stocks = tmp_path / "stocks"
    stocks.mkdir()
    (stocks / "600000.csv").write_text(HEADER + STOCK_ROWS, encoding="utf-8")
    executor = LocalResearchExecutor(
        tdx_futures_dir=tdx,
        stock_csv_dir=stocks,
        register_database=tmp_path / "research.sqlite3",
        out_dir=tmp_path / "out",
    )
    stock_request = TaskRequest(
        "RESEARCH-STK00001",
        "research",
        {"market": "stock", "instrument": "600000", "contract": "600000"},
    )
    result = executor.execute("RESEARCH-STK00001", stock_request)
    assert result.ok is True
    assert "股票 600000 本地日线研究完成：6 根" in result.summary
    assert Path(result.report_path or "").exists()
    assert "股票 600000" in Path(result.report_path or "").read_text(encoding="utf-8")

    mismatch = executor.execute(
        "RESEARCH-MM000001",
        TaskRequest(
            "RESEARCH-MM000001",
            "research",
            {"market": "futures", "instrument": "螺纹钢", "contract": "29#AL9"},
        ),
    )
    assert mismatch.ok is False
    assert "与任务创建时不一致" in mismatch.summary

    unsupported = executor.execute(
        "RESEARCH-UU000001",
        TaskRequest("RESEARCH-UU000001", "order", {"side": "buy"}),
    )
    assert unsupported.ok is False
    assert "不支持的工具类型" in unsupported.summary

    missing = executor.execute(
        "RESEARCH-NT000001",
        TaskRequest(
            "RESEARCH-NT000001",
            "research",
            {"market": "futures", "instrument": "不存在", "contract": "30#RBL9"},
        ),
    )
    assert missing.ok is False
    assert "本地研究失败" in missing.summary


def test_task_request_and_result_roundtrip_with_validation(tmp_path: Path):
    journal = _journal(tmp_path / "tasks.sqlite3")
    journal.initialize()
    journal.create("TASK-1", max_attempts=1, lease_duration=60, retry_delay=5, now=100)
    assert load_task_request(journal, "TASK-1") is None
    assert load_task_result(journal, "TASK-1") is None

    request = save_task_request(
        journal,
        "TASK-1",
        kind="research",
        payload={"market": "futures", "instrument": "螺纹钢", "contract": "30#RBL9"},
        source_message_id="MSG-1",
        now=NOW,
    )
    assert load_task_request(journal, "TASK-1") == request
    assert (
        save_task_request(
            journal,
            "TASK-1",
            kind="research",
            payload={"market": "futures", "instrument": "螺纹钢", "contract": "30#RBL9"},
            source_message_id="MSG-1",
            now=NOW,
        )
        == request
    )
    with pytest.raises(TaskRequestRejected, match="different task request"):
        save_task_request(
            journal,
            "TASK-1",
            kind="research",
            payload={"market": "futures", "instrument": "沪铝", "contract": "29#AL9"},
        )
    with pytest.raises(TaskRequestRejected, match="does not exist"):
        save_task_request(journal, "TASK-404", kind="research", payload={"a": 1})
    with pytest.raises(TaskRequestRejected, match="kind"):
        save_task_request(journal, "TASK-1", kind="Bad Kind", payload={"a": 1})
    with pytest.raises(TaskRequestRejected, match="task id"):
        load_task_request(journal, "bad id!")

    result = TaskExecutionResult(
        ok=True,
        digest="a" * 64,
        summary="完成",
        report_path="/data/out/TASK-1.md",
        evidence_digest="b" * 64,
    )
    record_task_result(journal, "TASK-1", result, now=NOW)
    stored = load_task_result(journal, "TASK-1")
    assert stored is not None
    assert stored.ok is True and stored.summary == "完成"
    assert stored.report_path == "/data/out/TASK-1.md"
    assert stored.evidence_digest == "b" * 64

    with pytest.raises(TaskRequestRejected, match="single-line"):
        TaskExecutionResult(ok=True, digest="a" * 64, summary="bad\nline")
    with pytest.raises(TaskRequestRejected, match="digest"):
        TaskExecutionResult(ok=True, digest="short", summary="x")
    failed = failure_result("失败原因")
    assert failed.ok is False and failed.summary == "失败原因"


def test_worker_executes_request_via_executor_and_skips_without_one(tmp_path: Path):
    chat = PublicChat(tmp_path / "chat.sqlite3")
    chat.join_human("HUMAN-LOCAL", "本地用户")
    journal = _journal(tmp_path / "tasks.sqlite3")
    journal.initialize()
    journal.create("TASK-R", max_attempts=1, lease_duration=60, retry_delay=5, now=100)
    save_task_request(
        journal,
        "TASK-R",
        kind="research",
        payload={"market": "futures", "instrument": "螺纹钢", "contract": "30#RBL9"},
        source_message_id="MSG-1",
        now=NOW,
    )

    plain = LocalTaskRunner(journal, chat)
    assert plain.tick(task_now=100, now=NOW).worker.executed == ()
    assert journal.load("TASK-R").state is TaskState.READY

    calls = []

    def executor(task_id: str, request: TaskRequest) -> TaskExecutionResult:
        calls.append((task_id, request))
        return TaskExecutionResult(
            ok=True,
            digest="c" * 64,
            summary="研究完成摘要",
            report_path="/data/chat-research/TASK-R.md",
            evidence_digest="c" * 64,
        )

    runner = LocalTaskRunner(journal, chat, request_executor=executor)
    tick = runner.tick(task_now=101, now=NOW)
    assert tick.worker.succeeded == ("TASK-R",)
    assert len(calls) == 1 and calls[0][0] == "TASK-R"
    assert calls[0][1].kind == "research"
    task = journal.load("TASK-R")
    assert task.state is TaskState.SUCCEEDED
    assert task.result == "c" * 64
    stored = load_task_result(journal, "TASK-R")
    assert stored is not None and stored.summary == "研究完成摘要"

    receipt = next(m for m in chat.messages() if m["message_id"] == tick.receipts[0])
    assert receipt["message_type"] == "control_card"
    assert receipt["execution_status"] == "succeeded"
    assert "任务 TASK-R 执行成功（尝试 1/1，修订 2）：研究完成摘要" in receipt["content"]
    assert receipt["card"]["result_summary"] == "研究完成摘要"
    assert receipt["card"]["report_path"] == "/data/chat-research/TASK-R.md"
    assert receipt["card"]["evidence_digest"] == "c" * 64

    before = len(chat.messages())
    again = runner.tick(task_now=102, now=NOW)
    assert again.worker.executed == () and again.receipts == ()
    assert len(chat.messages()) == before


def test_worker_records_request_failure_and_incident(tmp_path: Path):
    chat = PublicChat(tmp_path / "chat.sqlite3")
    chat.join_human("HUMAN-LOCAL", "本地用户")
    journal = _journal(tmp_path / "tasks.sqlite3")
    journal.initialize()
    journal.create("TASK-F", max_attempts=1, lease_duration=60, retry_delay=5, now=100)
    save_task_request(
        journal,
        "TASK-F",
        kind="research",
        payload={"market": "futures", "instrument": "螺纹钢", "contract": "30#RBL9"},
        source_message_id="MSG-F",
        now=NOW,
    )

    def broken(task_id: str, request: TaskRequest) -> TaskExecutionResult:
        raise RuntimeError("disk exploded")

    runner = LocalTaskRunner(journal, chat, request_executor=broken)
    tick = runner.tick(task_now=100, now=NOW)
    assert tick.worker.failed == ("TASK-F",)
    assert len(tick.receipts) == 1 and len(tick.notifications) == 1
    task = journal.load("TASK-F")
    assert task.state is TaskState.FAILED
    stored = load_task_result(journal, "TASK-F")
    assert stored is not None and stored.ok is False
    assert "本地工具执行异常：RuntimeError" in stored.summary
    cards = {m["message_type"]: m for m in chat.messages()}
    assert cards["control_card"]["execution_status"] == "failed"
    assert "本地工具执行异常：RuntimeError" in cards["control_card"]["content"]
    assert cards["incident_card"]["card"]["severity"] == "high"


def test_service_natural_language_futures_research_end_to_end(tmp_path: Path):
    env = _build_app(
        tmp_path,
        replies=['{"action":"research","market":"futures","instrument":"螺纹钢主力"}'],
    )
    response = env.client.post("/api/chat/messages", json={"content": "帮我研究一下螺纹钢主力"})
    assert response.status_code == 200
    human = response.json()
    assert human["sender_id"] == "HUMAN-LOCAL"

    messages = _messages(env.client)
    assert [m["message_type"] for m in messages] == ["text", "text", "control_card"]
    assert messages[0]["content"] == "帮我研究一下螺纹钢主力"
    ack = messages[1]
    assert ack["sender_id"] == "A00"
    assert "螺纹钢主力连续（30#RBL9）" in ack["content"]
    receipt = messages[2]
    assert receipt["sender_id"] == "SYSTEM"
    assert receipt["execution_status"] == "succeeded"
    assert receipt["mentions"] == ["A05"]
    card = receipt["card"]
    assert card["task_state"] == "succeeded"
    assert card["command_id"].startswith("PLAN-")
    assert "30#RBL9" in card["result_summary"]
    assert len(card["evidence_digest"]) == 64
    report = Path(card["report_path"])
    assert report.exists()
    assert "螺纹钢主力连续（30#RBL9）" in report.read_text(encoding="utf-8")
    refs = {(ref["object_type"], ref["object_id"]) for ref in receipt["references"]}
    assert ("task", card["task_id"]) in refs
    assert ("message", human["message_id"]) in refs

    journal = _journal(env.tasks)
    tasks = journal.list_tasks()
    assert len(tasks) == 1
    assert tasks[0].task_id == card["task_id"]
    assert tasks[0].state is TaskState.SUCCEEDED
    assert tasks[0].attempts == 1 and tasks[0].max_attempts == 1
    register = SyntheticExperimentRegister(env.research)
    protocol_ids = register.protocol_ids()
    assert len(protocol_ids) == 1
    attempts = register.attempts(protocol_ids[0])
    assert [attempt.outcome.kind for attempt in attempts] == [OutcomeKind.COMPLETED]
    with sqlite3.connect(env.research) as conn:
        assert conn.execute("SELECT COUNT(*) FROM synthetic_snapshots").fetchone()[0] >= 6

    audits = [row for row in env.service.list_audits(agent_id="A00") if row["action"] == "invoked"]
    assert len(audits) == 1 and audits[0]["detail"]["ok"] is True
    assert env.transport.calls and env.transport.calls[0]["payload"]["model"] == "deepseek-flash"


def test_service_natural_language_stock_research(tmp_path: Path):
    env = _build_app(
        tmp_path,
        replies=['{"action":"research","market":"stock","instrument":"600000"}'],
    )
    env.client.post("/api/chat/messages", json={"content": "研究一下 600000"})
    messages = _messages(env.client)
    receipt = messages[-1]
    assert receipt["message_type"] == "control_card"
    assert receipt["execution_status"] == "succeeded"
    assert "股票 600000 本地日线研究完成：6 根" in receipt["card"]["result_summary"]
    assert Path(receipt["card"]["report_path"]).exists()


def test_service_none_plan_posts_nothing_extra(tmp_path: Path):
    env = _build_app(tmp_path, replies=['{"action":"none"}'])
    response = env.client.post("/api/chat/messages", json={"content": "大家好，今天先聊聊思路"})
    assert response.status_code == 200
    messages = _messages(env.client)
    assert [m["message_type"] for m in messages] == ["text"]
    assert _journal(env.tasks).list_tasks() == []
    assert env.service.list_audits(agent_id="A00")[0]["action"] == "invoked"


def test_service_invalid_plan_posts_failure_card_without_task(tmp_path: Path):
    env = _build_app(tmp_path, replies=["不是 JSON"])
    env.client.post("/api/chat/messages", json={"content": "研究一下螺纹钢"})
    messages = _messages(env.client)
    assert [m["message_type"] for m in messages] == ["text", "control_card"]
    card_message = messages[1]
    assert card_message["sender_id"] == "SYSTEM"
    assert card_message["execution_status"] == "failed"
    assert "A00 规划输出不合法" in card_message["card"]["result"]
    assert card_message["card"]["command_id"].startswith("PLAN-")
    assert _journal(env.tasks).list_tasks() == []


def test_v33_t08_default_chat_route_does_not_dispatch(tmp_path: Path, monkeypatch):
    env = _build_app(tmp_path, default_router=True)

    def forbidden(*args, **kwargs):
        pytest.fail("chat planning attempted real transport")

    monkeypatch.setattr("urllib.request.build_opener", forbidden)
    response = env.client.post("/api/chat/messages", json={"content": "研究一下螺纹钢"})
    assert response.status_code == 200
    messages = _messages(env.client)
    assert [m["message_type"] for m in messages] == ["text", "control_card"]
    assert "call_gate" in messages[1]["card"]["result"]
    assert messages[1]["execution_status"] == "failed"
    assert _journal(env.tasks).list_tasks() == []
    assert env.transport.calls == []


def test_service_unconfigured_model_and_transport_failure_do_not_create_tasks(tmp_path: Path):
    unconfigured = _build_app(
        tmp_path / "unconfigured",
        replies=['{"action":"none"}'],
        configure_model=False,
    )
    unconfigured.client.post("/api/chat/messages", json={"content": "研究一下螺纹钢"})
    first = _messages(unconfigured.client)
    assert [m["message_type"] for m in first] == ["text", "control_card"]
    assert "A00 无法规划" in first[1]["card"]["result"]
    assert "尚未配置" in first[1]["card"]["result"]
    assert _journal(unconfigured.tasks).list_tasks() == []
    assert unconfigured.transport.calls == []

    failing = _build_app(tmp_path / "failing", replies=[], status=502)
    failing.client.post("/api/chat/messages", json={"content": "研究一下螺纹钢"})
    second = _messages(failing.client)
    assert [m["message_type"] for m in second] == ["text", "control_card"]
    assert "A00 模型调用失败" in second[1]["card"]["result"]
    assert "HTTP 502" in second[1]["card"]["result"]
    assert _journal(failing.tasks).list_tasks() == []


def test_service_ambiguous_instrument_asks_a00_clarification_without_task(tmp_path: Path):
    env = _build_app(
        tmp_path,
        replies=['{"action":"research","market":"futures","instrument":"股指"}'],
        include_if=True,
    )
    env.client.post("/api/chat/messages", json={"content": "研究一下股指"})
    messages = _messages(env.client)
    assert [m["message_type"] for m in messages] == ["text", "text"]
    clarification = messages[1]
    assert clarification["sender_id"] == "A00"
    assert "多个期货品种" in clarification["content"]
    assert "IF（沪深300）" in clarification["content"]
    assert "请直接说出" in clarification["content"]
    assert _journal(env.tasks).list_tasks() == []


def test_service_research_failure_posts_failed_receipt_and_incident(tmp_path: Path):
    env = _build_app(
        tmp_path,
        replies=['{"action":"research","market":"futures","instrument":"螺纹钢"}'],
        bars=1,
    )
    env.client.post("/api/chat/messages", json={"content": "研究一下螺纹钢"})
    messages = _messages(env.client)
    types = [m["message_type"] for m in messages]
    assert types == ["text", "text", "control_card", "incident_card"]
    assert messages[1]["sender_id"] == "A00"
    receipt = messages[2]
    assert receipt["execution_status"] == "failed"
    assert receipt["card"]["task_state"] == "failed"
    assert "不足两个交易日" in receipt["card"]["result_summary"]
    assert messages[3]["card"]["severity"] == "high"
    tasks = _journal(env.tasks).list_tasks()
    assert len(tasks) == 1 and tasks[0].state is TaskState.FAILED


def test_service_keeps_deterministic_commands_ahead_of_model_planner(tmp_path: Path):
    env = _build_app(tmp_path, replies=['{"action":"none"}'])
    env.client.post("/api/chat/messages", json={"content": "创建任务 TASK-9 优先级 P2"})
    assert env.transport.calls == []
    messages = _messages(env.client)
    assert [m["message_type"] for m in messages] == ["text", "control_card"]
    assert messages[1]["execution_status"] == "succeeded"
    task = _journal(env.tasks).load("TASK-9")
    assert task.state is TaskState.READY
    assert [
        row for row in env.service.list_audits(agent_id="A00") if row["action"] == "invoked"
    ] == []
