"""Project a synthetic audit veto onto the host-bound M10/M11 store.

Run under the ledger's single SQLite write transaction. The audit DB owns review
identity, the research DB owns assets, memory, lineage and the execution queue.
"""

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from poc.assets.synthetic_registry import AssetState, SyntheticAssetRegistry
from poc.audit.synthetic_review import SyntheticReviewLedger
from poc.research.synthetic_knowledge_lineage import _time, invalidate_node, research_node

# Routing only. The host supplies both paths after a successful transaction.
# A queue never takes a filename or a permission decision from a restored row.
_audit_paths: dict[Path, Path] = {}


def remember_binding(research: Path, audit: Path) -> None:
    _audit_paths[research] = audit


def _missing_revocations(conn):
    return (
        conn.execute(
            "SELECT subject FROM main.synthetic_review_revocations "
            "EXCEPT SELECT subject FROM synthetic_veto_subjects LIMIT 1"
        ).fetchone()
        is not None
    )


def dispatch_ready(conn: sqlite3.Connection, research: Path) -> bool:
    """Compare the locked queue with its live journal, including after a restore."""
    audit = _audit_paths.get(research)
    if audit is None:
        return False
    identity = sha256(repr((str(audit), str(research))).encode()).hexdigest()
    if not conn.execute(
        "SELECT 1 FROM main.synthetic_veto_scope "
        "WHERE id=1 AND identity=? AND identity=reconciled_identity_v1",
        (identity,),
    ).fetchone():
        return False
    if audit == research:
        return not _missing_revocations(conn)
    # A veto writer needs the same research write lock as the queue. This
    # read-only snapshot cannot race a committed revocation before dispatch.
    with closing(sqlite3.connect(audit.as_uri() + "?mode=ro", uri=True)) as source:
        source.execute("BEGIN")
        if source.execute("SELECT identity FROM synthetic_review_scope").fetchone() != (identity,):
            return False
        local = set(conn.execute("SELECT subject FROM main.synthetic_veto_subjects"))
        return local.issuperset(source.execute("SELECT subject FROM synthetic_review_revocations"))


def _event(prefix, *ids):
    return prefix + sha256(":".join(ids).encode()).hexdigest()[:24].upper()


def _research_schema(conn):
    return (
        "research"
        if any(name == "research" for _, name, _ in conn.execute("PRAGMA database_list"))
        else "main"
    )


def _research_tables(conn):
    schema = _research_schema(conn)
    return {
        name
        for (name,) in conn.execute(f"SELECT name FROM {schema}.sqlite_master WHERE type='table'")
    }


def restore_revocations(conn):
    """Backfill pre-binding and pre-closure decisions without changing history."""
    # The queue may start without the audit journal. Its durable proof must
    # live beside the queue and commit in the same transaction as the backfill.
    schema = _research_schema(conn)
    scope = f"{schema}.synthetic_veto_scope"
    columns = conn.execute(f"PRAGMA {schema}.table_info(synthetic_veto_scope)")
    if "reconciled_identity_v1" not in {row[1] for row in columns}:
        conn.execute(f"ALTER TABLE {scope} ADD COLUMN reconciled_identity_v1 TEXT")
    # An independently restored research DB can predate the audit projection.
    # Replay historical decisions locally before certifying that pair.
    upgrade = _missing_revocations(conn) or (
        conn.execute(
            f"SELECT 1 FROM {scope} WHERE id=1 AND identity=reconciled_identity_v1"
        ).fetchone()
        is None
    )
    for (manifest,) in conn.execute(
        "SELECT manifest FROM synthetic_reviews WHERE json_extract(manifest, '$.decision')='REJECT' "
        "AND (? OR json_extract(manifest, '$.candidate_id') NOT IN "
        "(SELECT subject FROM synthetic_review_revocations WHERE review_id IS NOT NULL)) "
        "ORDER BY rowid",
        (upgrade,),
    ).fetchall():
        apply_veto(conn, SyntheticReviewLedger._decode(manifest))
    if "synthetic_assets" in _research_tables(conn):
        for asset_id, reason, event_id, at in conn.execute(
            "SELECT asset_id,invalidation_reason,event_id,created_at FROM synthetic_assets "
            "JOIN synthetic_asset_events USING(asset_id) WHERE event_type='INVALIDATED' "
            "AND (? OR asset_id NOT IN (SELECT subject FROM synthetic_review_revocations))",
            (upgrade,),
        ).fetchall():
            withdraw_asset(conn, asset_id, reason, event_id, datetime.fromisoformat(at))
    if _missing_revocations(conn):
        raise ValueError("incomplete revocation history; restore matching research snapshot")
    if upgrade:
        conn.execute(f"UPDATE {scope} SET reconciled_identity_v1=identity WHERE id=1")


def _revoke_assets(conn, tables, assets, subjects, reason, event_id, now, *, audit):
    linked = set()
    for asset_id, digest, _, _, state, updated in assets:
        if digest not in subjects:
            continue
        if state != AssetState.INVALIDATED:
            at = max(datetime.fromisoformat(updated), now)
            if audit:
                event = _event("SYNTH-VETO-", event_id, asset_id)
                payload = {"reason": "AUDIT_VETO", "event_id": event}
            else:
                event, payload = SyntheticAssetRegistry._alias_event(asset_id, event_id, reason)
            SyntheticAssetRegistry._append_event(conn, event, asset_id, "INVALIDATED", payload, at)
            conn.execute(
                "UPDATE synthetic_assets SET state=?, invalidation_reason=?, "
                "updated_at=? WHERE asset_id=?",
                (AssetState.INVALIDATED, reason, _time(at), asset_id),
            )
        if "synthetic_asset_memory_links" in tables:
            linked.update(
                key
                for (key,) in conn.execute(
                    "SELECT memory_id FROM synthetic_asset_memory_links WHERE asset_id=?",
                    (asset_id,),
                )
            )
    return linked


