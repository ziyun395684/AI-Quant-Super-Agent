from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

from poc.research.local_strategy_forge import (
    ForgeRejected,
    design_strategy_logic,
    evaluate_strategy_function,
    forge_strategy,
    generate_strategy_code,
    register_forged_strategy,
    render_forge_markdown,
    repair_strategy_code,
    run_strategy_self_tests,
)
from poc.research.local_strategy_registry import (
    LocalStrategyRegistry,
    validate_strategy_code,
)

ROOT = Path(__file__).resolve().parents[2]


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(ROOT / "scripts" / "run_local_strategy_forge.py"),
            *args,
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def test_design_logic_breakout_and_reversion_rules():
    breakout = design_strategy_logic(
        mode="breakout",
        threshold_ticks=15,
        fee_per_change=3,
        initial_cash=500_000,
        max_drawdown_pct=25,
    )
    assert breakout.mode == "breakout"
    assert breakout.threshold_ticks == 15
    assert "上涨 ≥ 15 跳产生 BUY" in breakout.entry_rule
    assert "下跌 ≥ 15 跳产生 SELL" in breakout.entry_rule
    assert "25%" in breakout.risk_rule
    assert "OPEN_LONG" in breakout.exit_rule

    reversion = design_strategy_logic(mode="reversion", threshold_ticks=8)
    assert reversion.mode == "reversion"
    assert "下跌 ≥ 8 跳产生 BUY" in reversion.entry_rule
    assert reversion.entry_rule != breakout.entry_rule


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"mode": "unknown"}, "mode must be one of"),
        ({"threshold_ticks": 0}, "threshold_ticks must be an integer"),
        ({"threshold_ticks": True}, "threshold_ticks must be an integer"),
        ({"threshold_ticks": 10_001}, "threshold_ticks must be an integer"),
        ({"fee_per_change": -1}, "fee_per_change must be an integer"),
        ({"fee_per_change": 1_000_001}, "fee_per_change must be an integer"),
        ({"initial_cash": 0}, "initial_cash must be an integer"),
        ({"max_drawdown_pct": 0}, "max_drawdown_pct must be an integer"),
        ({"max_drawdown_pct": 101}, "max_drawdown_pct must be an integer"),
    ],
)
def test_design_logic_rejects_invalid_spec(kwargs, match):
    with pytest.raises(ForgeRejected, match=match):
        design_strategy_logic(**kwargs)


def test_generated_code_passes_static_guard_for_both_modes():
    for mode in ("breakout", "reversion"):
        logic = design_strategy_logic(mode=mode, threshold_ticks=12)
        code = generate_strategy_code(logic)
        normalized, digest = validate_strategy_code(code)
        assert normalized == code
        assert len(digest) == 64
        for name in ("PARAMETERS", "generate_signal", "manage_position", "check_risk"):
            assert name in code
        tests = run_strategy_self_tests(code, logic)
        assert [test.name for test in tests] == [
            "static_guard",
            "parameters_match",
            "signal_vectors",
            "position_vectors",
            "risk_vectors",
        ]
        assert all(test.passed for test in tests), tests


def test_generated_code_behavioral_vectors_through_restricted_interpreter():
    breakout = design_strategy_logic(mode="breakout", threshold_ticks=20, max_drawdown_pct=20)
    code = generate_strategy_code(breakout)

    def signal(change: int) -> object:
        return evaluate_strategy_function(
            code, "generate_signal", {"reference_ticks": 1000, "close_ticks": 1000 + change}
        )

    assert signal(20) == "BUY"
    assert signal(-20) == "SELL"
    assert signal(19) == "HOLD"
    assert signal(-19) == "HOLD"
    assert signal(100) == "BUY"

    reversion_code = generate_strategy_code(design_strategy_logic(mode="reversion"))
    assert (
        evaluate_strategy_function(
            reversion_code, "generate_signal", {"reference_ticks": 1000, "close_ticks": 1020}
        )
        == "SELL"
    )
    assert (
        evaluate_strategy_function(
            reversion_code, "generate_signal", {"reference_ticks": 1000, "close_ticks": 980}
        )
        == "BUY"
    )

    assert evaluate_strategy_function(code, "manage_position", "BUY", {"units": 0}) == "OPEN_LONG"
    assert evaluate_strategy_function(code, "manage_position", "BUY", {"units": 5}) == "HOLD"
    assert evaluate_strategy_function(code, "manage_position", "SELL", {"units": 5}) == "CLOSE_LONG"
    assert evaluate_strategy_function(code, "manage_position", "SELL", {"units": 0}) == "HOLD"
    assert evaluate_strategy_function(code, "check_risk", {"drawdown_pct": 20}) is True
    assert evaluate_strategy_function(code, "check_risk", {"drawdown_pct": 21}) is False


