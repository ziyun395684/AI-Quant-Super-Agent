"""Atomic TEST-only publication on a private stock registry, never a formal R writer."""

import json
import os
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import asdict, replace
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from poc.assets.synthetic_registry import AssetState, SyntheticAssetRegistry
from poc.audit.synthetic_review import ReviewDecision, ReviewRecord, SyntheticReviewLedger
from poc.research.lab_strategy import encode
from poc.research.stock_evidence import SCOPE, StockBundle, digest, stock_store, timestamp
from poc.research.synthetic_admission import (
    Finding,
    Gate,
    check_research_evidence,
    prerequisite_digest,
)
from poc.research.synthetic_r_admission import (
    AdmissionIntegrityError,
    AdmissionRejected,
    RAdmissionRecord,
    SyntheticRAdmissionAuthority,
)


def _offline():
    if (
        os.getenv("LAB_OFFLINE", "1") != "1"
        or os.getenv("AQS_PROFILE", "LAB_OFFLINE") != "LAB_OFFLINE"
    ):
        raise AdmissionRejected("stock fixture requires offline DEV")


def _path(database):
    _offline()
    path = Path(database)
    if (
        str(path).startswith(("//", "\\\\"))
        or path.is_symlink()
        or path.absolute() != path.resolve()
    ):
        raise AdmissionRejected("private local stock store required")
    return path.resolve()


def _review(bundle):
    approval = next(r for r in bundle.receipts if r.gate is Gate.R)
    return ReviewRecord(
        bundle.review_id,
        bundle.manifest.asset_id,
        approval.issuer,
        bundle.manifest.digest,
        prerequisite_digest(bundle.prerequisites),
        ReviewDecision.PASS,
        (),
        "STOCK_TEST_AUTHORITY",
        approval.issued_at,
    )


def provision(database, bundle):
    """An isolated fixture issuer can only provision a new store, never add to one."""
    if type(bundle) is not StockBundle:
        raise AdmissionRejected("typed synthetic stock bundle required")
    approval = bundle.validate(max(r.issued_at for r in bundle.receipts))
    source = {"kind": "TEST_AUTHORITY", "bundle": bundle.document()}
    _create(
        database,
        source,
        bundle.manifest.asset_id,
        bundle.manifest.digest,
        bundle.manifest.code,
        approval.issued_at,
        _review(bundle),
    )


def capture(database, service, mission, now):
    """Import a verified T26 projection without fabricating simulated G6 or R receipts."""
    from poc.research.mission_service import MissionService

    _offline()
    if type(service) is not MissionService:
        raise AdmissionRejected("stock mission service required")
    report = service.stock_report(mission)
    row = report["rounds"][-1]
    if (
        report["scope"] != "LAB_OFFLINE"
        or report["assets_admitted"]
        or row["g6"] != "NOT_RUN"
        or row["admission"] != "INELIGIBLE"
    ):
        raise AdmissionRejected("only unqualified offline candidates can be captured")
    archive = row["archive_digest"]
    source = {
        "kind": "T26",
        "archive": archive,
        "g6": row["g6"],
        "mission": digest(mission),
        "projection": digest(row),
        "status": row["status"],
        "protocol": digest(row["candidate"]["protocol_id"]),
        "strategy": row["candidate"]["strategy_digest"],
        "code": row["candidate"]["code_digest"],
        "reason": row["decision"]["reason"],
    }
    _create(
        database,
        source,
        "SYNTH-ARCHIVE-" + archive[:32].upper(),
        digest(source),
        source["code"],
        now,
        None,
    )


def _create(database, source, asset_id, version, code, now, review):
    path = _path(database)
    now = datetime.fromisoformat(timestamp(now))
    with path.open("xb"):
        pass
    # Seal the name before initializing any journals. Interrupted stores
    # without a completed scope must never be treated as legacy databases.
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA application_id=0x41515333")
    reviews = SyntheticReviewLedger(path)
    assets = SyntheticAssetRegistry(path, reviews)
    SyntheticRAdmissionAuthority(path, reviews)
    if review:
        reviews.append(review)
    body = encode({"scope": SCOPE, "asset": asset_id, "source": source})
    with reviews.research_transaction(str(path)) as conn:
        assets._register_locked(conn, asset_id, version, code, "SYNTH-REGISTER", now)
        conn.execute("""CREATE TABLE stock_test_scope(
            id INTEGER PRIMARY KEY CHECK(id=1), body BLOB NOT NULL, checksum TEXT NOT NULL)""")
        conn.execute("INSERT INTO stock_test_scope VALUES(1,?,?)", (body, sha256(body).hexdigest()))


def open_stock(database):
    path = _path(database)
    if not path.is_file() or path.stat().st_nlink != 1:
        raise AdmissionRejected("unavailable private stock database")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        if not stock_store(conn):
            raise AdmissionRejected("not a synthetic stock authority")
        _scope(conn)
    reviews = SyntheticReviewLedger(path)
    return SyntheticRAdmissionAuthority(path, reviews), SyntheticAssetRegistry(path, reviews)


