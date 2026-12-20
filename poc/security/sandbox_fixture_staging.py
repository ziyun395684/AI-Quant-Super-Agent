"""Private host staging for the fixed synthetic probe; never a workload API.

Only a trusted runner creates the parent/manifest. It must keep the tree private
and confirm the sole fixture writer has exited before collection. These checks
are not a race-free reader of a filesystem under concurrent hostile mutation.
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import mkdtemp

from poc.security.sandbox_artifacts import (
    _MAX_BATCH,
    ArtifactRejected,
    SandboxArtifactManifest,
    VerifiedBatch,
)


def _reparse(info: os.stat_result) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _directory_identity(path: Path) -> tuple[int, int]:
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or _reparse(info) or not info.st_ino:
        raise ArtifactRejected("invalid private staging directory")
    return info.st_dev, info.st_ino


def _single_regular(info: os.stat_result) -> bool:
    return stat.S_ISREG(info.st_mode) and not _reparse(info) and info.st_nlink == 1


def read_staged_file(path: Path, limit: int) -> bytes:
    """Read one bounded, trusted-host path from a private staging directory."""
    # Windows DirEntry.stat may omit link count and file identity. Check the
    # opened handle below; lstat is used here to avoid opening special files.
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or _reparse(before) or before.st_size > limit:
        raise ArtifactRejected("not a regular file within its byte budget")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb", buffering=0) as stream:
        current = os.fstat(stream.fileno())
        if not _single_regular(current) or current.st_size > limit:
            raise ArtifactRejected("opened file violates type, link count, or size budget")
        if before.st_ino and not os.path.samestat(before, current):
            raise ArtifactRejected("staging file changed before it was opened")
        chunks = bytearray()
        while len(chunks) <= limit:
            data = stream.read(min(65536, limit + 1 - len(chunks)))
            if not data:
                break
            chunks.extend(data)
        if len(chunks) > limit:
            raise ArtifactRejected("read exceeded byte budget")
        after = os.fstat(stream.fileno())
        if (
            not _single_regular(after)
            or len(chunks) != current.st_size
            or (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
            != (current.st_size, current.st_mtime_ns, current.st_ctime_ns)
        ):
            raise ArtifactRejected("staging file changed during collection")
    return bytes(chunks)


def _read_directory(directory: Path, limits: dict[str, int]) -> dict[str, bytes]:
    # A valid manifest has at most eight slots. Stop at the first invalid or
    # extra directory entry; do not materialize a potentially unbounded list.
    found: set[str] = set()
    with os.scandir(directory) as entries:
        for entry in entries:
            if entry.name not in limits or len(found) >= len(limits) or entry.name in found:
                raise ArtifactRejected("staging entries do not match approved slots")
            found.add(entry.name)
    if found != limits.keys():
        raise ArtifactRejected("staging entries do not match approved slots")
    remaining = _MAX_BATCH
    result = {}
    for name, limit in sorted(limits.items()):
        data = read_staged_file(directory / name, min(remaining, limit))
        remaining -= len(data)
        result[name] = data
    return result


@dataclass(frozen=True, slots=True)
class FixtureStaging:
    """Runner-owned paths, not paths to expose to a task or remote caller."""

    root: Path
    manifest: SandboxArtifactManifest
    _identities: tuple[tuple[int, int], ...] = field(repr=False)

    @property
    def inputs(self) -> Path:
        return self.root / "inputs"

    @property
    def outputs(self) -> Path:
        return self.root / "outputs"

    @classmethod
    def prepare(
        cls, trusted_parent: Path, manifest: SandboxArtifactManifest, inputs: dict[str, bytes]
    ) -> FixtureStaging:
        verified = manifest.verify_inputs(manifest.scope, inputs)
        _directory_identity(trusted_parent)
        root = Path(mkdtemp(prefix="fixture-", dir=trusted_parent))
        paths = (root, root / "inputs", root / "outputs")
        for child in paths[1:]:
            child.mkdir(mode=0o700)
        for artifact in verified.artifacts:
            with (paths[1] / artifact.name).open("xb") as stream:
                stream.write(artifact.data)
        return cls(root, manifest, tuple(_directory_identity(path) for path in paths))

    def collect_after_writer_exit(self) -> VerifiedBatch:
        """Internal runner post-exit step; no output publication or stop acknowledgement."""
        try:
            if tuple(map(_directory_identity, (self.root, self.inputs, self.outputs))) != (
                self._identities
            ):
                raise ArtifactRejected("private staging directories changed")
            inputs = _read_directory(self.inputs, {s.name: s.size for s in self.manifest.inputs})
            self.manifest.verify_inputs(self.manifest.scope, inputs)
            outputs = _read_directory(
                self.outputs, {s.name: s.max_bytes for s in self.manifest.outputs}
            )
            return self.manifest.verify_outputs(self.manifest.scope, outputs)
        except OSError as exc:
            raise ArtifactRejected("private staging could not be read safely") from exc
