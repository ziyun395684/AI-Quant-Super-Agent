from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from poc.research.local_strategy_registry import (
    STRATEGY_TEMPLATE,
    LocalStrategyRegistry,
    StrategyCodeRejected,
    StrategyRegistryRejected,
    record_strategy_iteration,
    register_strategy_component,
    register_strategy_version,
    render_components_markdown,
    render_strategy_markdown,
    validate_strategy_code,
)

ROOT = Path(__file__).resolve().parents[2]
CREATED = datetime(2026, 2, 1, tzinfo=UTC)
HYPOTHESIS = "HYP-0123456789AB"
COMPONENT_CODE = "def normalize(value):\n    return value / 2\n"


def _registry(tmp_path: Path) -> LocalStrategyRegistry:
    return LocalStrategyRegistry(tmp_path / "strategy.sqlite3")


def _variant(threshold: int) -> str:
    return STRATEGY_TEMPLATE.replace('"threshold_ticks": 20', f'"threshold_ticks": {threshold}')


def test_validate_strategy_code_accepts_template_and_normalizes_line_endings():
    normalized, digest = validate_strategy_code(STRATEGY_TEMPLATE)
    assert normalized == STRATEGY_TEMPLATE.strip() + "\n"
    assert len(digest) == 64
    windows = validate_strategy_code(STRATEGY_TEMPLATE.replace("\n", "\r\n"))
    assert windows == (normalized, digest)
    assert (
        validate_strategy_code("def helper(value):\n    return value\n", require_interfaces=False)[
            1
        ]
        != digest
    )


@pytest.mark.parametrize(
    "code",
    [
        "",
        "   ",
        "def bad(:\n    pass",
        "PARAMETERS = {}\ndef generate_signal(c): return 1\n",
        (
            "PARAMETERS = {}\n"
            "def generate_signal(c): return 1\n"
            "def manage_position(s, st): return 1\n"
            "def check_risk(st): return 1\n"
            "import socket\n"
        ),
        (
            "PARAMETERS = {}\n"
            "def generate_signal(c): return 1\n"
            "def manage_position(s, st): return 1\n"
            "def check_risk(st):\n    return open('x')\n"
        ),
        "def generate_signal(c):\n    return eval('1')\n",
        "def helper(value):\n    return value.__class__\n",
        "def helper(value):\n    return __import__('os')\n",
        "def helper(value):\n    return value\x00\n",
    ],
)
def test_validate_strategy_code_rejects_unsafe_or_incomplete_code(code):
    with pytest.raises(StrategyCodeRejected):
        validate_strategy_code(code, require_interfaces=True)


def test_validate_strategy_code_rejects_oversized_code():
    with pytest.raises(StrategyCodeRejected):
        validate_strategy_code("x = '" + "a" * 200_001 + "'\n")


def test_validate_strategy_code_rejects_non_text_inputs():
    for value in (5, None, b"code", ["code"]):
        with pytest.raises(StrategyCodeRejected):
            validate_strategy_code(value)


