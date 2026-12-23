"""Local synthetic protocol, attempt and exposure register (T21)."""

import json
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path

from poc.data.research_windows import STOCK_SESSION_BASIS, stock_close


def _encode(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _identity(*fields: object) -> str:
    return sha256(_encode(fields).encode()).hexdigest()


def _digest(value: str):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value):
        raise ValueError("invalid digest")


def _validate_sessions(manifest: dict):
    # Standalone, date-only registers cannot be mixed with host-timestamp protocols.
    if manifest["schema"] == "v1" and "ranges" not in manifest and "session_basis" not in manifest:
        return
    if (
        manifest["schema"] != "LAB_OUTER_2"
        or manifest.get("session_basis") != STOCK_SESSION_BASIS
        or manifest["frequency"] != "1d"
    ):
        raise ValueError("unverified stock session basis")
    ranges = manifest.get("ranges")
    if (
        not isinstance(ranges, dict)
        or "development" not in ranges
        or ranges.keys() - {"development", "comparison", "g6"}
    ):
        raise ValueError("missing or unknown stock session ranges")
    previous = ""
    for purpose in ("development", "comparison", "g6"):
        if purpose not in ranges:
            continue
        interval = ranges[purpose]
        if (
            not isinstance(interval, list)
            or len(interval) != 2
            or not all(
                isinstance(d, str) and date.fromisoformat(d).isoformat() == d for d in interval
            )
            or not previous < interval[0] <= interval[1]
        ):
            raise ValueError("invalid stock session range")
        previous = interval[1]
    start, end = ranges["development"]
    cutoff = stock_close(datetime.fromisoformat(manifest["cutoff"]))
    if (
        start != manifest["folds"][0]["train"][0]
        or end < manifest["folds"][-1]["outer"][1]
        or end != cutoff.date().isoformat()
        or cutoff.isoformat() != manifest["cutoff"]
    ):
        raise ValueError("stock sessions do not match development bounds")


def _validate(manifest: dict):
    required = (
        "family_id trial_limit compute_limit folds schema data_digest market symbol frequency "
        "regime feature cutoff calendar_digest search_bps holding embargo benchmark cost_bps "
        "risk primary stop purpose engine"
    )
    if not isinstance(manifest, dict) or any(
        manifest.get(key) in (None, "", [], {}) for key in required.split()
    ):
        raise ValueError("incomplete manifest")
    if manifest["purpose"] != "OUTER" or manifest["market"] != "STOCK":
        raise ValueError("synthetic stock outer windows only")
    for key in ("family_id", "calendar_digest", "data_digest"):
        _digest(manifest[key])
    for key in ("trial_limit", "compute_limit"):
        if type(manifest[key]) is not int or manifest[key] <= 0:
            raise ValueError("invalid limit")
    search = manifest["search_bps"]
    if (
        not isinstance(search, list)
        or len(search) < 2
        or not all(type(n) is int for n in search)
        or len(set(search)) != len(search)
    ):
        raise ValueError("invalid search space")
    previous = ""
    if not isinstance(manifest["folds"], list) or not all(
        isinstance(fold, dict) for fold in manifest["folds"]
    ):
        raise ValueError("missing folds")
    for fold in manifest["folds"]:
        for role in ("train", "validation", "outer"):
            window = fold.get(role)
            if (
                not isinstance(window, list)
                or len(window) != 2
                or not all(
                    isinstance(d, str) and date.fromisoformat(d).isoformat() == d for d in window
                )
            ):
                raise ValueError("invalid window")
            start, end = window
            if not previous < start <= end:
                raise ValueError("overlapping dates")
            previous = end
    _validate_sessions(manifest)


