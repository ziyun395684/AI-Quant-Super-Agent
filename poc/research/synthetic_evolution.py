"""Local versioned capability manifests and a gated synthetic release journal."""

import json
import re
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from enum import StrEnum
from hashlib import sha256
from pathlib import Path


class EvolutionLevel(StrEnum):
    L1 = "L1"
    L2 = "L2"
    L3 = "L3"


class EvolutionRejected(ValueError):
    """A version change is out of scope or lacks matching evidence."""


def _require_digest(value: object) -> None:
    if type(value) is not str or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ValueError("SHA-256 reference required")


@dataclass(frozen=True, slots=True)
class CapabilityManifest:
    knowledge: str
    capability: str
    permissions: str
    core: str

    def __post_init__(self) -> None:
        for value in (self.knowledge, self.capability, self.permissions, self.core):
            _require_digest(value)

    def _encode(self) -> str:
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))

    @property
    def digest(self) -> str:
        return sha256(self._encode().encode("ascii")).hexdigest()


def classify_change(current: CapabilityManifest, candidate: CapabilityManifest) -> EvolutionLevel:
    if type(current) is not CapabilityManifest or type(candidate) is not CapabilityManifest:
        raise ValueError("typed capability manifests required")
    if (current.permissions, current.core) != (candidate.permissions, candidate.core):
        return EvolutionLevel.L3
    if current.capability != candidate.capability:
        return EvolutionLevel.L2
    if current.knowledge != candidate.knowledge:
        return EvolutionLevel.L1
    raise EvolutionRejected("capability manifest is unchanged")


@dataclass(frozen=True, slots=True)
class SyntheticReleaseEvidence:
    revision: int
    candidate: str
    independent_review: str
    independent_test: str | None = None

    def __post_init__(self) -> None:
        if type(self.revision) is not int or self.revision < 0:
            raise ValueError("invalid release revision")
        for value in (self.candidate, self.independent_review):
            _require_digest(value)
        if self.independent_test is not None:
            _require_digest(self.independent_test)


@dataclass(frozen=True, slots=True)
class ReleaseState:
    revision: int
    manifest: CapabilityManifest


class SyntheticEvolutionJournal:
    """Store qualified fixture transitions, without deploying a capability or changing permissions."""

    def __init__(self, database: Path, baseline: CapabilityManifest) -> None:
        if type(baseline) is not CapabilityManifest:
            raise ValueError("typed baseline manifest required")
        self._database = database
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS synthetic_evolution_releases ("
                "revision INTEGER PRIMARY KEY, digest TEXT NOT NULL, manifest TEXT NOT NULL, "
                "action TEXT NOT NULL, level TEXT, review_ref TEXT, test_ref TEXT)"
            )
            conn.execute(
                "INSERT INTO synthetic_evolution_releases (revision, digest, manifest, action) "
                "VALUES (0, ?, ?, 'baseline') ON CONFLICT (revision) DO NOTHING",
                (baseline.digest, baseline._encode()),
            )
            stored = conn.execute(
                "SELECT digest, manifest FROM synthetic_evolution_releases WHERE revision = 0"
            ).fetchone()
            if stored != (baseline.digest, baseline._encode()):
                raise EvolutionRejected("frozen baseline differs")

    @staticmethod
    def _current(conn: sqlite3.Connection) -> ReleaseState:
        row = conn.execute(
            "SELECT revision, digest, manifest FROM synthetic_evolution_releases "
            "ORDER BY revision DESC LIMIT 1"
        ).fetchone()
        if row is None:
            raise EvolutionRejected("release baseline is missing")
        revision, digest, encoded = row
        manifest = CapabilityManifest(**json.loads(encoded))
        if manifest.digest != digest:
            raise EvolutionRejected("release manifest failed integrity check")
        return ReleaseState(revision, manifest)

    def current(self) -> ReleaseState:
        with closing(sqlite3.connect(self._database)) as conn:
            return self._current(conn)

    def transition(
        self,
        candidate: CapabilityManifest,
        evidence: SyntheticReleaseEvidence,
        *,
        rollback: bool = False,
    ) -> ReleaseState:
        if (
            type(candidate) is not CapabilityManifest
            or type(evidence) is not SyntheticReleaseEvidence
        ):
            raise ValueError("typed candidate and evidence required")
        if type(rollback) is not bool:
            raise ValueError("typed rollback mode required")
        with closing(sqlite3.connect(self._database)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='stock_packages'").fetchone():
                raise EvolutionRejected("managed releases require the stock lab")
            return self._transition(conn, candidate, evidence, rollback=rollback)

    def _transition(self, conn, candidate, evidence, *, rollback=False):
        """Join a managed release and its evidence in the caller's write transaction."""
        if not conn.in_transaction:
            raise EvolutionRejected("active transaction required")
        if evidence.independent_test == evidence.independent_review or candidate.digest in (
            evidence.independent_test,
            evidence.independent_review,
        ):
            raise EvolutionRejected("independent test and review must be distinct")
        current = self._current(conn)
        if evidence.revision != current.revision or evidence.candidate != candidate.digest:
            raise EvolutionRejected("evidence does not match the active revision and candidate")
        level = classify_change(current.manifest, candidate)
        if level is EvolutionLevel.L3:
            raise EvolutionRejected("L3 requires a protected manual approval workflow")
        if level is EvolutionLevel.L2 and evidence.independent_test is None:
            raise EvolutionRejected("L2 requires independent test evidence")
        if (
            rollback
            and conn.execute(
                "SELECT 1 FROM synthetic_evolution_releases "
                "WHERE digest = ? AND manifest = ? AND revision < ? LIMIT 1",
                (candidate.digest, candidate._encode(), current.revision),
            ).fetchone()
            is None
        ):
            raise EvolutionRejected("rollback target was never active")
        next_revision = current.revision + 1
        conn.execute(
            "INSERT INTO synthetic_evolution_releases "
            "(revision, digest, manifest, action, level, review_ref, test_ref) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                next_revision,
                candidate.digest,
                candidate._encode(),
                "rollback" if rollback else "activate",
                level.value,
                evidence.independent_review,
                evidence.independent_test,
            ),
        )
        result = ReleaseState(next_revision, candidate)
        if self._current(conn) != result:
            raise EvolutionRejected("release write missing")
        return result
