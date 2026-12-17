"""Local reproducibility note listing data files, dependency files and environment.

The note records content hashes of caller-supplied local files plus the local
Python environment.  It does not install dependencies, verify licences or data
rights, and is a local mechanism slice rather than DEL-010 formal acceptance.
"""

from __future__ import annotations

import json
import platform
from collections.abc import Sequence
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

REPRODUCIBILITY_FORMAT = "aqs-local-reproducibility-note-v1"


class ReproducibilityRejected(ValueError):
    """The reproducibility note cannot be produced from the supplied files."""


@dataclass(frozen=True, slots=True)
class FileFingerprint:
    name: str
    sha256: str
    size_bytes: int


@dataclass(frozen=True, slots=True)
class LocalReproducibilityNote:
    data_files: tuple[FileFingerprint, ...]
    dependency_files: tuple[FileFingerprint, ...]
    python_version: str
    platform_system: str
    platform_machine: str


def _clean_environment(value: object, label: str) -> str:
    if not isinstance(value, str):
        raise ReproducibilityRejected(f"{label} must be a string")
    cleaned = " ".join(value.split())
    if not cleaned:
        raise ReproducibilityRejected(f"{label} must not be empty")
    if any(ord(ch) < 32 for ch in value):
        raise ReproducibilityRejected(f"{label} must not contain control characters")
    if len(cleaned) > 120:
        raise ReproducibilityRejected(f"{label} must be at most 120 characters")
    return cleaned


def _fingerprints(paths: object, label: str) -> tuple[FileFingerprint, ...]:
    if isinstance(paths, str | bytes) or not isinstance(paths, Sequence):
        raise ReproducibilityRejected(f"{label} must be a sequence of Paths")
    fingerprints: list[FileFingerprint] = []
    for path in paths:
        if not isinstance(path, Path):
            raise ReproducibilityRejected(f"{label} must contain Path items")
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise ReproducibilityRejected(f"cannot read {label} file {path.name}: {exc}") from exc
        fingerprints.append(
            FileFingerprint(
                name=path.name,
                sha256=sha256(raw).hexdigest(),
                size_bytes=len(raw),
            )
        )
    names = [item.name for item in fingerprints]
    if len(names) != len(set(names)):
        raise ReproducibilityRejected(f"{label} contain duplicate file names")
    return tuple(sorted(fingerprints, key=lambda item: item.name))


def build_reproducibility_note(
    data_paths: Sequence[Path],
    dependency_paths: Sequence[Path] = (),
    *,
    python_version: str | None = None,
    platform_system: str | None = None,
    platform_machine: str | None = None,
) -> LocalReproducibilityNote:
    """Fingerprint local data and dependency files and record environment facts."""
    data_files = _fingerprints(data_paths, "data_paths")
    if not data_files:
        raise ReproducibilityRejected("at least one data file is required")
    dependency_files = _fingerprints(dependency_paths, "dependency_paths")
    data_names = {item.name for item in data_files}
    shared = sorted(data_names & {item.name for item in dependency_files})
    if shared:
        raise ReproducibilityRejected(
            "file names must be unique across data and dependencies: " + ", ".join(shared)
        )
    environment = (
        _clean_environment(
            platform.python_version() if python_version is None else python_version,
            "python_version",
        ),
        _clean_environment(
            platform.system() if platform_system is None else platform_system,
            "platform_system",
        ),
        _clean_environment(
            platform.machine() if platform_machine is None else platform_machine,
            "platform_machine",
        ),
    )
    return LocalReproducibilityNote(
        data_files=data_files,
        dependency_files=dependency_files,
        python_version=environment[0],
        platform_system=environment[1],
        platform_machine=environment[2],
    )


def _fingerprint_payload(item: FileFingerprint) -> dict[str, object]:
    return {"name": item.name, "sha256": item.sha256, "size_bytes": item.size_bytes}


def note_evidence(note: LocalReproducibilityNote) -> bytes:
    """Canonical bytes describing the reproducibility note."""
    if not isinstance(note, LocalReproducibilityNote):
        raise ReproducibilityRejected("note must be a LocalReproducibilityNote")
    payload = {
        "format": REPRODUCIBILITY_FORMAT,
        "data_files": [_fingerprint_payload(item) for item in note.data_files],
        "dependency_files": [_fingerprint_payload(item) for item in note.dependency_files],
        "python_version": note.python_version,
        "platform_system": note.platform_system,
        "platform_machine": note.platform_machine,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "ascii"
    )


def note_digest(note: LocalReproducibilityNote) -> str:
    return sha256(note_evidence(note)).hexdigest()


def render_reproducibility_markdown(note: LocalReproducibilityNote) -> str:
    if not isinstance(note, LocalReproducibilityNote):
        raise ReproducibilityRejected("note must be a LocalReproducibilityNote")
    lines = [
        "# 本地研究复现说明（数据、依赖、环境）",
        "",
        (
            "本说明为本地复现机制切片：只对调用方提供的本地数据与依赖文件记录内容摘要与字节数，"
            "并记录当前 Python 环境信息；不安装依赖、不核验数据授权/许可，"
            "不构成正式交付档案或 DEL-010 正式验收。"
        ),
        "",
        "## 数据文件",
        "",
    ]
    if note.data_files:
        lines.extend(["| 文件 | 字节数 | SHA-256 |", "| --- | ---: | --- |"])
        lines.extend(
            f"| `{item.name}` | {item.size_bytes} | `{item.sha256}` |" for item in note.data_files
        )
    else:
        lines.append("无数据文件。")
    lines.extend(["", "## 依赖文件", ""])
    if note.dependency_files:
        lines.extend(["| 文件 | 字节数 | SHA-256 |", "| --- | ---: | --- |"])
        lines.extend(
            f"| `{item.name}` | {item.size_bytes} | `{item.sha256}` |"
            for item in note.dependency_files
        )
    else:
        lines.append("未提供依赖文件清单。")
    lines.extend(
        [
            "",
            "## 运行环境",
            "",
            f"- Python 版本：{note.python_version}",
            f"- 操作系统：{note.platform_system}",
            f"- 架构：{note.platform_machine}",
            "",
            "## 复现约定",
            "",
            "- 复现前核对数据与依赖文件的 SHA-256 与本说明一致；摘要不符时应停止并重新确认版本。",
            "- 在仓库根目录使用同一 Python 主版本环境运行本地测试与研究链，本说明不自动安装依赖。",
            "- 本地日线/合成数据仅限本地个人研究，正式数据授权与再分发仍待后续阶段。",
            "",
            f"复现说明证据摘要：`{note_digest(note)}`",
            "",
        ]
    )
    return "\n".join(lines)
