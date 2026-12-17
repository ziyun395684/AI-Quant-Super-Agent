from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from poc.research.local_strategy_dossier import (
    DOSSIER_FORMAT,
    REQUIRED_INTERFACES,
    DossierRejected,
    build_local_strategy_dossier,
    detect_strategy_interfaces,
    extract_strategy_parameters,
    render_local_strategy_dossier_markdown,
    strategy_dossier_digest,
    write_local_strategy_dossier,
)
from poc.research.local_strategy_forge import design_strategy_logic, generate_strategy_code
from poc.research.local_strategy_registry import (
    STRATEGY_TEMPLATE,
    LocalStrategyRegistry,
    record_strategy_iteration,
    register_strategy_version,
    validate_strategy_code,
)

ROOT = Path(__file__).resolve().parents[2]
CREATED = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


def _registry(tmp_path: Path) -> tuple[LocalStrategyRegistry, Path]:
    db = tmp_path / "strategies.sqlite3"
    return LocalStrategyRegistry(db), db


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(ROOT / "scripts" / "run_local_strategy_dossier.py"),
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


def _insert_raw(db: Path, strategy_id: str, code: str) -> None:
    normalized, digest = validate_strategy_code(code, require_interfaces=False)
    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT INTO local_strategy_versions "
            "(strategy_id, version, code, code_digest, parent_version, message, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                strategy_id,
                1,
                normalized,
                digest,
                None,
                "raw",
                "2026-01-02T00:00:00.000000+00:00",
            ),
        )


def test_extract_parameters_from_template_and_forged_code():
    assert extract_strategy_parameters(STRATEGY_TEMPLATE) == {
        "threshold_ticks": 20,
        "fee_per_change": 100,
    }
    logic = design_strategy_logic(
        mode="breakout",
        threshold_ticks=25,
        fee_per_change=5,
        initial_cash=150000,
        max_drawdown_pct=12,
    )
    code = generate_strategy_code(logic)
    assert extract_strategy_parameters(code) == {
        "mode": "breakout",
        "threshold_ticks": 25,
        "fee_per_change": 5,
        "initial_cash": 150000,
        "max_drawdown_pct": 12,
    }
    assert detect_strategy_interfaces(code) == REQUIRED_INTERFACES
    assert extract_strategy_parameters('PARAMETERS: dict = {"a": 1}\n') == {"a": 1}


@pytest.mark.parametrize(
    ("code", "message"),
    [
        ("", "non-empty string"),
        (123, "non-empty string"),
        ("PARAMETERS = {\n", "not valid Python"),
        ("def generate_signal(context):\n    return {}\n", "assignment is missing"),
        ("PARAMETERS = {'a': 1}\nPARAMETERS = {'a': 2}\n", "exactly once"),
        ("PARAMETERS: dict\n", "has no value"),
        ("PARAMETERS = dict(a=1)\n", "literal mapping"),
        ("PARAMETERS = [1, 2]\n", "literal mapping"),
        ("PARAMETERS = {}\n", "must not be empty"),
        ("PARAMETERS = {1: 2}\n", "non-empty strings"),
        ("PARAMETERS = {' ': 1}\n", "non-empty strings"),
        ("PARAMETERS = {'a': {1, 2}}\n", "JSON-compatible"),
    ],
)
def test_extract_parameters_rejects_bad_definitions(code, message):
    with pytest.raises(DossierRejected, match=message):
        extract_strategy_parameters(code)


def test_detect_interfaces_reports_defined_order_and_rejects_bad_code():
    code = "def check_risk(state):\n    return {}\n\ndef generate_signal(context):\n    return {}\n"
    assert detect_strategy_interfaces(code) == ("generate_signal", "check_risk")
    assert detect_strategy_interfaces("x = 1\n") == ()
    with pytest.raises(DossierRejected, match="not valid Python"):
        detect_strategy_interfaces("def broken(:\n")
    with pytest.raises(DossierRejected, match="non-empty string"):
        detect_strategy_interfaces(None)


