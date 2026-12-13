"""Freeze and verify synthetic audit submissions as bytes, without executing them."""

import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path


class SubmissionMismatch(ValueError):
    """The stored submission does not authorize these exact candidate artifacts."""


def _validate_id(value: str) -> None:
    if type(value) is not str or re.fullmatch(r"SYNTH-[A-Z0-9-]{1,48}", value) is None:
        raise ValueError("invalid synthetic submission identifier")


@dataclass(frozen=True, slots=True)
class SubmissionArtifacts:
    code: bytes
    parameters: bytes
    dependencies: bytes
    protocol: bytes

    def __post_init__(self) -> None:
        for artifact in (self.code, self.parameters, self.dependencies, self.protocol):
            if type(artifact) is not bytes or not 1 <= len(artifact) <= 2**20:
                raise ValueError("each synthetic artifact must contain 1 byte to 1 MiB")

    def _manifest(self, submission_id: str, candidate_id: str) -> str:
        _validate_id(submission_id)
        _validate_id(candidate_id)
        return json.dumps(
            {
                "schema": 1,
                "submission": submission_id,
                "candidate": candidate_id,
                "code": sha256(self.code).hexdigest(),
                "parameters": sha256(self.parameters).hexdigest(),
                "dependencies": sha256(self.dependencies).hexdigest(),
                "protocol": sha256(self.protocol).hexdigest(),
            },
            sort_keys=True,
            separators=(",", ":"),
        )


class SyntheticAuditSubmissions:
    def __init__(self, database: Path) -> None:
        self._database = database
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS synthetic_audit_submissions ("
                "submission_id TEXT PRIMARY KEY NOT NULL, manifest TEXT NOT NULL)"
            )

    def freeze(self, submission_id: str, candidate_id: str, artifacts: SubmissionArtifacts) -> str:
        manifest = self._manifest(submission_id, candidate_id, artifacts)
        with closing(sqlite3.connect(self._database)) as conn, conn:
            conn.execute(
                "INSERT INTO synthetic_audit_submissions (submission_id, manifest) VALUES (?, ?) "
                "ON CONFLICT (submission_id) DO NOTHING",
                (submission_id, manifest),
            )
            self._require_match(conn, submission_id, manifest)
        return sha256(manifest.encode("ascii")).hexdigest()

    def verify(self, submission_id: str, candidate_id: str, artifacts: SubmissionArtifacts) -> str:
        manifest = self._manifest(submission_id, candidate_id, artifacts)
        with closing(sqlite3.connect(self._database)) as conn:
            self._require_match(conn, submission_id, manifest)
        return sha256(manifest.encode("ascii")).hexdigest()

    @staticmethod
    def _manifest(submission_id: str, candidate_id: str, artifacts: SubmissionArtifacts) -> str:
        if type(artifacts) is not SubmissionArtifacts:
            raise ValueError("typed synthetic submission artifacts required")
        return artifacts._manifest(submission_id, candidate_id)

    @staticmethod
    def _require_match(conn: sqlite3.Connection, submission_id: str, manifest: str) -> None:
        if conn.execute(
            "SELECT manifest FROM synthetic_audit_submissions WHERE submission_id = ?",
            (submission_id,),
        ).fetchone() != (manifest,):
            raise SubmissionMismatch("frozen submission does not match candidate artifacts")
