"""End-to-end synthetic research delivery: review → asset admission → redacted dossier."""
from dataclasses import dataclass
from datetime import datetime

from poc.audit.synthetic_review import ReviewDecision, ReviewRecord
from poc.assets.synthetic_admission_pipeline import SyntheticAdmissionPipeline
from poc.assets.synthetic_dossier import ResearchDossier, SyntheticDossierExporter
from poc.assets.synthetic_registry import AssetSnapshot
from poc.research.synthetic_invalidation_bridge import SyntheticInvalidationBridge


class DeliveryRejected(ValueError):
    """The candidate cannot be delivered as a consistent synthetic research dossier."""


@dataclass(frozen=True, slots=True)
class ResearchDelivery:
    review: ReviewRecord
    asset: AssetSnapshot
    dossier: ResearchDossier | None


class SyntheticResearchDelivery:
    """One orchestration boundary for synthetic review, promotion and dossier export."""

    def __init__(self, admission: SyntheticAdmissionPipeline,
                 exporter: SyntheticDossierExporter,
                 invalidations: SyntheticInvalidationBridge | None = None) -> None:
        self._admission = admission
        self._exporter = exporter
        self._invalidations = invalidations

    def deliver(self, *, asset_id: str, event_id: str, now: datetime,
                **review_args) -> ResearchDelivery:
        review, asset = self._admission.review_candidate(
            asset_id=asset_id, event_id=event_id, now=now, **review_args
        )
        if review.decision is not ReviewDecision.PASS:
            return ResearchDelivery(review, asset, None)
        if asset.review_id != review.review_id or asset.review_digest is None:
            raise DeliveryRejected("passing review is not bound to the promoted asset")
        try:
            dossier = self._exporter.export(asset_id, created_at=now)
        except (ValueError, KeyError) as exc:
            raise DeliveryRejected("promoted asset dossier failed integrity verification") from exc
        try:
            self._exporter.verify_replay(dossier, expected_asset_id=asset_id)
        except ValueError as exc:
            raise DeliveryRejected("dossier identity, digest or safety content is invalid") from exc
        return ResearchDelivery(review, asset, dossier)

    def invalidate_asset(self, asset_id: str, reason: str, *, event_id: str,
                         at: datetime) -> int:
        if self._invalidations is None:
            raise DeliveryRejected('M10→M11 invalidation bridge is not configured')
        try:
            return self._invalidations.request_invalidation(
                asset_id, reason, event_id=event_id, at=at
            )
        except (ValueError, KeyError) as exc:
            raise DeliveryRejected('asset and linked-memory invalidation did not complete') from exc

    def link_memory(self, asset_id: str, memory_id: str, *, as_of: datetime) -> None:
        if self._invalidations is None:
            raise DeliveryRejected('M10→M11 invalidation bridge is not configured')
        try:
            self._invalidations.link(asset_id, memory_id, as_of=as_of)
        except (ValueError, KeyError) as exc:
            raise DeliveryRejected('asset-memory link is not permitted') from exc