def test_build_dossier_from_registered_template_version(tmp_path):
    registry, _ = _registry(tmp_path)
    record, created = register_strategy_version(
        registry, "alpha", STRATEGY_TEMPLATE, message="初始版本", created_at=CREATED
    )
    assert created is True
    dossier = build_local_strategy_dossier(registry, "alpha", 1)
    assert dossier.strategy_id == "ALPHA"
    assert dossier.version == 1
    assert dossier.parent_version is None
    assert dossier.message == "初始版本"
    assert dossier.code_digest == record.code_digest
    assert dossier.created_at == "2026-01-02T03:04:05.000000+00:00"
    assert dossier.parameters == {"threshold_ticks": 20, "fee_per_change": 100}
    assert dossier.interfaces == REQUIRED_INTERFACES
    assert dossier.source_code == record.code == STRATEGY_TEMPLATE
    assert dossier.predecessor_count == 0
    assert dossier.iteration_count == 0


def test_dossier_tracks_versions_iterations_and_predecessors(tmp_path):
    registry, _ = _registry(tmp_path)
    register_strategy_version(
        registry, "alpha", STRATEGY_TEMPLATE, message="初始版本", created_at=CREATED
    )
    logic = design_strategy_logic(
        mode="reversion",
        threshold_ticks=30,
        fee_per_change=5,
        initial_cash=200000,
        max_drawdown_pct=15,
    )
    second_code = generate_strategy_code(logic)
    version_two, created = register_strategy_version(
        registry,
        "alpha",
        second_code,
        parent_version=1,
        message="加入回归模式",
        created_at=CREATED,
    )
    assert created is True
    record_strategy_iteration(
        registry,
        "alpha",
        from_version=1,
        to_version=2,
        note="调整阈值",
        hypothesis_id="HYP-ABCDEF012345",
        created_at=CREATED,
    )

    first = build_local_strategy_dossier(registry, "alpha", 1)
    second = build_local_strategy_dossier(registry, "alpha", 2)
    assert first.source_code == STRATEGY_TEMPLATE
    assert first.parameters == {"threshold_ticks": 20, "fee_per_change": 100}
    assert first.predecessor_count == 0
    assert first.iteration_count == 1
    assert second.version == 2
    assert second.parent_version == 1
    assert second.code_digest == version_two.code_digest
    assert second.message == "加入回归模式"
    assert second.source_code == second_code
    assert second.parameters == {
        "mode": "reversion",
        "threshold_ticks": 30,
        "fee_per_change": 5,
        "initial_cash": 200000,
        "max_drawdown_pct": 15,
    }
    assert second.predecessor_count == 1
    assert second.iteration_count == 1
    assert strategy_dossier_digest(first) != strategy_dossier_digest(second)


def test_dossier_digest_is_deterministic_and_sensitive(tmp_path):
    registry, _ = _registry(tmp_path)
    register_strategy_version(
        registry, "alpha", STRATEGY_TEMPLATE, message="初始版本", created_at=CREATED
    )
    first = build_local_strategy_dossier(registry, "alpha", 1)
    again = build_local_strategy_dossier(registry, "alpha", 1)
    assert strategy_dossier_digest(first) == strategy_dossier_digest(again)
    assert len(strategy_dossier_digest(first)) == 64

    assert strategy_dossier_digest(replace(first, message="其他")) != strategy_dossier_digest(first)
    assert strategy_dossier_digest(replace(first, parameters={"threshold_ticks": 21})) != (
        strategy_dossier_digest(first)
    )
    assert strategy_dossier_digest(replace(first, source_code=first.source_code + "\n")) != (
        strategy_dossier_digest(first)
    )
    assert strategy_dossier_digest(replace(first, iteration_count=1)) != strategy_dossier_digest(
        first
    )
    with pytest.raises(DossierRejected, match="LocalStrategyDossier"):
        strategy_dossier_digest("not-a-dossier")