def test_self_tests_detect_wrong_parameters_missing_interface_and_unsafe_code():
    logic = design_strategy_logic(threshold_ticks=20)
    generated = generate_strategy_code(logic)
    wrong_parameters = generated.replace('"threshold_ticks": 20', '"threshold_ticks": 99')
    failed = {test.name: test for test in run_strategy_self_tests(wrong_parameters, logic)}
    assert failed["static_guard"].passed is True
    assert failed["parameters_match"].passed is False
    assert "PARAMETERS 与设计不一致" in failed["parameters_match"].detail
    assert failed["signal_vectors"].passed is False

    missing_interface = generated.replace("def check_risk(state):", "def other_risk(state):")
    static_result = run_strategy_self_tests(missing_interface, logic)[0]
    assert static_result.passed is False
    assert "missing required interfaces" in static_result.detail

    unsafe = "import os\n" + generated
    unsafe_result = run_strategy_self_tests(unsafe, logic)[0]
    assert unsafe_result.passed is False
    assert "import not allowed" in unsafe_result.detail


def test_repair_rewrites_parameters_and_normalizes_line_endings():
    logic = design_strategy_logic(threshold_ticks=20)
    generated = generate_strategy_code(logic)
    candidate = (
        generated.replace('"threshold_ticks": 20', '"threshold_ticks": 99')
        .replace("\n", "\r\n")
        .rstrip("\r\n")
    )
    repaired, notes = repair_strategy_code(candidate, logic)
    assert repaired == generated
    assert "已规范化换行为 LF" in notes
    assert "已补末尾换行" in notes
    assert "已用规范参数重写 PARAMETERS" in notes

    forged = forge_strategy(threshold_ticks=20, candidate_code=candidate)
    assert forged.passed is True
    assert forged.code == generated
    assert forged.repairs == notes
    assert forged.code_digest == hashlib.sha256(generated.encode("utf-8")).hexdigest()


def test_repair_does_not_fix_unsafe_or_missing_interface_code():
    logic = design_strategy_logic(threshold_ticks=20)
    generated = generate_strategy_code(logic)
    unsafe = "import os\n" + generated
    repaired, notes = repair_strategy_code(unsafe, logic)
    assert notes == ()
    assert repaired == unsafe
    forged = forge_strategy(threshold_ticks=20, candidate_code=unsafe)
    assert forged.passed is False
    assert forged.repairs == ()
    assert forged.tests[0].passed is False

    missing = generated.replace("def check_risk(state):", "def other_risk(state):")
    forged_missing = forge_strategy(threshold_ticks=20, candidate_code=missing)
    assert forged_missing.passed is False
    assert forged_missing.repairs == ()


def test_forge_strategy_without_candidate_is_deterministic_and_passing():
    first = forge_strategy(
        mode="reversion",
        threshold_ticks=10,
        fee_per_change=2,
        initial_cash=200_000,
        max_drawdown_pct=15,
    )
    second = forge_strategy(
        mode="reversion",
        threshold_ticks=10,
        fee_per_change=2,
        initial_cash=200_000,
        max_drawdown_pct=15,
    )
    assert first.passed is True
    assert first.repairs == ()
    assert first.code == second.code
    assert first.code_digest == second.code_digest
    assert first.code == generate_strategy_code(first.logic)


def test_evaluate_strategy_function_rejects_unsupported_inputs():
    with pytest.raises(ForgeRejected, match="must be text"):
        evaluate_strategy_function(123, "generate_signal")  # type: ignore[arg-type]
    with pytest.raises(ForgeRejected, match="not defined"):
        evaluate_strategy_function("PARAMETERS = {}\n", "generate_signal")
    with pytest.raises(ForgeRejected, match="expects 1 arguments"):
        evaluate_strategy_function(
            "def generate_signal(context):\n    return 1\n", "generate_signal"
        )
    with pytest.raises(ForgeRejected, match="unsupported top-level statement"):
        evaluate_strategy_function("for x in range(2):\n    y = 1\n", "generate_signal")
    with pytest.raises(ForgeRejected, match="whitelisted pure builtins"):
        evaluate_strategy_function(
            "def generate_signal(context):\n    return print(context)\n", "generate_signal", {}
        )
    with pytest.raises(ForgeRejected, match="invalid syntax"):
        evaluate_strategy_function("def broken(:\n", "generate_signal")


def test_render_markdown_contains_boundary_rules_and_tests():
    forged = forge_strategy(mode="breakout", threshold_ticks=20)
    text = render_forge_markdown(forged)
    assert text.startswith("# 本地策略逻辑设计与代码生成自检")
    assert "不调用 AI 或模型" in text
    assert "不代表正式策略设计" in text
    assert "入场逻辑：" in text
    assert "自检：5/5 通过（通过）" in text
    assert "修复记录：无" in text
    assert "| static_guard | 通过 |" in text
    assert "| signal_vectors | 通过 |" in text
    assert forged.code_digest in text


