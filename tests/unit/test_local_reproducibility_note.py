from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

import pytest

from poc.research.local_reproducibility_note import (
    REPRODUCIBILITY_FORMAT,
    ReproducibilityRejected,
    build_reproducibility_note,
    note_digest,
    note_evidence,
    render_reproducibility_markdown,
)

ROOT = Path(__file__).resolve().parents[2]


def _file(path: Path, content: bytes) -> Path:
    path.write_bytes(content)
    return path


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(ROOT / "scripts" / "run_local_reproducibility.py"),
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


def test_build_note_fingerprints_files_and_records_environment(tmp_path):
    data = _file(tmp_path / "b.csv", b"date,close\n2021-01-04,10.00\n")
    data_two = _file(tmp_path / "a.csv", b"date,close\n2021-01-04,11.00\n")
    dependency = _file(tmp_path / "uv.lock", b"version = 1\n")
    note = build_reproducibility_note(
        [data, data_two],
        [dependency],
        python_version="3.11.17",
        platform_system="Windows",
        platform_machine="AMD64",
    )
    assert [item.name for item in note.data_files] == ["a.csv", "b.csv"]
    assert note.data_files[0].sha256 == sha256(data_two.read_bytes()).hexdigest()
    assert note.data_files[0].size_bytes == len(data_two.read_bytes())
    assert note.data_files[1].sha256 == sha256(data.read_bytes()).hexdigest()
    assert [item.name for item in note.dependency_files] == ["uv.lock"]
    assert note.dependency_files[0].sha256 == sha256(dependency.read_bytes()).hexdigest()
    assert note.python_version == "3.11.17"
    assert note.platform_system == "Windows"
    assert note.platform_machine == "AMD64"


def test_default_environment_uses_current_python_and_platform(tmp_path):
    data = _file(tmp_path / "600000.csv", b"a,b\n1,2\n")
    note = build_reproducibility_note([data])
    assert note.python_version == platform.python_version()
    assert note.platform_system == platform.system()
    assert note.platform_machine == platform.machine()
    assert note.dependency_files == ()


def test_note_evidence_is_canonical_and_digest_is_sensitive(tmp_path):
    data = _file(tmp_path / "data.csv", b"one")
    dep = _file(tmp_path / "pyproject.toml", b"two")
    note = build_reproducibility_note(
        [data],
        [dep],
        python_version="3.11.17",
        platform_system="Windows",
        platform_machine="AMD64",
    )
    again = build_reproducibility_note(
        [data],
        [dep],
        python_version="3.11.17",
        platform_system="Windows",
        platform_machine="AMD64",
    )
    assert note == again
    assert note_digest(note) == note_digest(again)
    payload = json.loads(note_evidence(note))
    assert payload["format"] == REPRODUCIBILITY_FORMAT
    assert payload["data_files"] == [
        {"name": "data.csv", "sha256": sha256(b"one").hexdigest(), "size_bytes": 3}
    ]
    assert payload["dependency_files"] == [
        {"name": "pyproject.toml", "sha256": sha256(b"two").hexdigest(), "size_bytes": 3}
    ]
    assert payload["python_version"] == "3.11.17"
    assert note_evidence(note) == json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("ascii")

    changed_data = build_reproducibility_note(
        [_file(tmp_path / "changed.csv", b"one!")],
        [dep],
        python_version="3.11.17",
        platform_system="Windows",
        platform_machine="AMD64",
    )
    assert note_digest(changed_data) != note_digest(note)
    changed_env = build_reproducibility_note(
        [data],
        [dep],
        python_version="3.12.0",
        platform_system="Windows",
        platform_machine="AMD64",
    )
    assert note_digest(changed_env) != note_digest(note)
    no_dep = build_reproducibility_note(
        [data],
        python_version="3.11.17",
        platform_system="Windows",
        platform_machine="AMD64",
    )
    assert note_digest(no_dep) != note_digest(note)
    with pytest.raises(ReproducibilityRejected, match="LocalReproducibilityNote"):
        note_evidence("not-a-note")