def test_build_rejects_missing_version_and_bad_arguments(tmp_path):
    registry, db = _registry(tmp_path)
    register_strategy_version(
        registry, "alpha", STRATEGY_TEMPLATE, message="初始版本", created_at=CREATED
    )
    with pytest.raises(DossierRejected, match="strategy version not found: alpha v9"):
        build_local_strategy_dossier(registry, "alpha", 9)
    with pytest.raises(DossierRejected, match="version must be a positive integer"):
        build_local_strategy_dossier(registry, "alpha", 0)
    with pytest.raises(DossierRejected, match="version must be a positive integer"):
        build_local_strategy_dossier(registry, "alpha", "1")
    with pytest.raises(DossierRejected, match="strategy id must be a non-empty string"):
        build_local_strategy_dossier(registry, "  ", 1)
    with pytest.raises(DossierRejected, match="LocalStrategyRegistry"):
        build_local_strategy_dossier("not-a-registry", "alpha", 1)
    with pytest.raises(DossierRejected, match="must be a Path"):
        write_local_strategy_dossier(str(db), "alpha", 1)
    with pytest.raises(DossierRejected, match="database not found"):
        write_local_strategy_dossier(tmp_path / "missing.sqlite3", "alpha", 1)


def test_build_rejects_tampered_code_and_digest_mismatch(tmp_path):
    registry, db = _registry(tmp_path)
    register_strategy_version(
        registry, "alpha", STRATEGY_TEMPLATE, message="初始版本", created_at=CREATED
    )
    with sqlite3.connect(db) as conn:
        conn.execute(
            "UPDATE local_strategy_versions SET code = code || ? WHERE strategy_id = 'ALPHA'",
            ("\n# tampered\n",),
        )
    with pytest.raises(DossierRejected, match="digest mismatch"):
        build_local_strategy_dossier(registry, "alpha", 1)

    with sqlite3.connect(db) as conn:
        conn.execute(
            "UPDATE local_strategy_versions SET code = ? WHERE strategy_id = 'ALPHA'",
            ("import os\nPARAMETERS = {'a': 1}\n",),
        )
    with pytest.raises(DossierRejected, match="failed validation"):
        build_local_strategy_dossier(registry, "alpha", 1)


def test_build_rejects_registered_code_without_parameters_or_interfaces(tmp_path):
    registry, db = _registry(tmp_path)
    _insert_raw(db, "NOPARAMS", "def generate_signal(context):\n    return {}\n")
    with pytest.raises(DossierRejected, match="assignment is missing"):
        build_local_strategy_dossier(registry, "NOPARAMS", 1)

    _insert_raw(db, "NOINTERFACES", "PARAMETERS = {'a': 1}\n")
    with pytest.raises(DossierRejected, match="missing required interface functions"):
        build_local_strategy_dossier(registry, "NOINTERFACES", 1)


def test_render_template_dossier_sections_boundary_and_source(tmp_path):
    registry, _ = _registry(tmp_path)
    register_strategy_version(
        registry, "alpha", STRATEGY_TEMPLATE, message="初始版本", created_at=CREATED
    )
    dossier = build_local_strategy_dossier(registry, "alpha", 1)
    text = render_local_strategy_dossier_markdown(dossier)
    assert text == render_local_strategy_dossier_markdown(
        build_local_strategy_dossier(registry, "alpha", 1)
    )
    assert text.startswith("# 本地策略研究档案：ALPHA v1\n")
    assert f"- 档案格式：`{DOSSIER_FORMAT}`" in text
    assert f"- 档案摘要：`{strategy_dossier_digest(dossier)}`" in text
    assert "不构成正式交付档案（DEL-001/002/003/009 正式验收留二期）" in text
    assert "## 1. 策略说明书" in text
    assert "## 2. 参数及运行配置" in text
    assert "## 3. 完整策略源代码" in text
    assert "## 4. 风险及适用条件说明书" in text
    assert "- 登记版本：v1（父版本：无（首个版本））" in text
    assert "- 登记备注：初始版本" in text
    assert "- 接口清单：`generate_signal`、`manage_position`、`check_risk`" in text
    assert "- 触发阈值：`threshold_ticks=20` tick" in text
    assert "- 调仓费用参数：`fee_per_change=100`" in text
    assert "| `fee_per_change` | `100` |" in text
    assert "| `threshold_ticks` | `20` |" in text
    assert "```python\n" + STRATEGY_TEMPLATE.rstrip("\n") + "\n```" in text
    assert "仅限本地个人研究" in text
    assert "已声明 `fee_per_change=100`" in text
    assert "未声明 `max_drawdown_pct`" in text
    assert "- 前序版本数：0" in text
    assert "- 已登记研究迭代数：0" in text