def block_sources(conn, subjects, reason, event_id, now):
    """Cover existing dependencies and block any later admission of the same source."""
    has_lineage = conn.execute(
        "SELECT 1 FROM pragma_table_list WHERE name='synthetic_knowledge_nodes' "
        "AND schema IN ('main','research')"
    ).fetchone()
    if has_lineage:
        for source in subjects:
            node = research_node("S", source)
            row = conn.execute(
                "SELECT available_at FROM synthetic_knowledge_nodes WHERE id=?", (node,)
            ).fetchone()
            if row:
                invalidate_node(conn, node, reason, max(now, datetime.fromisoformat(row[0])))
    conn.executemany(
        "INSERT OR IGNORE INTO synthetic_veto_subjects VALUES(?,?)",
        ((subject, event_id) for subject in subjects),
    )


def apply_veto(conn, record):
    """Fail closed even when a decision predates registration or memory publication."""
    _project(
        conn,
        {record.candidate_id, record.submission_digest},
        "AUDIT_VETO",
        record.review_id,
        record.created_at,
        record,
    )


def withdraw_asset(conn, asset_id, reason, event_id, now):
    """An M10 withdrawal revokes its existing bindings without issuing an audit."""
    _project(conn, {asset_id}, reason, event_id, now, None)


def _project(conn, roots, reason, event_id, now, record):
    if not conn.in_transaction:
        raise ValueError("review transaction required")
    tables = _research_tables(conn)
    assets = []
    if "synthetic_assets" in tables:
        assets = conn.execute(
            "SELECT asset_id,candidate_digest,review_id,review_digest,state,updated_at "
            "FROM synthetic_assets"
        ).fetchall()
    subjects = SyntheticReviewLedger.related_subjects(conn, roots, assets)
    # Only the evidenced identities below can affect review authority. Memory
    # links are downstream dependencies, not new identities for this candidate.
    conn.executemany(
        "INSERT INTO synthetic_review_revocations VALUES(?,?,?) "
        "ON CONFLICT(subject) DO UPDATE SET event_id=excluded.event_id,review_id=excluded.review_id "
        "WHERE excluded.review_id IS NOT NULL",
        ((subject, event_id, record.review_id if record else None) for subject in subjects),
    )
    linked = _revoke_assets(
        conn, tables, assets, subjects, reason, event_id, now, audit=record is not None
    )
    deferred = set()
    if record is None and "synthetic_invalidation_outbox" in tables:
        # The existing retryable bridge owns the event for its direct links.
        deferred = {
            key
            for (key,) in conn.execute(
                "SELECT memory_id FROM synthetic_asset_memory_links "
                "JOIN synthetic_invalidation_outbox USING(asset_id) "
                "WHERE event_id=? AND status='PENDING'",
                (event_id,),
            )
        }
    expected = []
    if "synthetic_memories" in tables:
        evidence = record.manifest() if record else f"{event_id}:{reason}".encode()
        payload = sha256(evidence).hexdigest()
        for key, source, experiment, status, created, verified, revision in conn.execute(
            "SELECT memory_id,source_digest,experiment_digest,status,created_at,verified_at,revision "
            "FROM synthetic_memories"
        ).fetchall():
            if key not in linked and source not in subjects and experiment not in subjects:
                continue
            subjects.add(source)
            if status == "INVALID" or key in deferred:
                continue
            stamp = _time(max(datetime.fromisoformat(verified or created), now))
            event = _event("AV", event_id, key)
            expected.append((key, "INVALID", stamp, revision + 1, event, payload, stamp))
            updated = conn.execute(
                "UPDATE synthetic_memories SET status='INVALID', invalidated_at=?, "
                "revision=revision+1 WHERE memory_id=?",
                (stamp, key),
            )
            if updated.rowcount != 1:
                raise sqlite3.IntegrityError("memory invalidation update omitted")
            inserted = conn.execute(
                "INSERT INTO synthetic_memory_events("
                "event_id,memory_id,event_type,payload_digest,created_at) "
                "VALUES(?,?,'INVALIDATED',?,?)",
                (event, key, payload, stamp),
            )
            if inserted.rowcount != 1:
                raise sqlite3.IntegrityError("memory invalidation event omitted")
    block_sources(conn, subjects, reason, event_id, now)
    if expected:
        # Later writes can disturb earlier effects. Reconcile the entire batch
        # before the caller commits the asset, review and memory changes.
        actual = conn.execute(
            "SELECT m.memory_id,m.status,m.invalidated_at,m.revision,"
            "e.event_id,e.payload_digest,e.created_at "
            "FROM synthetic_memories m JOIN synthetic_memory_events e USING(memory_id) "
            "WHERE e.event_type='INVALIDATED' AND m.memory_id IN (SELECT value FROM json_each(?)) "
            "ORDER BY m.memory_id",
            (json.dumps([row[0] for row in expected]),),
        ).fetchall()
        if actual != sorted(expected):
            raise sqlite3.IntegrityError("memory invalidation state and events disagree")