def test_build_rejects_bad_paths_and_environment_values(tmp_path):
    data = _file(tmp_path / "data.csv", b"x")
    dep = _file(tmp_path / "dep.txt", b"y")
    with pytest.raises(ReproducibilityRejected, match="sequence of Paths"):
        build_reproducibility_note("not-paths")
    with pytest.raises(ReproducibilityRejected, match="Path items"):
        build_reproducibility_note([str(data)])
    with pytest.raises(ReproducibilityRejected, match="at least one data file"):
        build_reproducibility_note([])
    with pytest.raises(ReproducibilityRejected, match="cannot read data_paths file"):
        build_reproducibility_note([tmp_path / "missing.csv"])
    with pytest.raises(ReproducibilityRejected, match="cannot read dependency_paths file"):
        build_reproducibility_note([data], [tmp_path / "missing.lock"])

    duplicate = tmp_path / "sub"
    duplicate.mkdir()
    same_name = _file(duplicate / "data.csv", b"z")
    with pytest.raises(ReproducibilityRejected, match="duplicate file names"):
        build_reproducibility_note([data, same_name])
    same_as_dep = _file(duplicate / "data.csv", b"z")
    with pytest.raises(ReproducibilityRejected, match="unique across data and dependencies"):
        build_reproducibility_note([data], [same_as_dep])

    for value, message in [
        (123, "python_version must be a string"),
        ("  ", "python_version must not be empty"),
        ("3.11\n", "control characters"),
        ("x" * 121, "at most 120 characters"),
    ]:
        with pytest.raises(ReproducibilityRejected, match=message):
            build_reproducibility_note([data], python_version=value)
    with pytest.raises(ReproducibilityRejected, match="platform_system must be a string"):
        build_reproducibility_note([data], platform_system=123)
    with pytest.raises(ReproducibilityRejected, match="platform_machine must not be empty"):
        build_reproducibility_note([data], platform_machine="   ")


def test_render_markdown_contains_tables_environment_boundary_and_digest(tmp_path):
    data = _file(tmp_path / "data.csv", b"one")
    dep = _file(tmp_path / "uv.lock", b"two")
    note = build_reproducibility_note(
        [data],
        [dep],
        python_version="3.11.17",
        platform_system="Windows",
        platform_machine="AMD64",
    )
    text = render_reproducibility_markdown(note)
    assert text.startswith("# 本地研究复现说明（数据、依赖、环境）\n")
    assert "不构成正式交付档案或 DEL-010 正式验收" in text
    assert "## 数据文件" in text
    assert f"| `data.csv` | 3 | `{sha256(b'one').hexdigest()}` |" in text
    assert "## 依赖文件" in text
    assert f"| `uv.lock` | 3 | `{sha256(b'two').hexdigest()}` |" in text
    assert "- Python 版本：3.11.17" in text
    assert "- 操作系统：Windows" in text
    assert "- 架构：AMD64" in text
    assert "复现前核对数据与依赖文件的 SHA-256 与本说明一致" in text
    assert f"复现说明证据摘要：`{note_digest(note)}`" in text

    no_dep = build_reproducibility_note(
        [data],
        python_version="3.11.17",
        platform_system="Windows",
        platform_machine="AMD64",
    )
    assert "未提供依赖文件清单。" in render_reproducibility_markdown(no_dep)
    with pytest.raises(ReproducibilityRejected, match="LocalReproducibilityNote"):
        render_reproducibility_markdown(object())


def test_cli_renders_note_to_stdout_file_and_rejects_errors(tmp_path):
    data = _file(tmp_path / "data.csv", b"one")
    second = _file(tmp_path / "extra.csv", b"two")
    dep = _file(tmp_path / "uv.lock", b"three")

    stdout_run = _cli("--data", str(data), "--dependency", str(dep))
    assert stdout_run.returncode == 0, stdout_run.stderr
    assert "# 本地研究复现说明（数据、依赖、环境）" in stdout_run.stdout
    assert "| `data.csv` |" in stdout_run.stdout
    assert "| `uv.lock` |" in stdout_run.stdout

    output = tmp_path / "out" / "reproducibility.md"
    file_run = _cli(
        "--data",
        str(data),
        "--data",
        str(second),
        "--dependency",
        str(dep),
        "--output",
        str(output),
    )
    assert file_run.returncode == 0, file_run.stderr
    assert "复现说明证据摘要：" in file_run.stdout
    assert f"已写入：{output}" in file_run.stdout
    text = output.read_text(encoding="utf-8")
    assert text.startswith("# 本地研究复现说明（数据、依赖、环境）\n")
    assert "| `extra.csv` |" in text

    missing = _cli("--data", str(tmp_path / "missing.csv"))
    assert missing.returncode == 2
    assert "无法" not in missing.stderr
    assert "错误：" in missing.stderr

    bad_args = _cli()
    assert bad_args.returncode == 2