def _check_lineage(rows, stage, version, parent, window, outer):
    """A repair repeats work on the same candidate. A regeneration adds a trial."""
    nodes = {r["attempt_id"]: r for r in rows}
    fit_stages = ("FIT", "REGENERATE", "REFIT", "REPAIR")
    if stage != "OUTER" and window is not None:
        raise ValueError("unexpected window")
    if stage != "OUTER" and any(r["stage"] == "SEAL" for r in rows):
        raise ValueError("fold sealed")
    if stage == "SEAL" and any(r["state"] == "STARTED" for r in rows):
        raise ValueError("unfinished search")
    if stage in ("FIT", "REGENERATE"):
        if any(r["version"] == version for r in rows):
            raise ValueError("candidate already attempted")
        if any(r["stage"] == "VALIDATE" for r in rows):
            raise ValueError("training closed")
        if stage == "FIT":
            if parent is not None:
                raise ValueError("unexpected parent")
            return
    previous = nodes.get(parent)
    if not previous or previous["stage"] not in {
        "VALIDATE": fit_stages,
        "SEAL": ("VALIDATE",),
        "OUTER": ("SEAL",),
        "SUBFOLD": fit_stages,
        "DIAGNOSTIC": (*fit_stages, "VALIDATE", "SUBFOLD"),
        "REPAIR": fit_stages,
        "REFIT": fit_stages,
        "REGENERATE": fit_stages,
    }.get(stage, ()):
        raise ValueError("invalid stage or parent")
    if stage != "REGENERATE" and previous["version"] != version:
        raise ValueError("parent version mismatch")
    if stage == "REPAIR":
        if previous["state"] not in ("FAILED", "CANCELLED"):
            raise ValueError("repair requires failed attempt")
    elif previous["state"] == "STARTED" or (
        stage != "REGENERATE" and previous["state"] != "COMPLETED"
    ):
        raise ValueError("incomplete parent")
    if stage == "VALIDATE" and any(
        r["stage"] == "VALIDATE" and r["version"] == version for r in rows
    ):
        raise ValueError("duplicate validation")
    if stage == "OUTER" and window != tuple(outer):
        raise ValueError("outer window mismatch")


class TrialLimit(ValueError):
    """No new reservation. Link the refusal to the previous family registration."""

    def __init__(self, previous: str | None):
        super().__init__("family limit insufficient for plan")
        self.previous = previous


