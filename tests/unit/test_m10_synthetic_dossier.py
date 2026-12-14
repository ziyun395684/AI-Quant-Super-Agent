import json
from datetime import UTC, datetime
from hashlib import sha256

import pytest

from poc.assets.synthetic_dossier import DossierRejected, SyntheticDossierExporter
from poc.assets.synthetic_registry import SyntheticAssetRegistry
from poc.audit.synthetic_review import ReviewDecision, ReviewRecord, SyntheticReviewLedger

NOW = datetime(2026, 12, 13, tzinfo=UTC)
D1 = sha256(b"candidate").hexdigest()
D2 = sha256(b"code").hexdigest()
D3 = sha256(b"submission").hexdigest()
D4 = sha256(b"evidence").hexdigest()


def setup(tmp_path):
    db = tmp_path / "dossier.sqlite"
    reviews = SyntheticReviewLedger(db)
    assets = SyntheticAssetRegistry(db, reviews)
    exporter = SyntheticDossierExporter(assets, reviews)
    return assets, reviews, exporter


def test_candidate_dossier_is_deterministic_and_redacted(tmp_path):
    assets, _, exporter = setup(tmp_path)
    assets.register("SYNTH-ASSET", D1, D2, event_id="SYNTH-REG", now=NOW)
    first = exporter.export("SYNTH-ASSET", created_at=NOW)
    second = exporter.export("SYNTH-ASSET", created_at=NOW)
    assert first == second
    document = json.loads(first.payload)
    assert document["asset"]["candidate_digest"] == D1
    assert "blind_raw_data" not in document
    assert "code" not in document
    assert first.digest == sha256(first.payload).hexdigest()


def test_reviewed_dossier_binds_exact_review_record(tmp_path):
    assets, reviews, exporter = setup(tmp_path)
    record = ReviewRecord(
        review_id="SYNTH-REVIEW",
        candidate_id="SYNTH-CANDIDATE",
        reviewer_id="SYNTH-REVIEWER",
        submission_digest=D3,
        evidence_digest=D4,
        decision=ReviewDecision.PASS,
        hard_failures=(),
        reason_code="GATES_PASS",
        created_at=NOW,
    )
    reviews.append(record)
    assets.register("SYNTH-ASSET", D1, D2, event_id="SYNTH-REG", now=NOW)
    assets.attach_review("SYNTH-ASSET", "SYNTH-REVIEW", event_id="SYNTH-REVIEW-EVENT", now=NOW)
    dossier = exporter.export("SYNTH-ASSET", created_at=NOW)
    document = json.loads(dossier.payload)
    assert document["asset"]["review"]["review_digest"] == sha256(record.manifest()).hexdigest()
    assert document["limitations"]


def test_invalidated_asset_dossier_preserves_invalidation_reason(tmp_path):
    assets, _, exporter = setup(tmp_path)
    assets.register("SYNTH-ASSET", D1, D2, event_id="SYNTH-REG", now=NOW)
    assets.invalidate("SYNTH-ASSET", "SOURCE_INVALIDATED", event_id="SYNTH-INVALID", now=NOW)
    document = json.loads(exporter.export("SYNTH-ASSET", created_at=NOW).payload)
    assert document["asset"]["state"] == "INVALIDATED"
    assert document["asset"]["invalidation_reason"] == "SOURCE_INVALIDATED"


def test_missing_or_tampered_bound_review_is_rejected(tmp_path):
    import sqlite3

    assets, reviews, exporter = setup(tmp_path)
    assets.register("SYNTH-ASSET", D1, D2, event_id="SYNTH-REG", now=NOW)
    reviews.append(
        ReviewRecord(
            review_id="SYNTH-REVIEW",
            candidate_id="SYNTH-CANDIDATE",
            reviewer_id="SYNTH-REVIEWER",
            submission_digest=D3,
            evidence_digest=D4,
            decision=ReviewDecision.PASS,
            hard_failures=(),
            reason_code="GATES_PASS",
            created_at=NOW,
        )
    )
    assets.attach_review("SYNTH-ASSET", "SYNTH-REVIEW", event_id="SYNTH-REVIEW-EVENT", now=NOW)
    with sqlite3.connect(tmp_path / "dossier.sqlite") as conn:
        conn.execute(
            "UPDATE synthetic_assets SET review_digest=? WHERE asset_id=?",
            (sha256(b"tampered").hexdigest(), "SYNTH-ASSET"),
        )
    with pytest.raises(DossierRejected, match="digest|lifecycle evidence"):
        exporter.export("SYNTH-ASSET", created_at=NOW)