def _scope(conn):
    row = conn.execute("SELECT body,checksum FROM stock_test_scope WHERE id=1").fetchone()
    if not row or sha256(row[0]).hexdigest() != row[1]:
        raise AdmissionIntegrityError("stock authority scope changed")
    scope = json.loads(row[0])
    if scope["scope"] != SCOPE or encode(scope) != row[0]:
        raise AdmissionIntegrityError("invalid test scope")
    return scope


def _decision(authority, bundle, admission_id, now):
    record = authority._decision(
        admission_id, bundle.review_id, bundle.manifest.digest, bundle.prerequisites, now
    )
    if record.finding is not Finding.PASS:
        raise AdmissionRejected(record.reason_code)
    end = min(r.expires_at for r in bundle.receipts)
    approval = replace(record.r_evidence, expires_at=end)
    check_research_evidence(bundle.manifest.digest, (*bundle.prerequisites, approval), now=now)
    return replace(record, r_evidence=approval, stock_request=digest(bundle.document()))


@contextmanager
def _locked(authority, assets, now):
    """Hold M08 veto, R journal and asset authority until the complete transition commits."""
    now = datetime.fromisoformat(timestamp(now))
    path = _path(assets._database)
    if (
        not path.is_file()
        or path.stat().st_nlink != 1
        or str(path) != authority._database
        or str(path) != authority._reviews._database
        or assets._reviews is not authority._reviews
    ):
        raise AdmissionRejected("inconsistent stock authority")
    with authority._reviews.research_transaction(str(path)) as conn:
        if not stock_store(conn):
            raise AdmissionRejected("isolated test issuer required")
        scope = _scope(conn)
        asset = assets.get(scope["asset"])
        assets.verify_events(asset.asset_id)
        if now < asset.updated_at:
            raise AdmissionRejected("backdated stock operation")
        source = scope["source"]
        bundle = None
        if source["kind"] == "TEST_AUTHORITY":
            bundle = StockBundle.decode(source["bundle"])
            m = bundle.manifest
            review = authority._reviews.get(bundle.review_id)
            bundle.validate(review.created_at)
            if (
                asset.asset_id != m.asset_id
                or asset.candidate_digest != m.digest
                or asset.code_digest != m.code
                or review != _review(bundle)
            ):
                raise AdmissionIntegrityError("stock evidence or review substituted")
            if asset.state != AssetState.INVALIDATED and authority._reviews.has_veto(review):
                raise AdmissionIntegrityError("stock veto not propagated")
        elif (
            source["kind"] != "T26"
            or source["g6"] != "NOT_RUN"
            or digest(source) != asset.candidate_digest
            or source["code"] != asset.code_digest
        ):
            raise AdmissionIntegrityError("unverified candidate")
        authority._verify_conn(conn)
        rows = conn.execute("SELECT manifest FROM synthetic_r_admissions ORDER BY rowid")
        history = {}
        active = None
        for (raw,) in rows:
            record = authority._decode(json.loads(raw))
            key = record.stock_request
            if not key:
                raise AdmissionIntegrityError("stock request missing from R journal")
            if (
                not bundle
                or record.review_id != bundle.review_id
                or record.manifest() != raw
                or record.version != asset.candidate_digest
            ):
                raise AdmissionIntegrityError("different candidate in R journal")
            if record.created_at > now:
                raise AdmissionRejected("backdated stock operation")
            history[record.admission_id] = (record, key)
            if record.finding is Finding.PASS:
                if active or key != digest(bundle.document()):
                    raise AdmissionIntegrityError("conflicting R admission")
                active = record
        if active:
            if (
                asset.state not in (AssetState.REVIEWED, AssetState.INVALIDATED)
                or asset.review_id != bundle.review_id
                or asset.review_digest != sha256(review.manifest()).hexdigest()
            ):
                raise AdmissionIntegrityError("missing stock asset binding")
            if (
                asset.state == AssetState.REVIEWED
                and _decision(authority, bundle, active.admission_id, active.created_at) != active
            ):
                raise AdmissionIntegrityError("independent R replay mismatch")
        elif asset.review_id or asset.state not in (AssetState.CANDIDATE, AssetState.INVALIDATED):
            raise AdmissionIntegrityError("unapproved stock promotion")
        yield conn, asset, source, bundle, history, active


def _refresh(authority, assets, now):
    # Commit expiry separately so that a subsequent denied operation cannot undo it.
    with _locked(authority, assets, now) as (conn, asset, _, bundle, _, _):
        if bundle and asset.state != AssetState.INVALIDATED:
            first = min(bundle.receipts, key=lambda r: r.expires_at)
            if now >= first.expires_at:
                assets._invalidate_locked(
                    conn,
                    asset.asset_id,
                    "STOCK_EVIDENCE_EXPIRED",
                    "SYNTH-EXP-" + first.revoke_id[:32].upper(),
                    now,
                )


