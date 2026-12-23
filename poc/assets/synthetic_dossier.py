"""Deterministic, redacted research dossier export for synthetic strategy assets."""

from __future__ import annotations

import json
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256

from poc.assets import stock_publication
from poc.assets.synthetic_registry import AssetConflict, AssetRejected, SyntheticAssetRegistry
from poc.audit.synthetic_review import SyntheticReviewLedger
from poc.research.stock_evidence import stock_store
from poc.research.stock_evidence import timestamp as stock_timestamp
from poc.research.synthetic_r_admission import (
    AdmissionIntegrityError,
    AdmissionRejected,
    SyntheticRAdmissionAuthority,
)


class DossierRejected(ValueError):
    """The asset cannot produce a consistent synthetic research dossier."""


@dataclass(frozen=True, slots=True)
class ResearchDossier:
    asset_id: str
    payload: bytes
    digest: str
    created_at: datetime


class SyntheticDossierExporter:
    """Export only provenance digests and lifecycle metadata, never blind raw data."""

    def __init__(
        self,
        assets: SyntheticAssetRegistry,
        reviews: SyntheticReviewLedger,
        r_admissions: SyntheticRAdmissionAuthority | None = None,
    ) -> None:
        self._assets = assets
        self._reviews = reviews
        self._r_admissions = r_admissions

    def export_stock(self, *, now: datetime) -> ResearchDossier:
        if self._r_admissions is None or self._reviews is not self._r_admissions._reviews:
            raise DossierRejected("independent stock authority required")
        document = stock_publication.view(self._r_admissions, self._assets, now)
        document["exported_at"] = stock_timestamp(now)
        payload = json.dumps(document, sort_keys=True, separators=(",", ":")).encode("ascii")
        return ResearchDossier(
            document["asset"]["asset_id"], payload, sha256(payload).hexdigest(), now
        )

    def verify_stock(self, dossier: ResearchDossier, *, now: datetime) -> None:
        if type(dossier) is not ResearchDossier:
            raise DossierRejected("typed stock dossier required")
        latest = self.export_stock(now=now)
        expected = json.loads(latest.payload)
        expected["exported_at"] = stock_timestamp(dossier.created_at)
        if (
            dossier.created_at > now
            or dossier.created_at < datetime.fromisoformat(expected["asset"]["updated_at"])
            or any(
                dossier.created_at < datetime.fromisoformat(attempt["at"])
                for attempt in expected["attempts"]
            )
            or dossier.asset_id != latest.asset_id
            or dossier.payload
            != json.dumps(expected, sort_keys=True, separators=(",", ":")).encode("ascii")
            or dossier.digest != sha256(dossier.payload).hexdigest()
        ):
            raise DossierRejected("stock dossier no longer matches the current authority")

    def verify(self, dossier: ResearchDossier, *, expected_asset_id: str) -> None:
        if type(dossier) is not ResearchDossier or dossier.asset_id != expected_asset_id:
            raise DossierRejected("dossier identity mismatch")
        if sha256(dossier.payload).hexdigest() != dossier.digest:
            raise DossierRejected("dossier payload digest mismatch")
        try:
            document = json.loads(dossier.payload)
        except (TypeError, ValueError) as exc:
            raise DossierRejected("dossier payload is invalid") from exc
        if (
            document.get("schema_version") != 1
            or document.get("asset", {}).get("asset_id") != expected_asset_id
            or "no_live_trading_permission" not in document.get("limitations", [])
            or "no_blind_raw_data" not in document.get("limitations", [])
        ):
            raise DossierRejected("dossier content or safety limitations mismatch")
        canonical = json.dumps(
            document, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("ascii")
        if canonical != dossier.payload:
            raise DossierRejected("dossier payload is not canonical")
        independent_r = document.get("independent_r")
        if independent_r is not None:
            if not isinstance(independent_r, dict):
                raise DossierRejected("dossier independent R record is invalid")
            r_evidence = independent_r.get("r_evidence")
            review = document.get("asset", {}).get("review")
            if (
                independent_r.get("finding") != "PASS"
                or not isinstance(r_evidence, dict)
                or r_evidence.get("gate") != "R"
                or r_evidence.get("finding") != "PASS"
                or not isinstance(review, dict)
                or r_evidence.get("prerequisites") != review.get("evidence_digest")
                or independent_r.get("prerequisite_digest") != review.get("evidence_digest")
            ):
                raise DossierRejected("dossier independent R evidence is not bound to review")

    def verify_replay(self, dossier: ResearchDossier, *, expected_asset_id: str) -> None:
        """Re-derive the dossier from recorded ledgers and require an exact match."""
        self.verify(dossier, expected_asset_id=expected_asset_id)
        replayed = self.export(expected_asset_id, created_at=dossier.created_at)
        if replayed.payload != dossier.payload or replayed.digest != dossier.digest:
            raise DossierRejected("dossier does not match recorded asset and review evidence")

    def export(self, asset_id: str, *, created_at: datetime) -> ResearchDossier:
        if not isinstance(created_at, datetime) or created_at.utcoffset() is None:
            raise DossierRejected("timezone-aware export timestamp required")
        timestamp = created_at.astimezone(UTC)
        with closing(self._assets._connect()) as conn:
            if stock_store(conn):
                raise DossierRejected("stock dossiers require current stock authority")
        asset = self._assets.get(asset_id)
        try:
            events = self._assets.verify_events(asset_id)
        except (AssetRejected, AssetConflict) as exc:
            raise DossierRejected("asset lifecycle evidence failed integrity verification") from exc
        review = None
        if asset.review_id is not None:
            try:
                record = self._reviews.get(asset.review_id)
            except (KeyError, ValueError) as exc:
                raise DossierRejected("bound synthetic review record is unavailable") from exc
            if record.reason_code == "STOCK_TEST_AUTHORITY":
                raise DossierRejected("stock review cannot be exported outside its authority")
            review_manifest = record.manifest()
            review_digest = sha256(review_manifest).hexdigest()
            if review_digest != asset.review_digest:
                raise DossierRejected("asset review digest does not match review ledger")
            review = {
                "review_id": record.review_id,
                "decision": record.decision.value,
                "reviewer_fixture": record.reviewer_id,
                "submission_digest": record.submission_digest,
                "evidence_digest": record.evidence_digest,
                "review_digest": review_digest,
                "reason_code": record.reason_code,
                "hard_failures": list(record.hard_failures),
            }
        independent_r = None
        if self._r_admissions is not None:
            if asset.review_id is None or review is None:
                raise DossierRejected("passing independent R admission requires a review record")
            try:
                admission = self._r_admissions.pass_for_review(asset.review_id, now=timestamp)
            except (AdmissionRejected, AdmissionIntegrityError) as exc:
                raise DossierRejected(
                    "independent R admission evidence failed integrity verification"
                ) from exc
            if admission is None or admission.r_evidence is None:
                raise DossierRejected("passing independent R admission is required")
            evidence = admission.r_evidence
            independent_r = {
                "admission_id": admission.admission_id,
                "finding": admission.finding.value,
                "reason_code": admission.reason_code,
                "prerequisite_digest": admission.prerequisite_digest,
                "admission_digest": sha256(admission.manifest()).hexdigest(),
                "r_evidence": {
                    "gate": evidence.gate.value,
                    "finding": evidence.finding.value,
                    "version": evidence.version,
                    "artifact": evidence.artifact,
                    "observed_at": evidence.observed_at.isoformat(timespec="microseconds"),
                    "expires_at": evidence.expires_at.isoformat(timespec="microseconds"),
                    "prerequisites": evidence.prerequisites,
                },
            }
        document = {
            "schema_version": 1,
            "exported_at": timestamp.isoformat(timespec="microseconds"),
            "asset": {
                "asset_id": asset.asset_id,
                "candidate_digest": asset.candidate_digest,
                "code_digest": asset.code_digest,
                "state": asset.state,
                "review": review,
                "invalidation_reason": asset.invalidation_reason,
                "updated_at": asset.updated_at.astimezone(UTC).isoformat(timespec="microseconds"),
            },
            "lifecycle_events": [
                {"event_id": event_id, "event_type": event_type, "event_digest": event_digest}
                for event_id, event_type, event_digest in events
            ],
            "limitations": [
                "synthetic_fixture_only",
                "not_formal_research_qualification",
                "no_blind_raw_data",
                "no_live_trading_permission",
            ],
        }
        if self._r_admissions is not None:
            document["independent_r"] = independent_r
        payload = json.dumps(
            document, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("ascii")
        return ResearchDossier(asset_id, payload, sha256(payload).hexdigest(), timestamp)