def test_register_version_chain_idempotency_and_conflicts(tmp_path):
    registry = _registry(tmp_path)

    first, created = register_strategy_version(
        registry,
        "local-momentum",
        STRATEGY_TEMPLATE,
        message="初始版本",
        created_at=CREATED,
    )
    assert created is True
    assert first.strategy_id == "LOCAL-MOMENTUM"
    assert first.version == 1
    assert first.parent_version is None
    assert first.message == "初始版本"
    assert registry.get_version("LOCAL-MOMENTUM", 1) == first
    assert registry.list_strategies() == ("LOCAL-MOMENTUM",)

    repeat, created_repeat = register_strategy_version(
        registry,
        "LOCAL-MOMENTUM",
        STRATEGY_TEMPLATE.replace("\n", "\r\n"),
        message="初始版本",
        created_at=CREATED,
    )
    assert created_repeat is False
    assert repeat == first

    with pytest.raises(StrategyRegistryRejected, match="identical strategy code"):
        register_strategy_version(
            registry,
            "LOCAL-MOMENTUM",
            STRATEGY_TEMPLATE,
            message="不同备注",
            created_at=CREATED,
        )

    second, created_second = register_strategy_version(
        registry,
        "LOCAL-MOMENTUM",
        _variant(30),
        parent_version=1,
        message="提高阈值",
        created_at=CREATED,
    )
    assert created_second is True
    assert second.version == 2
    assert second.parent_version == 1
    third, _ = register_strategy_version(
        registry,
        "LOCAL-MOMENTUM",
        _variant(40),
        message="继续提高阈值",
        created_at=CREATED,
    )
    assert third.version == 3
    assert third.parent_version == 2
    assert [item.version for item in registry.list_versions("LOCAL-MOMENTUM")] == [1, 2, 3]

    with pytest.raises(StrategyRegistryRejected, match="parent version must be 3"):
        register_strategy_version(
            registry,
            "LOCAL-MOMENTUM",
            _variant(50),
            parent_version=2,
            created_at=CREATED,
        )
    with pytest.raises(KeyError):
        registry.get_version("LOCAL-MOMENTUM", 9)


def test_register_first_version_rejects_parent_and_bad_inputs(tmp_path):
    registry = _registry(tmp_path)
    with pytest.raises(StrategyRegistryRejected, match="parent version must be None"):
        register_strategy_version(
            registry, "SYNTH-A", STRATEGY_TEMPLATE, parent_version=1, created_at=CREATED
        )
    with pytest.raises(StrategyRegistryRejected):
        register_strategy_version(registry, "bad id!", STRATEGY_TEMPLATE, created_at=CREATED)
    with pytest.raises(StrategyRegistryRejected):
        register_strategy_version(
            registry, "SYNTH-A", STRATEGY_TEMPLATE, message="x" * 501, created_at=CREATED
        )
    with pytest.raises(StrategyRegistryRejected):
        register_strategy_version(
            registry, "SYNTH-A", STRATEGY_TEMPLATE, created_at=datetime(2026, 2, 1)
        )
    with pytest.raises(StrategyRegistryRejected):
        LocalStrategyRegistry("not-a-path")  # type: ignore[arg-type]
    assert registry.list_strategies() == ()


def test_register_component_versions_and_idempotency(tmp_path):
    registry = _registry(tmp_path)

    first, created = register_strategy_component(
        registry,
        "Momentum-Filter",
        COMPONENT_CODE,
        description="半仓过滤",
        created_at=CREATED,
    )
    assert created is True
    assert first.name == "MOMENTUM-FILTER"
    assert first.version == 1
    assert first.component_id.startswith("CMP-")
    assert registry.get_component(first.component_id) == first

    repeat, created_repeat = register_strategy_component(
        registry,
        "momentum-filter",
        COMPONENT_CODE.replace("\r\n", "\n"),
        description="半仓过滤",
        created_at=CREATED,
    )
    assert created_repeat is False
    assert repeat == first

    with pytest.raises(StrategyRegistryRejected, match="identical component code"):
        register_strategy_component(
            registry, "MOMENTUM-FILTER", COMPONENT_CODE, description="其他说明", created_at=CREATED
        )

    second, _ = register_strategy_component(
        registry,
        "MOMENTUM-FILTER",
        "def normalize(value):\n    return value / 3\n",
        description="三分仓过滤",
        created_at=CREATED,
    )
    assert second.version == 2
    assert second.component_id != first.component_id
    assert [component.version for component in registry.list_components()] == [1, 2]
    assert "MOMENTUM-FILTER" in render_components_markdown(registry.list_components())
    assert "尚无策略组件" in render_components_markdown(())
    with pytest.raises(KeyError):
        registry.get_component("CMP-MISSING")
    with pytest.raises(StrategyRegistryRejected):
        register_strategy_component(registry, "bad name!", COMPONENT_CODE, created_at=CREATED)
    with pytest.raises(StrategyRegistryRejected):
        register_strategy_component(
            registry, "MOMENTUM-FILTER", "def f():\n    open('x')\n", created_at=CREATED
        )


