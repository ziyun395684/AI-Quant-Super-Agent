"""Project a synthetic audit veto onto the host-bound M10/M11 store.

Run under the ledger's single SQLite write transaction. The audit DB owns review
identity, the research DB owns assets, memory, lineage and the execution queue.
"""

from datetime import datetime
from hashlib import sha256

from poc.assets.synthetic_registry import AssetState, SyntheticAssetRegistry
from poc.research.synthetic_knowledge_lineage import _time, invalidate_node, research_node


def _event(prefix, *ids):
    return prefix + sha256(":".join(ids).encode()).hexdigest()[:24].upper()


def _revoke_assets(conn, record, tables):
    subjects = {record.submission_digest, record.candidate_id}
    review_ids = set()
    for review_id, source in conn.execute(
        "SELECT review_id, json_extract(manifest, '$.submission_digest') FROM synthetic_reviews "
        "WHERE json_extract(manifest, '$.candidate_id')=? OR "
        "json_extract(manifest, '$.submission_digest')=?",
        (record.candidate_id, record.submission_digest),
    ):
        subjects.add(source)
        review_ids.add(review_id)
    linked = set()
    if "synthetic_assets" not in tables:
        return subjects, linked
    assets = conn.execute(
        "SELECT asset_id,candidate_digest,review_id,state,updated_at FROM synthetic_assets"
    ).fetchall()
    # Previously attached reviews can have a distinct submission and candidate
    # hash. Invalidate all aliases of the same frozen candidate, not all code users.
    subjects.update(row[1] for row in assets if row[0] in subjects or row[2] in review_ids)
    for asset_id, digest, _, state, updated in assets:
        if digest not in subjects:
            continue
        if state != AssetState.INVALIDATED:
            at = max(datetime.fromisoformat(updated), record.created_at)
            event = _event("SYNTH-VETO-", record.review_id, asset_id)
            SyntheticAssetRegistry._append_event(
                conn,
                event,
                asset_id,
                "INVALIDATED",
                {"reason": "AUDIT_VETO", "event_id": event},
                at,
            )
            conn.execute(
                "UPDATE synthetic_assets SET state=?, invalidation_reason='AUDIT_VETO', "
                "updated_at=? WHERE asset_id=?",
                (AssetState.INVALIDATED, _time(at), asset_id),
            )
        if "synthetic_asset_memory_links" in tables:
            linked.update(
                key
                for (key,) in conn.execute(
                    "SELECT memory_id FROM synthetic_asset_memory_links WHERE asset_id=?",
                    (asset_id,),
                )
            )
    return subjects, linked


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
    if not conn.in_transaction:
        raise ValueError("review transaction required")
    schema = (
        "research"
        if any(name == "research" for _, name, _ in conn.execute("PRAGMA database_list"))
        else "main"
    )
    tables = {
        name
        for (name,) in conn.execute(f"SELECT name FROM {schema}.sqlite_master WHERE type='table'")
    }
    subjects, linked = _revoke_assets(conn, record, tables)
    if "synthetic_memories" in tables:
        for key, source, experiment, status, created, verified in conn.execute(
            "SELECT memory_id,source_digest,experiment_digest,status,created_at,verified_at "
            "FROM synthetic_memories"
        ).fetchall():
            if key not in linked and source not in subjects and experiment not in subjects:
                continue
            at = max(datetime.fromisoformat(verified or created), record.created_at)
            if status != "INVALID":
                conn.execute(
                    "UPDATE synthetic_memories SET status='INVALID', invalidated_at=?, "
                    "revision=revision+1 WHERE memory_id=?",
                    (_time(at), key),
                )
                conn.execute(
                    "INSERT INTO synthetic_memory_events("
                    "event_id,memory_id,event_type,payload_digest,created_at) "
                    "VALUES(?,?,'INVALIDATED',?,?)",
                    (
                        _event("AV", record.review_id, key),
                        key,
                        sha256(record.manifest()).hexdigest(),
                        _time(at),
                    ),
                )
            subjects.add(source)
    block_sources(conn, subjects, "AUDIT_VETO", record.review_id, record.created_at)