def test_render_forged_dossier_includes_logic_and_risk_parameters(tmp_path):
    registry, _ = _registry(tmp_path)
    logic = design_strategy_logic(
        mode="reversion",
        threshold_ticks=30,
        fee_per_change=5,
        initial_cash=200000,
        max_drawdown_pct=15,
    )
    code = generate_strategy_code(logic)
    register_strategy_version(registry, "wave", code, message="回归版", created_at=CREATED)
    dossier = build_local_strategy_dossier(registry, "wave", 1)
    text = render_local_strategy_dossier_markdown(dossier)
    assert "- 模式：`'reversion'`（回归）" in text
    assert "- 触发阈值：`threshold_ticks=30` tick" in text
    assert "- 初始资金参数：`initial_cash=200000`" in text
    assert "- 回撤约束参数：`max_drawdown_pct=15`" in text
    assert "已声明 `max_drawdown_pct=15`" in text
    assert "已声明 `fee_per_change=5`" in text
    assert "修改 `threshold_ticks` 等任何参数后必须重新通过自检并登记新版本" in text
    assert '| `mode` | `"reversion"` |' in text


def test_render_escapes_code_fence_when_source_contains_backticks(tmp_path):
    registry, _ = _registry(tmp_path)
    code = 'NOTE = "```triple```"\n' + STRATEGY_TEMPLATE
    register_strategy_version(registry, "fence", code, message="含反引号", created_at=CREATED)
    dossier = build_local_strategy_dossier(registry, "fence", 1)
    assert dossier.parameters == {"threshold_ticks": 20, "fee_per_change": 100}
    text = render_local_strategy_dossier_markdown(dossier)
    assert "````python" in text
    assert 'NOTE = "```triple```"' in text
    assert "\n````\n" in text


def test_render_rejects_non_dossier():
    with pytest.raises(DossierRejected, match="LocalStrategyDossier"):
        render_local_strategy_dossier_markdown("not-a-dossier")


def test_cli_renders_dossier_to_stdout_and_file_and_errors(tmp_path):
    registry, db = _registry(tmp_path)
    register_strategy_version(
        registry, "alpha", STRATEGY_TEMPLATE, message="初始版本", created_at=CREATED
    )

    stdout_run = _cli("--database", str(db), "--strategy-id", "alpha", "--version", "1")
    assert stdout_run.returncode == 0, stdout_run.stderr
    assert "# 本地策略研究档案：ALPHA v1" in stdout_run.stdout
    assert "## 3. 完整策略源代码" in stdout_run.stdout
    assert STRATEGY_TEMPLATE.rstrip("\n") in stdout_run.stdout

    output = tmp_path / "out" / "dossier.md"
    file_run = _cli(
        "--database",
        str(db),
        "--strategy-id",
        "ALPHA",
        "--version",
        "1",
        "--output",
        str(output),
    )
    assert file_run.returncode == 0, file_run.stderr
    assert "本地策略档案：ALPHA v1" in file_run.stdout
    assert "代码摘要：" in file_run.stdout
    assert "档案摘要：" in file_run.stdout
    assert f"已写入：{output}" in file_run.stdout
    assert output.read_text(encoding="utf-8").startswith("# 本地策略研究档案：ALPHA v1\n")

    missing = _cli("--database", str(db), "--strategy-id", "alpha", "--version", "9")
    assert missing.returncode == 2
    assert "not found" in missing.stderr

    zero = _cli("--database", str(db), "--strategy-id", "alpha", "--version", "0")
    assert zero.returncode == 2
    assert "positive integer" in zero.stderr

    no_db = _cli(
        "--database",
        str(tmp_path / "missing.sqlite3"),
        "--strategy-id",
        "alpha",
        "--version",
        "1",
    )
    assert no_db.returncode == 2
    assert "database not found" in no_db.stderr

    bad_args = _cli("--database", str(db))
    assert bad_args.returncode == 2