def test_record_iteration_validates_versions_and_is_idempotent(tmp_path):
    registry = _registry(tmp_path)
    register_strategy_version(registry, "SYNTH-MOM", STRATEGY_TEMPLATE, created_at=CREATED)
    register_strategy_version(
        registry, "SYNTH-MOM", _variant(30), message="提高阈值", created_at=CREATED
    )
    register_strategy_version(
        registry, "SYNTH-MOM", _variant(40), message="继续提高", created_at=CREATED
    )

    iteration, created = record_strategy_iteration(
        registry,
        "SYNTH-MOM",
        from_version=1,
        to_version=2,
        note="阈值从 20 调整到 30",
        hypothesis_id=HYPOTHESIS,
        created_at=CREATED,
    )
    assert created is True
    assert iteration.iteration_id.startswith("ITR-")
    assert iteration.hypothesis_id == HYPOTHESIS
    again, created_again = record_strategy_iteration(
        registry,
        "SYNTH-MOM",
        from_version=1,
        to_version=2,
        note="阈值从 20 调整到 30",
        hypothesis_id=HYPOTHESIS,
        created_at=CREATED,
    )
    assert created_again is False
    assert again == iteration
    assert registry.list_iterations("SYNTH-MOM") == (iteration,)

    for kwargs in (
        {"from_version": 1, "to_version": 3, "note": "跳过版本"},
        {"from_version": 2, "to_version": 2, "note": "未推进"},
        {"from_version": 0, "to_version": 1, "note": "非法起点"},
        {"from_version": True, "to_version": 2, "note": "布尔值"},
        {"from_version": 1, "to_version": 2, "note": ""},
        {"from_version": 1, "to_version": 2, "note": "备注", "hypothesis_id": "HYP-BAD"},
    ):
        with pytest.raises(StrategyRegistryRejected):
            record_strategy_iteration(registry, "SYNTH-MOM", **kwargs)
    with pytest.raises(KeyError):
        record_strategy_iteration(registry, "SYNTH-MOM", from_version=3, to_version=4, note="缺失")
    with pytest.raises(KeyError):
        record_strategy_iteration(registry, "SYNTH-UNKNOWN", from_version=1, to_version=2, note="x")