class TrialLedger:
    """Reservations precede work. Interrupted attempts stay charged on restart."""

    def __init__(self, database: Path):
        self._path = database
        with closing(sqlite3.connect(database)) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS trial_protocols (
                    protocol_id TEXT PRIMARY KEY, mission TEXT NOT NULL, manifest TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS trial_attempts (
                    attempt_id TEXT PRIMARY KEY,
                    protocol_id TEXT NOT NULL REFERENCES trial_protocols(protocol_id),
                    stage TEXT NOT NULL, version TEXT NOT NULL,
                    parent TEXT REFERENCES trial_attempts(attempt_id), fold INTEGER NOT NULL,
                    window TEXT NOT NULL, statistical_trials INTEGER NOT NULL,
                    compute_runs INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS trial_outcomes (
                    attempt_id TEXT PRIMARY KEY REFERENCES trial_attempts(attempt_id),
                    state TEXT NOT NULL, evidence TEXT NOT NULL, digest TEXT NOT NULL
                );
            """)

    @contextmanager
    def _transaction(self):
        with closing(sqlite3.connect(self._path)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("BEGIN IMMEDIATE")
            yield conn

    _validate_manifest = staticmethod(_validate)
    _market = "stock"

    @classmethod
    def _protocols(cls, conn):
        protocols = {}
        for pid, mission, raw in conn.execute("SELECT * FROM trial_protocols"):
            manifest = json.loads(raw)
            if _identity(mission, manifest) != pid:
                raise ValueError("protocol digest mismatch")
            cls._validate_manifest(manifest)
            protocols[pid] = (mission, manifest)
        return protocols

    def protocol_ids(self) -> set[str]:
        with self._transaction() as conn:
            return set(self._protocols(conn))

    def freeze(self, *, mission: str, manifest: dict, check_only: bool = False) -> str:
        if not isinstance(mission, str) or not mission.strip():
            raise ValueError("missing mission")
        manifest = json.loads(_encode(manifest))
        self._validate_manifest(manifest)
        pid = _identity(mission, manifest)
        with self._transaction() as conn:
            protocols = self._protocols(conn)
            if pid in protocols:
                if check_only:
                    raise ValueError("already registered")
                return pid
            start = manifest["folds"][0]["train"][0]
            end = manifest["folds"][-1]["outer"][1]
            for _, other in protocols.values():
                if other.get("session_basis") != manifest.get("session_basis"):
                    raise ValueError(f"incompatible {self._market} session basis")
                # A later Mission cannot drop or relabel prior reservations.
                for a, b in manifest.get("ranges", {"development": (start, end)}).values():
                    prior = other.get(
                        "ranges",
                        {
                            "development": (
                                other["folds"][0]["train"][0],
                                other["folds"][-1]["outer"][1],
                            )
                        },
                    )
                    if any(a <= hi and b >= lo for lo, hi in prior.values()):
                        raise ValueError(f"overlapping {self._market} windows or reserved block")
                if other["family_id"] == manifest["family_id"] and any(
                    manifest[k] != other[k] for k in ("trial_limit", "compute_limit")
                ):
                    raise ValueError("family limit already frozen")
                if start <= other["folds"][-1]["outer"][1] and end >= other["folds"][0]["train"][0]:
                    raise ValueError(f"overlapping {self._market} windows")
            if start <= self._exposure(conn):
                raise ValueError(f"past {self._market} exposure")
            # Per fold, evaluate every threshold, the training top two, and one outer.
            # Actual reservations still recheck the shared budget inside begin().
            folds = len(manifest["folds"])
            trials = len(manifest["search_bps"]) * folds
            runs = (
                trials + (3 + len(manifest.get("assessment", {}).get("stress_cases", []))) * folds
            )
            previous = None
            for row in self._rows(conn):
                if protocols[row["protocol_id"]][1]["family_id"] == manifest["family_id"]:
                    previous = row["protocol_id"]
                    trials += row["statistical_trials"]
                    runs += row["compute_runs"]
            if trials > manifest["trial_limit"] or runs > manifest["compute_limit"]:
                raise TrialLimit(previous)
            if check_only:
                return pid
            conn.execute(
                "INSERT INTO trial_protocols VALUES(?,?,?)", (pid, mission, _encode(manifest))
            )
        return pid

    @staticmethod
    def _exposure(conn):
        return max(
            (
                json.loads(row[0])[1]
                for row in conn.execute("SELECT window FROM trial_attempts WHERE stage='OUTER'")
            ),
            default="",
        )

    @staticmethod
    def _rows(conn):
        counts = {}
        for row in conn.execute("""
            SELECT a.*,coalesce(o.state,'STARTED') AS state, o.evidence, o.digest FROM trial_attempts a
            LEFT JOIN trial_outcomes o USING(attempt_id) ORDER BY a.rowid
        """):
            pid = row["protocol_id"]
            index = counts.get(pid, 0)
            attempt_id, *fields, state, evidence, digest = row
            if attempt_id != _identity(index, *fields):
                raise ValueError("attempt digest mismatch")
            if (state == "STARTED" and (digest is not None or evidence is not None)) or (
                state != "STARTED" and digest != _identity(attempt_id, state, evidence)
            ):
                raise ValueError("outcome digest mismatch")
            counts[pid] = index + 1
            record = dict(row)
            del record["digest"]
            yield record | {
                "window": json.loads(row["window"]),
                "evidence": json.loads(row["evidence"] or "null"),
            }

    def _check_stage(self, manifest, rows, stage, version, parent, window, fold):
        _check_lineage(rows, stage, version, parent, window, manifest["folds"][fold]["outer"])

    def _checked_outcome(self, manifest, row, state, evidence):
        # Historical unlabelled stock receipts stay stock-only.
        if evidence.get("market", "STOCK") != manifest["market"]:
            raise ValueError("attempt evidence market mismatch")
        if (
            row["stage"] == "SEAL"
            and state == "COMPLETED"
            and evidence.get("window") != manifest["folds"][row["fold"]]["outer"]
        ):
            raise ValueError("wrong sealed window")
        return state, _encode(evidence)

    def begin(
        self,
        protocol_id: str,
        *,
        stage: str,
        version: str,
        parent: str | None = None,
        window: tuple[str, str] | None = None,
        fold: int | None = None,
    ) -> str:
        _digest(version)
        with self._transaction() as conn:
            report = self._export(conn, protocol_id)
            manifest = report["manifest"]
            attempts = report["attempts"]
            exposures = [r for r in attempts if r["stage"] == "OUTER"]
            current = len(exposures)
            if fold is None:
                fold = current
            if (
                type(fold) is not int
                or fold != current
                or fold >= len(manifest["folds"])
                or any(r["state"] != "COMPLETED" for r in exposures)
            ):
                raise ValueError("fold unavailable or already consumed")
            plan = manifest["folds"][fold]
            if plan["train"][0] <= self._exposure(conn):
                raise ValueError(f"past {self._market} exposure")
            rows = [r for r in attempts if r["fold"] == fold]
            self._check_stage(manifest, rows, stage, version, parent, window, fold)
            trials = int(stage in ("FIT", "REGENERATE"))
            runs = int(stage != "SEAL")
            if (
                report["family_statistical_trials"] + trials > manifest["trial_limit"]
                or report["family_compute_runs"] + runs > manifest["compute_limit"]
            ):
                raise ValueError("family limit reached")
            fields = (protocol_id, stage, version, parent, fold, _encode(window), trials, runs)
            attempt_id = _identity(len(attempts), *fields)
            conn.execute(
                "INSERT INTO trial_attempts VALUES(?,?,?,?,?,?,?,?,?)", (attempt_id, *fields)
            )
        return attempt_id

    def finish(self, attempt_id: str, *, state: str = "COMPLETED", evidence: dict) -> None:
        if (
            not isinstance(evidence, dict)
            or not evidence
            or state not in ("COMPLETED", "FAILED", "CANCELLED", "REJECTED")
        ):
            raise ValueError("invalid outcome")
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT * FROM trial_attempts WHERE attempt_id=?", (attempt_id,)
            ).fetchone()
            if not row:
                raise ValueError("unknown attempt")
            manifest = self._export(conn, row["protocol_id"])["manifest"]
            outcome = self._checked_outcome(manifest, row, state, evidence)
            conn.execute(
                "INSERT OR IGNORE INTO trial_outcomes VALUES(?,?,?,?)",
                (attempt_id, *outcome, _identity(attempt_id, *outcome)),
            )
            if (
                tuple(
                    conn.execute(
                        "SELECT state,evidence FROM trial_outcomes WHERE attempt_id=?",
                        (attempt_id,),
                    ).fetchone()
                )
                != outcome
            ):
                raise ValueError("immutable outcome")

    def _export(self, conn, protocol_id):
        protocols = self._protocols(conn)
        if protocol_id not in protocols:
            raise ValueError("protocol not frozen")
        mission, manifest = protocols[protocol_id]
        family_id = manifest["family_id"]
        family = [
            r for r in self._rows(conn) if protocols[r["protocol_id"]][1]["family_id"] == family_id
        ]
        rows = [r for r in family if r["protocol_id"] == protocol_id]
        report = {
            "protocol_id": protocol_id,
            "family_id": family_id,
            "mission": mission,
            "manifest": manifest,
            "attempts": rows,
        }
        for key in ("statistical_trials", "compute_runs"):
            report[key] = sum(r[key] for r in rows)
            report["family_" + key] = sum(r[key] for r in family)
        if (
            report["family_statistical_trials"] > manifest["trial_limit"]
            or report["family_compute_runs"] > manifest["compute_limit"]
        ):
            raise ValueError("family limit exceeded")
        return report

    def scoring_usage(self, protocol_id: str, attempt_id: str) -> dict:
        """Rebuild the family reservation prefix at the final outer score.

        Each attempt ID binds its protocol and charges. Subsequent reservations
        still count in export() and begin(), never in this historical prefix.
        """
        with self._transaction() as conn:
            protocols = self._protocols(conn)
            manifest = protocols[protocol_id][1]
            trials = runs = 0
            prefix = []
            for row in self._rows(conn):
                if protocols[row["protocol_id"]][1]["family_id"] != manifest["family_id"]:
                    continue
                prefix.append(row["attempt_id"])
                trials += row["statistical_trials"]
                runs += row["compute_runs"]
                if row["attempt_id"] == attempt_id:
                    if (
                        row["protocol_id"] != protocol_id
                        or row["stage"] != "OUTER"
                        or row["fold"] != len(manifest["folds"]) - 1
                    ):
                        break
                    return {
                        "through": attempt_id,
                        "reservation_digest": _identity(prefix),
                        "family_statistical_trials": trials,
                        "family_compute_runs": runs,
                    }
            raise ValueError("final outer reservation unavailable")

    def export(self, protocol_id: str) -> dict:
        with self._transaction() as conn:
            return self._export(conn, protocol_id)

    def reconcile(self, protocol_id: str, records: list[dict]) -> None:
        report = self.export(protocol_id)
        if sorted(map(_encode, report["attempts"])) != sorted(map(_encode, records)):
            raise ValueError("attempt reconciliation mismatch")
