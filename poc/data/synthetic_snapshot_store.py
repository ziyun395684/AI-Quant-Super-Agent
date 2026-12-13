"""Local synthetic snapshot persistence. No service or permission boundary."""

import sqlite3
from contextlib import closing
from pathlib import Path

from poc.data.synthetic_pit import SyntheticSnapshot, _check_digest, _digest


class SnapshotIntegrityError(ValueError):
    """Persisted bytes do not match the requested immutable snapshot."""


class SyntheticSnapshotStore:
    def __init__(self, path: Path) -> None:
        self._path = path
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS synthetic_snapshots "
                "(id TEXT PRIMARY KEY NOT NULL, manifest BLOB NOT NULL)"
            )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._path)

    def save(self, snapshot: SyntheticSnapshot) -> str:
        content = snapshot._manifest()
        snapshot_id = _digest(content)
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO synthetic_snapshots (id, manifest) VALUES (?, ?) "
                "ON CONFLICT (id) DO NOTHING",
                (snapshot_id, content),
            )
            if self._read(conn, snapshot_id) != content:
                raise SnapshotIntegrityError("existing snapshot does not match its content ID")
        return snapshot_id

    def get(self, snapshot_id: str) -> SyntheticSnapshot:
        _check_digest(snapshot_id)
        with closing(self._connect()) as conn:
            content = self._read(conn, snapshot_id)
        if not isinstance(content, bytes) or _digest(content) != snapshot_id:
            raise SnapshotIntegrityError("snapshot content ID mismatch")
        try:
            return SyntheticSnapshot._from_manifest(content)
        except (TypeError, ValueError, LookupError, OverflowError) as exc:
            raise SnapshotIntegrityError("snapshot manifest invalid") from exc

    @staticmethod
    def _read(conn: sqlite3.Connection, snapshot_id: str) -> bytes:
        result = conn.execute(
            "SELECT manifest FROM synthetic_snapshots WHERE id = ?", (snapshot_id,)
        ).fetchone()
        if result is None:
            raise KeyError(snapshot_id)
        return result[0]
