"""Synthetic byte-boundary checks only; no filesystem, runtime, or auth side effects.

The trusted host constructs the manifest and correlates the run. A matching fence
is not proof of current RUN, and a verified batch is not permission to publish.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from hashlib import sha256
from typing import Literal

# Limits for the in-memory synthetic slice, not production policy.
_MAX_SLOTS = 8
_MAX_BLOB = 256 * 1024
_MAX_BATCH = 512 * 1024
_TASK_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_RUN_ID = re.compile(r"[0-9a-f]{32}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_Direction = Literal["input", "output"]


class ArtifactRejected(ValueError):
    """The complete batch or manifest is rejected, without echoing its contents."""


@dataclass(frozen=True, slots=True)
class SandboxRunScope:
    task_id: str
    run_id: str
    fence: int

    def __post_init__(self) -> None:
        if (
            type(self.task_id) is not str
            or not _TASK_ID.fullmatch(self.task_id)
            or type(self.run_id) is not str
            or not _RUN_ID.fullmatch(self.run_id)
            or type(self.fence) is not int
            or not 0 <= self.fence < 2**63
        ):
            raise ArtifactRejected("invalid sandbox run scope")


def _slot(name: object, direction: _Direction) -> bool:
    return type(name) is str and re.fullmatch(rf"{direction}_[a-z0-9_]{{1,32}}", name) is not None


def _size(size: object) -> bool:
    return type(size) is int and 0 <= size <= _MAX_BLOB


@dataclass(frozen=True, slots=True)
class InputSlot:
    name: str
    size: int
    sha256_hex: str

    def __post_init__(self) -> None:
        if (
            not _slot(self.name, "input")
            or not _size(self.size)
            or type(self.sha256_hex) is not str
            or not _SHA256.fullmatch(self.sha256_hex)
        ):
            raise ArtifactRejected("invalid input slot")


@dataclass(frozen=True, slots=True)
class OutputSlot:
    name: str
    max_bytes: int

    def __post_init__(self) -> None:
        if not _slot(self.name, "output") or not _size(self.max_bytes):
            raise ArtifactRejected("invalid output slot")


@dataclass(frozen=True, slots=True)
class VerifiedArtifact:
    name: str
    data: bytes
    sha256_hex: str


@dataclass(frozen=True, slots=True)
class VerifiedBatch:
    scope: SandboxRunScope
    direction: _Direction
    artifacts: tuple[VerifiedArtifact, ...]


@dataclass(frozen=True, slots=True)
class SandboxArtifactManifest:
    scope: SandboxRunScope
    inputs: tuple[InputSlot, ...]
    outputs: tuple[OutputSlot, ...]

    def __post_init__(self) -> None:
        if type(self.scope) is not SandboxRunScope:
            raise ArtifactRejected("invalid manifest scope")
        for slots, slot_type in ((self.inputs, InputSlot), (self.outputs, OutputSlot)):
            if (
                type(slots) is not tuple
                or len(slots) > _MAX_SLOTS
                or any(type(slot) is not slot_type for slot in slots)
                or len({slot.name for slot in slots}) != len(slots)
            ):
                raise ArtifactRejected("invalid or duplicate manifest slots")
        if sum(slot.size for slot in self.inputs) > _MAX_BATCH:
            raise ArtifactRejected("declared input batch exceeds ceiling")

    def _snapshot(
        self, scope: SandboxRunScope, blobs: dict[str, bytes], names: set[str]
    ) -> dict[str, bytes]:
        if type(scope) is not SandboxRunScope or scope != self.scope:
            raise ArtifactRejected("sandbox run scope mismatch")
        if type(blobs) is not dict or len(blobs) > _MAX_SLOTS:
            raise ArtifactRejected("invalid artifact batch")
        snapshot = blobs.copy()
        if (
            len(snapshot) != len(names)
            or any(type(name) is not str for name in snapshot)
            or snapshot.keys() != names
        ):
            raise ArtifactRejected("artifact slots do not match manifest")
        if any(type(blob) is not bytes or not _size(len(blob)) for blob in snapshot.values()):
            raise ArtifactRejected("invalid or oversized artifact bytes")
        if sum(map(len, snapshot.values())) > _MAX_BATCH:
            raise ArtifactRejected("artifact batch exceeds ceiling")
        return snapshot

    def verify_inputs(self, scope: SandboxRunScope, blobs: dict[str, bytes]) -> VerifiedBatch:
        snapshot = self._snapshot(scope, blobs, {slot.name for slot in self.inputs})
        artifacts = []
        for slot in sorted(self.inputs, key=lambda item: item.name):
            blob = snapshot[slot.name]
            if len(blob) != slot.size or sha256(blob).hexdigest() != slot.sha256_hex:
                raise ArtifactRejected("input does not match approved bytes")
            artifacts.append(VerifiedArtifact(slot.name, blob, slot.sha256_hex))
        return VerifiedBatch(scope, "input", tuple(artifacts))

    def verify_outputs(self, scope: SandboxRunScope, blobs: dict[str, bytes]) -> VerifiedBatch:
        snapshot = self._snapshot(scope, blobs, {slot.name for slot in self.outputs})
        if any(len(snapshot[slot.name]) > slot.max_bytes for slot in self.outputs):
            raise ArtifactRejected("output exceeds declared slot limit")
        return VerifiedBatch(
            scope,
            "output",
            tuple(
                VerifiedArtifact(name, snapshot[name], sha256(snapshot[name]).hexdigest())
                for name in sorted(snapshot)
            ),
        )
