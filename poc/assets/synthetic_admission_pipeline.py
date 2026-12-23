"""Connect synthetic independent-review decision to asset lifecycle promotion."""
from datetime import datetime
from hashlib import sha256

from poc.assets.synthetic_registry import AssetSnapshot, SyntheticAssetRegistry
from poc.audit.synthetic_review import ReviewDecision, ReviewRecord
from poc.audit.synthetic_review_service import SyntheticAuditCoordinator


class AdmissionPipelineRejected(ValueError):
    """Review and asset lifecycle could not be safely bound."""


class SyntheticAdmissionPipeline:
    """A synthetic PASS binds exact review evidence; other decisions never promote."""

    def __init__(self, reviews: SyntheticAuditCoordinator, assets: SyntheticAssetRegistry):
        self._reviews = reviews
        self._assets = assets

    def review_candidate(self, *, asset_id: str, event_id: str, now: datetime, **review_args) -> tuple[ReviewRecord, AssetSnapshot]:
        asset = self._assets.get(asset_id)
        artifacts = review_args.get('artifacts')
        if artifacts is None or sha256(artifacts.code).hexdigest() != asset.code_digest:
            raise AdmissionPipelineRejected('frozen submission code does not match candidate asset')
        record = self._reviews.review(now=now, **review_args)
        if record.decision is not ReviewDecision.PASS:
            return record, self._assets.get(asset_id)
        try:
            updated = self._assets.attach_review(asset_id, record.review_id, event_id=event_id, now=now)
        except (ValueError, KeyError) as exc:
            raise AdmissionPipelineRejected("passing review could not be bound to candidate asset") from exc
        if updated.review_digest is None:
            raise AdmissionPipelineRejected("asset promotion lacks review digest")
        return record, updated