def test_tampered_lifecycle_event_is_rejected(tmp_path):
    import sqlite3

    assets, _, exporter = setup(tmp_path)
    assets.register("SYNTH-ASSET", D1, D2, event_id="SYNTH-REG", now=NOW)
    with sqlite3.connect(tmp_path / "dossier.sqlite") as conn:
        conn.execute(
            "UPDATE synthetic_asset_events SET payload=? WHERE event_id=?", (b"{}", "SYNTH-REG")
        )
    with pytest.raises(DossierRejected, match="lifecycle evidence"):
        exporter.export("SYNTH-ASSET", created_at=NOW)


def test_missing_lifecycle_event_is_rejected(tmp_path):
    import sqlite3

    assets, _, exporter = setup(tmp_path)
    assets.register("SYNTH-ASSET", D1, D2, event_id="SYNTH-REG", now=NOW)
    with sqlite3.connect(tmp_path / "dossier.sqlite") as conn:
        conn.execute("DELETE FROM synthetic_asset_events WHERE event_id=?", ("SYNTH-REG",))
    with pytest.raises(DossierRejected, match="lifecycle evidence"):
        exporter.export("SYNTH-ASSET", created_at=NOW)


def test_dossier_verifier_rejects_payload_digest_identity_and_safety_tampering(tmp_path):
    from dataclasses import replace

    assets, _, exporter = setup(tmp_path)
    assets.register("SYNTH-ASSET", D1, D2, event_id="SYNTH-REG", now=NOW)
    dossier = exporter.export("SYNTH-ASSET", created_at=NOW)
    exporter.verify(dossier, expected_asset_id="SYNTH-ASSET")
    with pytest.raises(DossierRejected, match="digest"):
        exporter.verify(
            replace(dossier, payload=dossier.payload + b" "), expected_asset_id="SYNTH-ASSET"
        )
    with pytest.raises(DossierRejected, match="identity"):
        exporter.verify(dossier, expected_asset_id="SYNTH-OTHER")
    document = json.loads(dossier.payload)
    document["limitations"].remove("no_live_trading_permission")
    payload = json.dumps(document, sort_keys=True, separators=(",", ":")).encode("ascii")
    forged = replace(dossier, payload=payload, digest=sha256(payload).hexdigest())
    with pytest.raises(DossierRejected, match="safety"):
        exporter.verify(forged, expected_asset_id="SYNTH-ASSET")


def test_dossier_replay_accepts_export_and_rejects_rehashed_forgery(tmp_path):
    from dataclasses import replace

    assets, _, exporter = setup(tmp_path)
    assets.register("SYNTH-ASSET", D1, D2, event_id="SYNTH-REG", now=NOW)
    dossier = exporter.export("SYNTH-ASSET", created_at=NOW)
    exporter.verify_replay(dossier, expected_asset_id="SYNTH-ASSET")

    document = json.loads(dossier.payload)
    document["asset"]["state"] = "PROMOTED"
    payload = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "ascii"
    )
    forged = replace(dossier, payload=payload, digest=sha256(payload).hexdigest())
    exporter.verify(forged, expected_asset_id="SYNTH-ASSET")
    with pytest.raises(DossierRejected, match="recorded asset and review evidence"):
        exporter.verify_replay(forged, expected_asset_id="SYNTH-ASSET")


def test_dossier_replay_rejects_a_dossier_made_stale_by_invalidation(tmp_path):
    assets, _, exporter = setup(tmp_path)
    assets.register("SYNTH-ASSET", D1, D2, event_id="SYNTH-REG", now=NOW)
    dossier = exporter.export("SYNTH-ASSET", created_at=NOW)
    assets.invalidate("SYNTH-ASSET", "SOURCE_INVALIDATED", event_id="SYNTH-INVALID", now=NOW)
    with pytest.raises(DossierRejected, match="recorded asset and review evidence"):
        exporter.verify_replay(dossier, expected_asset_id="SYNTH-ASSET")
