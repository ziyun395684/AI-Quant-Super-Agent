"""Connect synthetic independent-review decision to asset lifecycle promotion."""

from datetime import datetime
from hashlib import sha256

from poc.assets import stock_publication
from poc.assets.synthetic_dossier import SyntheticDossierExporter
from poc.assets.synthetic_registry import AssetSnapshot, SyntheticAssetRegistry
from poc.audit.synthetic_review import ReviewDecision, ReviewRecord
from poc.audit.synthetic_review_service import SyntheticAuditCoordinator
from poc.research.stock_evidence import SCOPE
from poc.research.synthetic_r_admission import AdmissionRejected, SyntheticRAdmissionAuthority


class AdmissionPipelineRejected(ValueError):
    """Review and asset lifecycle could not be safely bound."""


class SyntheticAdmissionPipeline:
    """A synthetic PASS binds exact review evidence; other decisions never promote."""

    def __init__(
        self,
        reviews: SyntheticAuditCoordinator | SyntheticRAdmissionAuthority,
        assets: SyntheticAssetRegistry,
    ):
        self._reviews = reviews
        self._assets = assets

    @classmethod
    def open_futures(cls, database, protocol_id, panel):
        """Reopen the local synthetic delivery evidence store."""
        from poc.assets.futures_publication import FuturesLab

        return FuturesLab(database, protocol_id, panel)

    @classmethod
    def open_stock(cls, database):
        return cls(*stock_publication.open_stock(database))

    @classmethod
    def capture_stock(cls, database, service, mission_id, *, now):
        stock_publication.capture(database, service, mission_id, now)
        return cls.open_stock(database)

    def _stock_authority(self):
        if type(self._reviews) is not SyntheticRAdmissionAuthority:
            raise AdmissionRejected("stock publication needs an isolated authority")
        return self._reviews

    def publish_stock(self, bundle, *, admission_id, now, target=SCOPE):
        return stock_publication.publish(
            self._stock_authority(), self._assets, bundle, admission_id, now, target
        )

    def revoke_stock(self, key, *, now):
        stock_publication.revoke(self._stock_authority(), self._assets, key, now)

    def _stock_exporter(self):
        authority = self._stock_authority()
        return SyntheticDossierExporter(self._assets, authority._reviews, authority)

    def stock_dossier(self, *, now):
        return self._stock_exporter().export_stock(now=now)

    def verify_stock(self, dossier, *, now):
        self._stock_exporter().verify_stock(dossier, now=now)

    def review_candidate(
        self, *, asset_id: str, event_id: str, now: datetime, **review_args
    ) -> tuple[ReviewRecord, AssetSnapshot]:
        if isinstance(self._reviews, SyntheticRAdmissionAuthority):
            raise AdmissionPipelineRejected("sealed stock scope requires publish_stock")
        asset = self._assets.get(asset_id)
        artifacts = review_args.get("artifacts")
        if artifacts is None or sha256(artifacts.code).hexdigest() != asset.code_digest:
            raise AdmissionPipelineRejected("frozen submission code does not match candidate asset")
        record = self._reviews.review(now=now, **review_args)
        if record.decision is not ReviewDecision.PASS:
            return record, self._assets.get(asset_id)
        try:
            updated = self._assets.attach_review(
                asset_id, record.review_id, event_id=event_id, now=now
            )
        except (ValueError, KeyError) as exc:
            raise AdmissionPipelineRejected(
                "passing review could not be bound to candidate asset"
            ) from exc
        if updated.review_digest is None:
            raise AdmissionPipelineRejected("asset promotion lacks review digest")
        return record, updated
