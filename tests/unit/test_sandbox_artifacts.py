from dataclasses import replace
from hashlib import sha256

import pytest

from poc.security.sandbox_artifacts import (
    ArtifactRejected,
    InputSlot,
    OutputSlot,
    SandboxArtifactManifest,
    SandboxRunScope,
)

SCOPE = SandboxRunScope("task-1", "a" * 32, 7)
INPUT = InputSlot("input_prices", 4, sha256(b"data").hexdigest())
OUTPUT = OutputSlot("output_stats", 10)
MANIFEST = SandboxArtifactManifest(SCOPE, (INPUT,), (OUTPUT,))


def test_inputs_and_outputs_snapshot_the_verified_bytes_in_canonical_order():
    manifest = replace(MANIFEST, outputs=(OUTPUT, OutputSlot("output_alpha", 8)))
    input_batch = manifest.verify_inputs(SCOPE, {INPUT.name: b"data"})
    outputs = {OUTPUT.name: b"123", "output_alpha": b"abc"}
    output_batch = manifest.verify_outputs(SCOPE, outputs)
    outputs["output_alpha"] = b"changed"
    assert input_batch.scope == output_batch.scope == SCOPE
    assert (input_batch.direction, output_batch.direction) == ("input", "output")
    assert input_batch.artifacts[0].sha256_hex == INPUT.sha256_hex
    assert [(item.name, item.data) for item in output_batch.artifacts] == [
        ("output_alpha", b"abc"),
        (OUTPUT.name, b"123"),
    ]
    assert output_batch.artifacts[0].sha256_hex == sha256(b"abc").hexdigest()


@pytest.mark.parametrize(
    "name", ["../x", "input_../x", "input_a/b", "input_a:b", "input_A", "输入"]
)
def test_no_path_or_noncanonical_input_slot(name):
    with pytest.raises(ArtifactRejected):
        replace(INPUT, name=name)


@pytest.mark.parametrize(
    "changes",
    [{"task_id": "task-2"}, {"run_id": "b" * 32}, {"fence": 6}, {"fence": 8}],
)
def test_cross_task_run_and_fence_rejected_for_import_and_export(changes):
    outside = replace(SCOPE, **changes)
    for verifier, blobs in (
        (MANIFEST.verify_inputs, {INPUT.name: b"data"}),
        (MANIFEST.verify_outputs, {OUTPUT.name: b"123"}),
    ):
        with pytest.raises(ArtifactRejected, match="scope mismatch"):
            verifier(outside, blobs)


@pytest.mark.parametrize(
    "blobs",
    [{INPUT.name: b"DATA"}, {INPUT.name: b"data!"}, {}, {INPUT.name: b"data", "input_extra": b"x"}],
)
def test_tampered_missing_or_extra_inputs_rejected(blobs):
    with pytest.raises(ArtifactRejected):
        MANIFEST.verify_inputs(SCOPE, blobs)


@pytest.mark.parametrize(
    "blobs",
    [
        {},
        {OUTPUT.name: b"valid", "output_other": b"extra"},
        {"output_stats/../outside": b"payload"},
        {OUTPUT.name: b"x" * 11},
        {OUTPUT.name: bytearray(b"mutable")},
        {OUTPUT.name: "not-bytes"},
    ],
)
def test_missing_extra_path_oversized_or_mutable_outputs_rejected(blobs):
    with pytest.raises(ArtifactRejected):
        MANIFEST.verify_outputs(SCOPE, blobs)


def test_per_batch_cap_and_per_blob_cap():
    big = b"a" * (256 * 1024)
    names = ("output_a", "output_b", "output_c")
    manifest = replace(MANIFEST, outputs=tuple(OutputSlot(name, len(big)) for name in names))
    with pytest.raises(ArtifactRejected, match="batch exceeds ceiling"):
        manifest.verify_outputs(SCOPE, dict.fromkeys(names, big))
    with pytest.raises(ArtifactRejected, match="invalid or oversized"):
        manifest.verify_outputs(SCOPE, {names[0]: big + b"x", names[1]: b"", names[2]: b""})
    with pytest.raises(ArtifactRejected, match="declared input batch"):
        replace(
            MANIFEST,
            inputs=tuple(replace(INPUT, name=f"input_{i}", size=len(big)) for i in range(3)),
        )


def test_manifest_requires_typed_unique_immutable_rules():
    for invalid in (
        (OUTPUT, OUTPUT),
        [OUTPUT],
        (INPUT,),
        tuple(OutputSlot(f"output_{i}", 1) for i in range(9)),
    ):
        with pytest.raises(ArtifactRejected, match="invalid or duplicate"):
            replace(MANIFEST, outputs=invalid)
    with pytest.raises(ArtifactRejected):
        replace(SCOPE, fence=True)
    with pytest.raises(ArtifactRejected):
        replace(OUTPUT, max_bytes=True)
    with pytest.raises(ArtifactRejected):
        replace(INPUT, sha256_hex="A" * 64)
