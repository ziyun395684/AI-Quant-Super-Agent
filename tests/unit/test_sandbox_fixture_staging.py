from __future__ import annotations

import os
import subprocess
from hashlib import sha256
from pathlib import Path

import pytest

from poc.security import sandbox_fixture_staging as staging
from poc.security.sandbox_artifacts import (
    ArtifactRejected,
    InputSlot,
    OutputSlot,
    SandboxArtifactManifest,
    SandboxRunScope,
)

SOURCE = b"approved synthetic input\n"
DEFAULT_OUTPUTS = (OutputSlot("output_result", 8),)


def _prepare(parent: Path, *, run="1", limits=DEFAULT_OUTPUTS):
    return staging.FixtureStaging.prepare(
        parent,
        SandboxArtifactManifest(
            SandboxRunScope("synthetic-fixture", run * 32, 0),
            (InputSlot("input_sample", len(SOURCE), sha256(SOURCE).hexdigest()),),
            limits,
        ),
        {"input_sample": SOURCE},
    )


def test_disjoint_runs_and_snapshot(tmp_path):
    first, sibling = _prepare(tmp_path), _prepare(tmp_path, run="2")
    assert first.inputs != sibling.inputs and first.outputs != sibling.outputs
    (first.outputs / "output_result").write_bytes(b"ok")
    (sibling.outputs / "output_result").write_bytes(b"sibling")
    batch = first.collect_after_writer_exit()
    assert batch.scope == first.manifest.scope
    assert [(a.name, a.data) for a in batch.artifacts] == [("output_result", b"ok")]
    assert (sibling.outputs / "output_result").read_bytes() == b"sibling"


@pytest.mark.parametrize("kind", ["missing", "extra", "large", "dir", "hardlink", "tampered"])
def test_collect_rejects_entire_batch(tmp_path, kind):
    run = _prepare(tmp_path)
    result = run.outputs / "output_result"
    if kind == "extra":
        result.write_bytes(b"ok")
        for i in range(40):
            (run.outputs / f"output_extra_{i}").touch()
    elif kind == "large":
        result.write_bytes(b"123456789")
    elif kind == "dir":
        result.mkdir()
    elif kind == "hardlink":
        private = tmp_path / "unapproved"
        private.write_bytes(b"private")
        os.link(private, result)
    elif kind == "tampered":
        result.write_bytes(b"ok")
        (run.inputs / "input_sample").write_bytes(b"?" * len(SOURCE))
    with pytest.raises(ArtifactRejected):
        run.collect_after_writer_exit()


def test_rejects_file_symlink_or_windows_junction(tmp_path):
    run = _prepare(tmp_path)
    private = tmp_path / "sentinel"
    private.mkdir()
    (private / "marker").write_bytes(b"not exposed")
    result = run.outputs / "output_result"
    if os.name == "nt":
        subprocess.run(
            ["cmd.exe", "/d", "/c", "mklink", "/J", str(result), str(private)],
            check=True,
            capture_output=True,
            timeout=10,
        )
    else:
        result.symlink_to(private / "marker")
    with pytest.raises(ArtifactRejected):
        run.collect_after_writer_exit()
    assert (private / "marker").read_bytes() == b"not exposed"
    if os.name == "nt":
        result.rmdir()  # Junction entry only; pytest need not traverse it.


def test_rejects_replaced_output_directory(tmp_path):
    run = _prepare(tmp_path)
    run.outputs.rename(run.root / "moved")
    run.outputs.mkdir()
    (run.outputs / "output_result").write_bytes(b"ok")
    with pytest.raises(ArtifactRejected, match="directories changed"):
        run.collect_after_writer_exit()


def test_enforces_real_aggregate_byte_limit(tmp_path):
    slots = tuple(OutputSlot(f"output_{i}", 256 * 1024) for i in range(3))
    run = _prepare(tmp_path, limits=slots)
    for s in slots[:2]:
        (run.outputs / s.name).write_bytes(b"a" * s.max_bytes)
    last = run.outputs / slots[2].name
    last.touch()
    assert sum(len(a.data) for a in run.collect_after_writer_exit().artifacts) == 512 * 1024
    last.write_bytes(b"x")
    with pytest.raises(ArtifactRejected, match="byte budget"):
        run.collect_after_writer_exit()


def test_enumeration_stops_at_first_unapproved_entry(monkeypatch, tmp_path):
    class Entries:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def __iter__(self):
            yield type("Entry", (), {"name": "output_result"})()
            yield type("Entry", (), {"name": "output_extra"})()
            pytest.fail("directory enumeration exceeded declared count plus one")

    monkeypatch.setattr(staging.os, "scandir", lambda _: Entries())
    with pytest.raises(ArtifactRejected, match="approved slots"):
        staging._read_directory(tmp_path, {"output_result": 8})


def test_file_growth_is_caught_by_actual_bounded_read(tmp_path, monkeypatch):
    path = tmp_path / "output_result"
    path.write_bytes(b"ok")
    fstat = os.fstat

    def append_after_initial_stat(fd):
        snapshot = fstat(fd)
        with path.open("ab") as stream:
            stream.write(b"x" * 128)
        return snapshot

    monkeypatch.setattr(staging.os, "fstat", append_after_initial_stat)
    with pytest.raises(ArtifactRejected, match="read exceeded byte budget"):
        staging._read_slot(tmp_path, path.name, 8)
    assert path.stat().st_size == 130