def test_register_forged_strategy_rejects_failed_and_registers_passing(tmp_path):
    failed = forge_strategy(candidate_code="import os\n")
    with pytest.raises(ForgeRejected, match="failed self-tests"):
        register_forged_strategy(tmp_path / "r.sqlite3", "SYNTH-FORGE", failed)
    with pytest.raises(ForgeRejected, match="must be a pathlib.Path"):
        register_forged_strategy("r.sqlite3", "SYNTH-FORGE", forge_strategy())

    database = tmp_path / "r.sqlite3"
    forged = forge_strategy(threshold_ticks=25)
    record, created = register_forged_strategy(
        database, "SYNTH-FORGE", forged, message="本地模板生成"
    )
    assert created is True
    assert (record.strategy_id, record.version) == ("SYNTH-FORGE", 1)
    assert record.code_digest == forged.code_digest
    again, created_again = register_forged_strategy(
        database, "SYNTH-FORGE", forged, message="本地模板生成"
    )
    assert created_again is False
    assert again.version == 1
    registry = LocalStrategyRegistry(database)
    assert [item.version for item in registry.list_versions("SYNTH-FORGE")] == [1]


def test_cli_generates_writes_code_and_report(tmp_path):
    code_path = tmp_path / "out" / "strategy.py"
    report_path = tmp_path / "out" / "report.md"
    completed = _cli(
        "--mode",
        "reversion",
        "--threshold-ticks",
        "10",
        "--fee-per-change",
        "2",
        "--initial-cash",
        "200000",
        "--max-drawdown-pct",
        "15",
        "--output",
        str(code_path),
        "--report",
        str(report_path),
    )
    assert completed.returncode == 0, completed.stderr
    assert "已设计策略逻辑：reversion（阈值 10 跳）" in completed.stdout
    assert "自检结果：5/5 通过" in completed.stdout
    assert "修复记录：无" in completed.stdout
    assert "代码摘要：" in completed.stdout
    assert code_path.exists() and report_path.exists()
    validate_strategy_code(code_path.read_text(encoding="utf-8"))
    report = report_path.read_text(encoding="utf-8")
    assert "不调用 AI 或模型" in report
    assert "自检：5/5 通过（通过）" in report


def test_cli_repairs_candidate_file_and_rejects_unfixable_candidate(tmp_path):
    logic = design_strategy_logic(threshold_ticks=20)
    generated = generate_strategy_code(logic)
    candidate = tmp_path / "candidate.py"
    candidate.write_text(
        generated.replace('"threshold_ticks": 20', '"threshold_ticks": 99'), encoding="utf-8"
    )
    code_path = tmp_path / "repaired.py"
    repaired = _cli(
        "--candidate-code-file",
        str(candidate),
        "--output",
        str(code_path),
    )
    assert repaired.returncode == 0, repaired.stderr
    assert "自检结果：5/5 通过" in repaired.stdout
    assert "修复记录：已用规范参数重写 PARAMETERS" in repaired.stdout
    assert code_path.read_text(encoding="utf-8") == generated

    unsafe = tmp_path / "unsafe.py"
    unsafe.write_text("import os\n" + generated, encoding="utf-8")
    rejected = _cli("--candidate-code-file", str(unsafe))
    assert rejected.returncode == 2
    assert "自检结果：" in rejected.stdout
    assert "未通过自检：static_guard" in rejected.stderr


def test_cli_errors_for_bad_spec_missing_candidate_and_pair_arguments(tmp_path):
    bad_spec = _cli("--threshold-ticks", "0")
    assert bad_spec.returncode == 2
    assert "错误：" in bad_spec.stderr

    bad_mode = _cli("--mode", "unknown")
    assert bad_mode.returncode == 2

    missing_candidate = _cli("--candidate-code-file", str(tmp_path / "missing.py"))
    assert missing_candidate.returncode == 2
    assert "cannot read --candidate-code-file" in missing_candidate.stderr

    missing_pair = _cli("--database", str(tmp_path / "r.sqlite3"))
    assert missing_pair.returncode == 2
    assert "--database and --strategy-id" in missing_pair.stderr

    bad_id = _cli(
        "--database",
        str(tmp_path / "r.sqlite3"),
        "--strategy-id",
        "bad id",
    )
    assert bad_id.returncode == 2
    assert "错误：" in bad_id.stderr


def test_cli_registers_forged_strategy_idempotently(tmp_path):
    database = tmp_path / "registry.sqlite3"
    args = [
        "--threshold-ticks",
        "30",
        "--database",
        str(database),
        "--strategy-id",
        "SYNTH-FORGE-CLI",
        "--message",
        "cli forged",
    ]
    first = _cli(*args)
    assert first.returncode == 0, first.stderr
    assert "已登记策略版本：SYNTH-FORGE-CLI v1" in first.stdout
    second = _cli(*args)
    assert second.returncode == 0, second.stderr
    assert "已存在相同策略版本：SYNTH-FORGE-CLI v1" in second.stdout
