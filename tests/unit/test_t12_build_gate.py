"""Only temporary fixture wheels. No installer, Docker build, or network."""

import json

import pytest

from . import test_t12_wheel_precheck as sample

stage = sample.stage


def test_reviewed_hashes_required_inside_build():
    dockerfile = (sample.SOURCE / "Dockerfile").read_text("utf-8")
    assert "type=secret,id=t12_lock,required=true" in dockerfile
    assert "ARG T12_LOCK_SHA256" in dockerfile
    assert "--require-hashes" in dockerfile
    assert dockerfile.index("x02_build_gate.py") < dockerfile.index("pip install")
    assert "&&" in dockerfile and "--no-index" in dockerfile
    assert "import poc.model_gateway.x02_custody" in dockerfile


def test_materialize_hashes_from_audited_bundle(stage):
    from poc.model_gateway.x02_build_gate import locked_requirements

    pin = sample.supply(stage)
    assert sample.gate.check(pin)["result"] == "PASS"
    lock = (stage / "wheel-lock.json").read_bytes()
    text = locked_requirements(stage, lock, pin, "3.11.9", "2.36")
    assert len(text.splitlines()) == len(sample.PACKAGES)
    for name, (version, tag) in sample.PACKAGES.items():
        sha = json.loads(lock)["wheels"][f"{name}-{version}-{tag}.whl"]
        assert f"{name.lower()}=={version} --hash=sha256:{sha}" in text.lower().splitlines()


@pytest.mark.parametrize(
    "fault",
    [
        "tampered",
        "missing",
        "extra",
        "foreign",
        "badpin",
        "python",
        "glibc",
        "deps",
        "lock",
        "duplicate",
    ],
)
def test_changed_build_inputs_block_before_install(stage, fault):
    from poc.model_gateway.x02_build_gate import locked_requirements

    pin = sample.supply(stage)
    wheels = stage / "wheels"
    path = next(wheels.iterdir())
    raw = (stage / "wheel-lock.json").read_bytes()
    if fault == "tampered":
        path.write_bytes(b"replacement")
    if fault == "missing":
        path.unlink()
    if fault == "extra":
        (wheels / "other.whl").write_bytes(b"unexpected")
    if fault == "foreign":
        pin = sample.supply(stage, base="other")
        raw = (stage / "wheel-lock.json").read_bytes()
    if fault == "badpin":
        pin = ""
    if fault == "deps":
        (stage / "requirements.txt").write_text("cryptography==0.0\n")
    if fault == "duplicate":
        (stage / "requirements.txt").write_text("cryptography==50.0.2\n" * 5)
    if fault == "lock":
        raw += b"\n"
    with pytest.raises(ValueError):
        locked_requirements(
            stage,
            raw,
            pin,
            "3.11.7" if fault == "python" else "3.11.9",
            "2.34" if fault == "glibc" else "2.36",
        )
