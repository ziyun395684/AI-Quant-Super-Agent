"""End-to-end synthetic research delivery: review → asset admission → redacted dossier."""
from dataclasses import dataclass
from datetime import datetime

from poc.audit.synthetic_review import ReviewDecision, ReviewRecord
from poc.assets.synthetic_admission_pipeline import SyntheticAdmissionPipeline
from poc.assets.synthetic_dossier import ResearchDossier, SyntheticDossierExporter
from poc.assets.synthetic_registry import AssetSnapshot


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
                 exporter: SyntheticDossierExporter) -> None:
        self._admission = admission
        self._exporter = exporter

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
        if dossier.asset_id != asset_id or not dossier.digest:
            raise DeliveryRejected("dossier identity or digest is invalid")
        return ResearchDelivery(review, asset, dossier)