def current_stock(authority, record, now):
    """Direct R consumers must also observe expiration and asset revocation."""
    if authority._database != authority._reviews._database:
        raise AdmissionRejected("foreign stock review store")
    assets = SyntheticAssetRegistry(Path(authority._database), authority._reviews)
    if now < record.created_at:
        return None
    _refresh(authority, assets, now)
    with _locked(authority, assets, now) as (_, asset, _, _, _, active):
        if asset.state == AssetState.REVIEWED and active == record:
            return active
        return None


def revoke(authority, assets, key, now):
    with _locked(authority, assets, now) as (conn, asset, _, bundle, _, _):
        if not bundle or key not in {r.revoke_id for r in bundle.receipts}:
            raise AdmissionRejected("unknown stock revocation")
        event = "SYNTH-REVOKE-" + key[:36].upper()
        if asset.state == AssetState.INVALIDATED:
            if event not in {e[0] for e in assets.verify_events(asset.asset_id)}:
                raise AdmissionRejected("stock already invalidated")
            return
        assets._invalidate_locked(conn, asset.asset_id, "STOCK_EVIDENCE_REVOKED", event, now)


def publish(authority, assets, submitted, admission_id, now, target):
    if target != SCOPE or type(submitted) is not StockBundle:
        raise AdmissionRejected("only typed test evidence and isolated TEST storage allowed")
    _refresh(authority, assets, now)
    key = digest(submitted.document())
    with _locked(authority, assets, now) as (conn, asset, _, bundle, history, active):
        if not bundle or asset.state == AssetState.INVALIDATED:
            raise AdmissionRejected("no active independent stock authority")
        if admission_id in history:
            record, prior = history[admission_id]
            if prior != key:
                raise AdmissionRejected("admission ID already binds another request")
            return record
        if active:
            raise AdmissionRejected("candidate already admitted to TEST")
        if key == digest(bundle.document()):
            submitted.validate(now)
            record = _decision(authority, bundle, admission_id, now)
        else:
            # A subset of authentic evidence is pending. A replacement or
            # duplicate is a failed attempt, never a new source of authority.
            missing = (
                submitted.manifest == bundle.manifest
                and len(submitted.receipts) < len(Gate)
                and len({r.gate for r in submitted.receipts}) == len(submitted.receipts)
                and all(r in bundle.receipts for r in submitted.receipts)
            )
            record = RAdmissionRecord(
                admission_id,
                bundle.manifest.digest,
                bundle.review_id,
                Finding.FAIL,
                "INCOMPLETE_STOCK_EVIDENCE" if missing else "STOCK_EVIDENCE_MISMATCH",
                None,
                None,
                now,
                stock_request=key,
                missing=tuple(
                    g.value for g in Gate if g not in {r.gate for r in submitted.receipts}
                ),
            )
        authority._append_locked(conn, record)
        if record.finding is Finding.PASS:
            assets._attach_locked(
                conn,
                asset.asset_id,
                bundle.review_id,
                record.r_evidence.artifact,
                "SYNTH-R-" + digest(admission_id)[:36].upper(),
                record.created_at,
            )
        return record


def view(authority, assets, now):
    """Reconcile immutable history and current authority under the same lock."""
    _refresh(authority, assets, now)
    with _locked(authority, assets, now) as (_, asset, source, bundle, history, active):
        snapshot = {**asdict(asset), "updated_at": timestamp(asset.updated_at)}
        status = "CANDIDATE"
        if asset.state == AssetState.INVALIDATED:
            active = None
            status = "INVALIDATED"
        elif active:
            status = "SYNTHETIC_COMPLETE"
        elif source.get("status") == "FAILED" or (
            history and list(history.values())[-1][0].reason_code == "STOCK_EVIDENCE_MISMATCH"
        ):
            status = "FAILED"
        return {
            "schema_version": "StockTestDossier.v1",
            "scope": SCOPE,
            "status": status,
            "formal_qualification": False,
            "asset": snapshot,
            "limitations": [
                "synthetic_fixture_only",
                "not_formal_research_qualification",
                "no_blind_raw_data",
                "no_live_trading_permission",
            ],
            "source": {k: v for k, v in source.items() if k != "bundle"},
            "manifest": source.get("bundle", {}).get("manifest"),
            "gates": {
                r.gate.value: {
                    "issuer": r.issuer,
                    "scope": r.scope,
                    "partition": r.partition,
                    "revoke_id": r.revoke_id,
                    "artifact": digest(r.document()),
                    "issued_at": timestamp(r.issued_at),
                    "expires_at": timestamp(r.expires_at),
                }
                for r in bundle.receipts
            }
            if bundle and active
            else {},
            "events": assets.verify_events(asset.asset_id),
            "active_r": json.loads(active.manifest()) if active else None,
            "attempts": [
                {
                    "admission_id": r.admission_id,
                    "finding": r.finding.value,
                    "reason": r.reason_code,
                    "digest": sha256(r.manifest()).hexdigest(),
                    "request": key,
                    "missing": r.missing,
                    "at": timestamp(r.created_at),
                }
                for r, key in history.values()
            ],
        }
