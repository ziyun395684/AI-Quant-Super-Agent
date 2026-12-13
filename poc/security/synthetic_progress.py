"""M02 local proof: grant-scoped aggregate reads from a synthetic authority.

Trusted host wiring supplies a role-gated identity resolver and a SQLite path;
callers cannot supply either. No credential issuance, mutation or HTTP surface.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path


class ProgressDenied(PermissionError):
    """Missing identity, project, or active exact grant (same outward error)."""


class ProgressUnavailable(RuntimeError):
    """The identity or grant authority could not safely answer."""


@dataclass(frozen=True, slots=True)
class ProgressIdentity:
    """Server-mapped identifiers for a subject allowed to view ordinary progress."""

    subject_id: str
    credential_id: str


@dataclass(frozen=True, slots=True)
class SyntheticProjectProgress:
    completed_tasks: int
    total_tasks: int


# Scope and counters are evaluated in the same database statement/snapshot.
# This is a dedicated read-only projection, not an arbitrary resource reader.
_READ = """
    SELECT p.completed_tasks, p.total_tasks
    FROM synthetic_project_progress AS p
    JOIN synthetic_project_progress_grant AS g ON g.project_key = p.project_key
    WHERE p.project_key = :project COLLATE BINARY
      AND g.subject_id = :subject COLLATE BINARY
      AND g.credential_id = :credential COLLATE BINARY
      AND g.revoked = 0
      AND g.expires_at > unixepoch('now')
    LIMIT 2
"""


class SyntheticProgressReader:
    def __init__(
        self,
        authority_db: Path,
        resolve_view_identity: Callable[[str], ProgressIdentity | None],
    ) -> None:
        self._database_uri = authority_db.absolute().as_uri() + "?mode=ro"
        self._resolve_view_identity = resolve_view_identity

    def read(self, credential: str | None, project_key: str) -> SyntheticProjectProgress:
        if (
            type(credential) is not str
            or not credential
            or type(project_key) is not str
            or not re.fullmatch(r"syn-[a-z0-9-]{1,48}", project_key)
        ):
            raise ProgressDenied("project progress not authorized")
        try:
            identity = self._resolve_view_identity(credential)
        except PermissionError:
            raise ProgressDenied("project progress not authorized") from None
        # An injected provider cannot leak private diagnostics at this boundary.
        except Exception:  # noqa: BLE001
            raise ProgressUnavailable("progress identity unavailable") from None
        if (
            type(identity) is not ProgressIdentity
            or not _valid_ref(identity.subject_id)
            or not _valid_ref(identity.credential_id)
        ):
            raise ProgressDenied("project progress not authorized")
        parameters = {
            "project": project_key,
            "subject": identity.subject_id,
            "credential": identity.credential_id,
        }
        try:
            # A fresh read-only connection per request: no cached grants and
            # SQLite must fail rather than create an empty missing authority.
            with closing(sqlite3.connect(self._database_uri, uri=True, timeout=0.25)) as conn:
                rows = conn.execute(_READ, parameters).fetchall()
        except sqlite3.Error:
            raise ProgressUnavailable("progress authority unavailable") from None
        if not rows:
            raise ProgressDenied("project progress not authorized")
        completed, total = rows[0]
        if (
            len(rows) != 1
            or type(completed) is not int
            or type(total) is not int
            or not 0 <= completed <= total
        ):
            raise ProgressUnavailable("invalid progress projection")
        return SyntheticProjectProgress(completed, total)


def _valid_ref(value: str) -> bool:
    return type(value) is str and re.fullmatch(r"[a-zA-Z0-9_.:-]{1,96}", value) is not None
