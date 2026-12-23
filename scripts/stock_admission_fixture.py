"""Reproducible section 7.3 test attestations. No market, blind window or external input."""

import argparse
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from poc.assets.synthetic_admission_pipeline import SyntheticAdmissionPipeline
from poc.research.stock_evidence import (
    ISSUERS,
    PART,
    REFERENCES,
    SCOPE,
    StockBundle,
    StockManifest,
    StockReceipt,
    digest,
)
from poc.research.synthetic_admission import Gate, prerequisite_digest
from poc.research.synthetic_r_admission import SyntheticRAdmissionAuthority

ISSUED = datetime(2026, 1, 2, tzinfo=UTC)
REVIEW = ISSUED + timedelta(days=1)
CHECK = REVIEW + timedelta(hours=1)
EXPIRES = REVIEW + timedelta(days=1)


def bundle(asset_id="SYNTH-TEST-STOCK"):
    """Fixed test values describe structural evidence, not measured performance."""

    def ref(name):
        return digest(["STOCK_FIXTURE_V1", asset_id, name])

    version = StockManifest(
        asset_id,
        ref("protocol"),
        ref("code"),
        ref("parameters"),
        ref("rules"),
        ref("fees"),
        ref("engine"),
        ref("policy"),
        ref("audit_version"),
        tuple(ref(p) for p in ("train", "validation", "outer", "opaque_test_reference")),
        (2, 10, 100),
    )
    measurements = {
        Gate.G3: {"trades": 2, "net_bps": 12, "drawdown_bps": 80, "fee_ticks": 8},
        Gate.G4: {"folds": 3, "independent_samples": 2},
        Gate.G5: {"failed_checks": 0, "open_risks": 0},
        Gate.G6: {"exposures": 1},
        Gate.G7_A: {"unmatched": 0},
        Gate.R: {"vetoes": 0},
    }
    receipts = []
    for gate in Gate:
        facts = {k: ref(k) for k in REFERENCES[gate]}
        if gate == Gate.R:
            facts["coverage"] = prerequisite_digest(tuple(r.evidence() for r in receipts))
        facts.update(measurements.get(gate, {}))
        receipts.append(
            StockReceipt(
                gate,
                version.digest,
                version.digest if gate == Gate.R else version.snapshots[PART[gate]],
                ISSUERS[gate],
                SCOPE,
                REVIEW if gate == Gate.R else ISSUED,
                EXPIRES,
                ref("revocation-" + gate.value),
                tuple(sorted(facts.items())),
            )
        )
    return StockBundle(version, tuple(receipts))


def demonstrate(root):
    root.mkdir(parents=True, exist_ok=False)
    original = bundle()
    for name, request in (
        (
            "failed",
            replace(original, manifest=replace(original.manifest, fees=digest("different"))),
        ),
        (
            "candidate",
            replace(original, receipts=tuple(r for r in original.receipts if r.gate != Gate.G6)),
        ),
        ("complete", original),
    ):
        db = root / (name + ".db")
        SyntheticRAdmissionAuthority.provision_stock(db, original)
        pipeline = SyntheticAdmissionPipeline.open_stock(db)
        admission = pipeline.publish_stock(request, admission_id="RADM-" + name.upper(), now=CHECK)
        dossier = pipeline.stock_dossier(now=CHECK)
        SyntheticAdmissionPipeline.open_stock(db).verify_stock(dossier, now=CHECK)
        with (root / (name + ".json")).open("xb") as f:
            f.write(dossier.payload)
        print(name, admission.reason_code, json.loads(dossier.payload)["status"], dossier.digest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    demonstrate(parser.parse_args().output)
