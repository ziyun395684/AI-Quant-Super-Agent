from __future__ import annotations

import json
import os
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

import pytest

from poc.research.local_hypothesis_templates import (
    HYPOTHESIS_FORMAT,
    TEMPLATE_LABELS,
    TEMPLATES,
    HypothesisTemplateRejected,
    candidate_digest,
    candidate_evidence,
    generate_hypothesis_candidate,
    render_hypothesis_markdown,
)

ROOT = Path(__file__).resolve().parents[2]
HEADER = "日期,股票代码,开盘,收盘,最高,最低,成交量\n"
CLOSES = ("10.00", "10.30", "10.10", "10.60", "10.40", "10.90")
DAYS = ("2021-01-04", "2021-01-05", "2021-01-06", "2021-01-07", "2021-01-08", "2021-01-11")


def _csv(
    path: Path,
    closes: tuple[str, ...] = CLOSES,
    code: str = "600000",
    days: tuple[str, ...] = DAYS,
) -> Path:
    rows = "".join(
        f"{day},{code},{close},{close},{close},{close},1000\n"
        for day, close in zip(days, closes, strict=True)
    )
    path.write_text(HEADER + rows, encoding="utf-8")
    return path


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [sys.executable, "-X", "utf8", str(ROOT / "scripts" / "run_local_hypothesis.py"), *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


@pytest.mark.parametrize("template", TEMPLATES)
def test_each_template_fills_expected_statement_and_metadata(tmp_path, template):
    csv = _csv(tmp_path / "600000.csv")
    candidate = generate_hypothesis_candidate(
        csv, template=template, lookback_days=5, horizon_days=2, threshold_ticks=25
    )
    assert candidate.template == template
    assert candidate.template_label == TEMPLATE_LABELS[template]
    assert candidate.instrument == "SYN_600000"
    assert candidate.timeframe == "1d"
    assert candidate.lookback_days == 5
    assert candidate.horizon_days == 2
    assert candidate.threshold_ticks == 25
    assert candidate.candidate_id.startswith("CAND-")
    assert len(candidate.candidate_id) == 17
    assert candidate.source_digest == sha256(csv.read_bytes()).hexdigest()
    assert candidate.bar_count == 6
    assert candidate.first_day == "2021-01-04"
    assert candidate.last_day == "2021-01-11"
    assert "25 tick（0.25 元）" in candidate.statement
    assert "随后 2 个交易日" in candidate.statement
    if template == "momentum":
        assert "5 个交易日前收盘价上涨不少于" in candidate.statement
        assert candidate.statement.endswith("收益为正。")
    elif template == "reversion":
        assert "过去 5 个交易日最高收盘价回撤不少于" in candidate.statement
        assert candidate.statement.endswith("出现反弹。")
    else:
        assert "突破过去 5 个交易日最高收盘价且超出不少于" in candidate.statement
        assert candidate.statement.endswith("趋势延续。")


def test_candidate_is_deterministic_across_paths_and_sensitive_to_parameters(tmp_path):
    first = generate_hypothesis_candidate(
        _csv(tmp_path / "a.csv"), template="momentum", lookback_days=3, horizon_days=2
    )
    second = generate_hypothesis_candidate(
        _csv(tmp_path / "b.csv"), template="momentum", lookback_days=3, horizon_days=2
    )
    assert first == second
    assert candidate_digest(first) == candidate_digest(second)
    assert candidate_digest(first) != candidate_digest(
        generate_hypothesis_candidate(
            _csv(tmp_path / "c.csv"), template="momentum", lookback_days=3, horizon_days=3
        )
    )
    assert (
        first.candidate_id
        != generate_hypothesis_candidate(
            _csv(tmp_path / "d.csv"), template="reversion", lookback_days=3, horizon_days=2
        ).candidate_id
    )
    assert (
        first.candidate_id
        != generate_hypothesis_candidate(
            _csv(tmp_path / "e.csv"), template="momentum", lookback_days=4, horizon_days=2
        ).candidate_id
    )


def test_evidence_is_canonical_json_and_digest_matches(tmp_path):
    candidate = generate_hypothesis_candidate(
        _csv(tmp_path / "600000.csv"), template="range_breakout", lookback_days=4, horizon_days=3
    )
    payload = json.loads(candidate_evidence(candidate))
    assert payload["format"] == HYPOTHESIS_FORMAT
    assert payload["candidate_id"] == candidate.candidate_id
    assert payload["template"] == "range_breakout"
    assert payload["instrument"] == "SYN_600000"
    assert payload["lookback_days"] == 4
    assert payload["horizon_days"] == 3
    assert payload["threshold_ticks"] == 50
    assert payload["statement"] == candidate.statement
    assert payload["bar_count"] == 6
    assert payload["first_day"] == "2021-01-04"
    assert payload["last_day"] == "2021-01-11"
    assert candidate_evidence(candidate) == json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("ascii")
    assert candidate_digest(candidate) == sha256(candidate_evidence(candidate)).hexdigest()
    assert len(candidate_digest(candidate)) == 64
    with pytest.raises(HypothesisTemplateRejected, match="LocalHypothesisCandidate"):
        candidate_evidence("not-a-candidate")


def test_render_markdown_states_boundary_and_candidate_facts(tmp_path):
    candidate = generate_hypothesis_candidate(
        _csv(tmp_path / "600000.csv"),
        template="reversion",
        lookback_days=5,
        horizon_days=2,
        threshold_ticks=40,
    )
    text = render_hypothesis_markdown(candidate)
    assert text.startswith(f"# 本地研究假设候选：{candidate.candidate_id}\n")
    assert "不调用 AI/模型" in text
    assert "不构成预注册或人工确认" in text
    assert "`HYP-` 研究课题" in text
    assert f"- 模板：`reversion`（{TEMPLATE_LABELS['reversion']}）" in text
    assert "- 标的 / 周期：`SYN_600000` / `1d`" in text
    assert "- 生成参数：回看 5 个交易日、预测 2 个交易日、阈值 40 tick（0.40 元）" in text
    assert (
        f"- 数据来源摘要：`{candidate.source_digest}`；日线数 6；区间 2021-01-04 至 2021-01-11"
        in text
    )
    assert f"- 候选证据摘要：`{candidate_digest(candidate)}`" in text
    assert f"> {candidate.statement}" in text
    assert "不含验证结论、概率或收益保证" in text
    with pytest.raises(HypothesisTemplateRejected, match="LocalHypothesisCandidate"):
        render_hypothesis_markdown(object())


def test_generation_rejects_bad_inputs_and_short_or_multi_instrument_history(tmp_path):
    csv = _csv(tmp_path / "600000.csv")
    with pytest.raises(HypothesisTemplateRejected, match="pathlib.Path"):
        generate_hypothesis_candidate(str(csv), template="momentum")
    with pytest.raises(HypothesisTemplateRejected, match="template must be one of"):
        generate_hypothesis_candidate(csv, template="unknown")
    with pytest.raises(HypothesisTemplateRejected, match="template must be one of"):
        generate_hypothesis_candidate(csv, template=None)
    with pytest.raises(
        HypothesisTemplateRejected, match="lookback_days must be an integer in 1..250"
    ):
        generate_hypothesis_candidate(csv, lookback_days=0)
    with pytest.raises(
        HypothesisTemplateRejected, match="lookback_days must be an integer in 1..250"
    ):
        generate_hypothesis_candidate(csv, lookback_days=251)
    with pytest.raises(
        HypothesisTemplateRejected, match="lookback_days must be an integer in 1..250"
    ):
        generate_hypothesis_candidate(csv, lookback_days=True)
    with pytest.raises(
        HypothesisTemplateRejected, match="horizon_days must be an integer in 1..250"
    ):
        generate_hypothesis_candidate(csv, horizon_days=0)
    with pytest.raises(
        HypothesisTemplateRejected, match="horizon_days must be an integer in 1..250"
    ):
        generate_hypothesis_candidate(csv, horizon_days="2")
    with pytest.raises(
        HypothesisTemplateRejected, match="threshold_ticks must be an integer in 1..100000"
    ):
        generate_hypothesis_candidate(csv, threshold_ticks=0)
    with pytest.raises(
        HypothesisTemplateRejected, match="threshold_ticks must be an integer in 1..100000"
    ):
        generate_hypothesis_candidate(csv, threshold_ticks=100_001)
    with pytest.raises(HypothesisTemplateRejected, match="at least 11 daily bars are required"):
        generate_hypothesis_candidate(csv, lookback_days=10)
    with pytest.raises(HypothesisTemplateRejected, match="cannot read daily CSV"):
        generate_hypothesis_candidate(tmp_path / "missing.csv", template="momentum")

    multi = _csv(tmp_path / "multi.csv")
    multi.write_text(
        multi.read_text(encoding="utf-8") + "2021-01-12,000001,19.10,19.10,19.10,19.10,1000\n",
        encoding="utf-8",
    )
    with pytest.raises(HypothesisTemplateRejected, match="one instrument"):
        generate_hypothesis_candidate(multi, template="momentum", lookback_days=3)

    broken = tmp_path / "broken.csv"
    broken.write_text("日期,股票代码,开盘\n2021-01-04,600000,10.00\n", encoding="utf-8")
    with pytest.raises(HypothesisTemplateRejected, match="date, code, OHLC"):
        generate_hypothesis_candidate(broken, template="momentum")


def test_cli_generates_candidate_to_stdout_and_file_and_rejects_errors(tmp_path):
    csv = _csv(tmp_path / "600000.csv")
    base = [
        "--csv",
        str(csv),
        "--lookback-days",
        "3",
        "--horizon-days",
        "2",
        "--threshold-ticks",
        "25",
    ]

    stdout_run = _cli(*base, "--template", "momentum")
    assert stdout_run.returncode == 0, stdout_run.stderr
    assert "# 本地研究假设候选：CAND-" in stdout_run.stdout
    assert "## 假设陈述" in stdout_run.stdout
    assert "25 tick（0.25 元）" in stdout_run.stdout

    output = tmp_path / "out" / "candidate.md"
    file_run = _cli(*base, "--template", "range_breakout", "--output", str(output))
    assert file_run.returncode == 0, file_run.stderr
    assert "假设候选编号：CAND-" in file_run.stdout
    assert "候选证据摘要：" in file_run.stdout
    assert f"已写入：{output}" in file_run.stdout
    assert output.read_text(encoding="utf-8").startswith("# 本地研究假设候选：CAND-")

    bad_template = _cli("--csv", str(csv), "--template", "unknown")
    assert bad_template.returncode == 2

    short_history = _cli("--csv", str(csv), "--template", "momentum", "--lookback-days", "10")
    assert short_history.returncode == 2
    assert "at least 11 daily bars are required" in short_history.stderr

    bad_lookback = _cli("--csv", str(csv), "--template", "momentum", "--lookback-days", "0")
    assert bad_lookback.returncode == 2
    assert "lookback_days must be an integer in 1..250" in bad_lookback.stderr

    missing = _cli("--csv", str(tmp_path / "missing.csv"), "--template", "momentum")
    assert missing.returncode == 2
    assert "错误：" in missing.stderr

    bad_args = _cli("--csv", str(csv))
    assert bad_args.returncode == 2