def test_render_strategy_version_history_and_iterations(tmp_path):
    registry = _registry(tmp_path)
    assert "尚无策略版本" in render_strategy_markdown(registry, "SYNTH-EMPTY")
    first, _ = register_strategy_version(
        registry, "SYNTH-MOM", STRATEGY_TEMPLATE, message="初始版本", created_at=CREATED
    )
    second, _ = register_strategy_version(
        registry, "SYNTH-MOM", _variant(30), message="提高阈值", created_at=CREATED
    )
    record_strategy_iteration(
        registry,
        "SYNTH-MOM",
        from_version=1,
        to_version=2,
        note="阈值调整",
        hypothesis_id=HYPOTHESIS,
        created_at=CREATED,
    )
    text = render_strategy_markdown(registry, "SYNTH-MOM")
    assert "# 本地策略版本历史：SYNTH-MOM" in text
    assert first.code_digest in text
    assert second.code_digest in text
    assert "提高阈值" in text
    assert "阈值调整" in text
    assert "ITR-" in text
    assert HYPOTHESIS in text


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [sys.executable, "-X", "utf8", str(ROOT / "scripts" / "run_local_strategy.py"), *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def test_cli_versions_history_iteration_and_template(tmp_path):
    database = tmp_path / "strategy.sqlite3"
    first_code = tmp_path / "v1.py"
    second_code = tmp_path / "v2.py"
    first_code.write_text(STRATEGY_TEMPLATE, encoding="utf-8")
    second_code.write_text(_variant(30), encoding="utf-8")

    template = _cli("--database", str(database), "--print-template")
    assert template.returncode == 0, template.stderr
    assert "def generate_signal" in template.stdout

    registered = _cli(
        "--database",
        str(database),
        "--register-version",
        "--strategy-id",
        "SYNTH-MOM",
        "--code-file",
        str(first_code),
        "--message",
        "初始版本",
    )
    assert registered.returncode == 0, registered.stderr
    assert "已登记策略版本：SYNTH-MOM v1" in registered.stdout
    assert "父版本：无" in registered.stdout
    assert "代码摘要：" in registered.stdout

    repeated = _cli(
        "--database",
        str(database),
        "--register-version",
        "--strategy-id",
        "SYNTH-MOM",
        "--code-file",
        str(first_code),
        "--message",
        "初始版本",
    )
    assert repeated.returncode == 0, repeated.stderr
    assert "已存在相同策略版本：SYNTH-MOM v1" in repeated.stdout

    second = _cli(
        "--database",
        str(database),
        "--register-version",
        "--strategy-id",
        "SYNTH-MOM",
        "--code-file",
        str(second_code),
        "--parent-version",
        "1",
        "--message",
        "提高阈值",
    )
    assert second.returncode == 0, second.stderr
    assert "已登记策略版本：SYNTH-MOM v2" in second.stdout
    assert "父版本：1" in second.stdout

    iteration = _cli(
        "--database",
        str(database),
        "--record-iteration",
        "--strategy-id",
        "SYNTH-MOM",
        "--from-version",
        "1",
        "--to-version",
        "2",
        "--note",
        "阈值调整",
        "--hypothesis-id",
        HYPOTHESIS,
    )
    assert iteration.returncode == 0, iteration.stderr
    assert "已登记研究迭代：ITR-" in iteration.stdout

    history = _cli("--database", str(database), "--show-history", "--strategy-id", "SYNTH-MOM")
    assert history.returncode == 0, history.stderr
    assert "# 本地策略版本历史：SYNTH-MOM" in history.stdout
    assert "阈值调整" in history.stdout
    assert HYPOTHESIS in history.stdout


def test_cli_rejects_bad_code_and_action_errors(tmp_path):
    database = tmp_path / "strategy.sqlite3"
    bad_code = tmp_path / "bad.py"
    bad_code.write_text("def broken(:\n", encoding="utf-8")
    component_code = tmp_path / "component.py"
    component_code.write_text(COMPONENT_CODE, encoding="utf-8")

    invalid = _cli(
        "--database",
        str(database),
        "--register-version",
        "--strategy-id",
        "SYNTH-MOM",
        "--code-file",
        str(bad_code),
    )
    assert invalid.returncode == 2
    assert "错误：" in invalid.stderr

    bad_interface = tmp_path / "interface.py"
    bad_interface.write_text("def helper():\n    return 1\n", encoding="utf-8")
    incomplete = _cli(
        "--database",
        str(database),
        "--register-version",
        "--strategy-id",
        "SYNTH-MOM",
        "--code-file",
        str(bad_interface),
    )
    assert incomplete.returncode == 2
    assert "missing required interfaces" in incomplete.stderr

    component = _cli(
        "--database",
        str(database),
        "--register-component",
        "--name",
        "momentum-filter",
        "--code-file",
        str(component_code),
        "--description",
        "半仓过滤",
    )
    assert component.returncode == 0, component.stderr
    assert "已登记策略组件：CMP-" in component.stdout
    listed = _cli("--database", str(database), "--list-components")
    assert listed.returncode == 0, listed.stderr
    assert "本地可复用策略组件" in listed.stdout
    assert "MOMENTUM-FILTER" in listed.stdout

    no_action = _cli("--database", str(database))
    assert no_action.returncode == 2
    two_actions = _cli("--database", str(database), "--list-components", "--print-template")
    assert two_actions.returncode == 2
    missing_file = _cli(
        "--database",
        str(database),
        "--register-version",
        "--strategy-id",
        "SYNTH-MOM",
        "--code-file",
        str(tmp_path / "missing.py"),
    )
    assert missing_file.returncode == 2
