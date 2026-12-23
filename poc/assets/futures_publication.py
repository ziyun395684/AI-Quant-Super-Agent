"""Private futures evidence store. There is deliberately no production R writer."""

import json
import re
import secrets
import sqlite3
from collections import Counter
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime
from fractions import Fraction
from hashlib import sha256

from poc.assets.stock_publication import _path
from poc.audit.futures_account import digest, encode, events, metrics, same
from poc.audit.futures_frozen import FrozenDelivery
from poc.audit.lab_futures_review import review_deliveries
from poc.audit.synthetic_review import ReviewDecision, SyntheticReviewLedger
from poc.replay.lab_futures_replay import replay_deliveries
from poc.research.stock_evidence import ISSUERS, PART, timestamp
from poc.research.synthetic_admission import Finding, Gate, GateEvidence, prerequisite_digest
from poc.research.synthetic_r_admission import AdmissionRejected
from poc.security.blind_execution import (
    BlindExecutionRejected,
    BlindExecutionService,
    BlindResultRejected,
    parse_blind_result,
)
from poc.security.futures_worker import (
    SCOPE,
    FuturesArtifact,
    _dispatch,
    artifact_for,
    synthetic_set,
)

POLICY = {
    "version": "DELIVERY-DEV-1",
    "mechanism": "close/open momentum, next close, one lot",
    "alternative": "flat after costs or no repeatability across held-out windows",
    "value": "test persistence across deliveries under settlement constraints",
    "falsifier": "fail any registered window or test stress limit against flat",
    "stress": "fees x2, entry +1bp, half depth, double margin coverage",
}


@dataclass(frozen=True, slots=True, repr=False)
class Grants:
    audit: bytes
    replay: bytes
    worker: bytes
    issuer: bytes
    control: bytes


@dataclass(frozen=True, slots=True)
class TestReceipt:
    gate: Gate
    evidence: str
    issuer: str
    scope: str
    candidate: str
    partition: str
    issued_at: datetime
    expires_at: datetime
    revoke_id: str


@dataclass(frozen=True, slots=True)
class FuturesBundle:
    scope: str
    candidate: str
    version: str
    review_id: str
    receipts: tuple[TestReceipt, ...]


def _files(database, pid):
    if type(pid) is not str or not re.fullmatch("[0-9a-f]{64}", pid):
        raise AdmissionRejected("frozen futures protocol required")
    db = _path(database)
    home = _path(db.parent / ("futures-test-" + pid))
    return (
        db,
        _path(home / "authority.db"),
        _path(home / "history.db"),
        _path(db.parent / "delivery-worker.db"),
    )


def _binding(files):
    if any(not p.is_file() or p.stat().st_nlink != 1 for p in files) or len(set(files)) != 4:
        raise AdmissionRejected("separate existing local stores required")
    return digest([(str(p), p.stat().st_ino) for p in files])


def _scope(window):
    return {
        "blind_set_id": window.blind_set_id,
        "blind_scope_digest": window.scope_digest,
        "blind_set_sha256": window.sha256,
        "protocol_id": window.protocol_id,
        "lineage_id": window.lineage_id,
        "series_id": window.window.series_id,
        "starts": window.window.start.isoformat(),
        "stops": window.window.stop.isoformat(),
    }


def provision(database, protocol_id, panel, isolated, *, now, expires_at, thresholds):
    files = _files(database, protocol_id)
    db, authority, history, worker = files
    start, end = timestamp(now), timestamp(expires_at)
    if (
        start >= end
        or type(thresholds) is not tuple
        or len(thresholds) != 3
        or any(type(x) is not int for x in thresholds)
        or min(thresholds[:2]) <= 0
        or not 0 <= thresholds[2] <= 10000
        or db == worker
    ):
        raise AdmissionRejected("explicit futures test limits required")
    study = FrozenDelivery(db, protocol_id, panel)
    window = synthetic_set(study, isolated)
    if window.sessions[-1] >= now:
        raise AdmissionRejected("unclosed fixture")
    authority.parent.mkdir()
    SyntheticReviewLedger(authority)
    BlindExecutionService(worker)
    with closing(sqlite3.connect(history)) as conn:
        conn.execute("CREATE TABLE delivery_ticks(seq INTEGER PRIMARY KEY,body BLOB NOT NULL)")
    grants = Grants(*(secrets.token_bytes(32) for _ in range(5)))
    config = {
        "scope": SCOPE,
        "policy": digest(POLICY),
        "binding": _binding(files),
        "identity": study.identity,
        "window": _scope(window),
        "thresholds": thresholds,
        "start": start,
        "expires": end,
        "roles": {k: sha256(v).hexdigest() for k, v in asdict(grants).items()},
    }
    with closing(sqlite3.connect(authority)) as conn, conn:
        conn.execute("""CREATE TABLE control(id INTEGER PRIMARY KEY CHECK(id=1),
            config BLOB NOT NULL,checksum TEXT NOT NULL,clock TEXT NOT NULL,
            revoked INTEGER NOT NULL DEFAULT 0,stopped INTEGER NOT NULL DEFAULT 0,
            lease INTEGER NOT NULL DEFAULT 0,review TEXT,consumed INTEGER NOT NULL DEFAULT 0,
            last_tick TEXT,worker BLOB,issued TEXT,published TEXT)""")
        conn.execute(
            "INSERT INTO control(id,config,checksum,clock) VALUES(1,?,?,?)",
            (encode(config), digest(config), start),
        )
    return grants


def _write(conn, query, *params):
    if conn.execute(query, params).rowcount != 1:
        raise AdmissionRejected("test authority did not record transition")


@dataclass
class _Session:
    conn: sqlite3.Connection
    study: FrozenDelivery
    state: sqlite3.Row
    config: dict

    def review(self, *, allow_rejection=False):
        SyntheticReviewLedger._verify_conn(self.conn)
        row = self.conn.execute(
            """SELECT manifest,report FROM synthetic_reviews
            JOIN synthetic_review_reports USING(review_id) WHERE review_id=?""",
            (self.state["review"],),
        ).fetchone()
        if row is None:
            raise AdmissionRejected("missing delivery review")
        record = SyntheticReviewLedger._decode(row[0])
        expected, report = review_deliveries(self.study, now=record.created_at)
        if (
            record != expected
            or row[1] != report
            or not self.config["start"] <= timestamp(record.created_at) <= self.state["clock"]
        ):
            raise AdmissionRejected("report differs from independent reconstruction")
        if not allow_rejection and (
            record.decision != ReviewDecision.INCONCLUSIVE
            or SyntheticReviewLedger._veto(self.conn, record)
        ):
            raise AdmissionRejected("delivery veto")
        return record

    def replayed(self):
        record = self.review()
        replay = replay_deliveries(self.conn, self.study, verify_only=True)
        if not replay.complete:
            raise AdmissionRejected("incomplete replay")
        return record, replay

    def exposure(self, artifact):
        # Resolve the authoritative attempt by frozen scope. Never let
        # the worker copy choose the row or the fields used for verification.
        window = self.config["window"]
        actual = self.conn.execute(
            "SELECT * FROM execution.blind_attempt WHERE blind_scope_digest=?",
            (window["blind_scope_digest"],),
        ).fetchone()
        if not actual or not actual["completed_at"]:
            raise AdmissionRejected("missing synthetic execution")
        attempt = actual["attempt_id"]
        result = {
            key: actual[key]
            for key in ("attempt_id", "status", "outcome", "failure_category", "evidence_digest")
        }
        try:
            checked = parse_blind_result(
                encode({"schema": 1, **result}), expected_attempt_id=attempt
            )
        except BlindResultRejected as exc:
            raise AdmissionRejected("invalid execution result") from exc
        # A canonical byte comparison also rejects partial, duplicate or
        # additional keys, malformed JSON and values with the wrong type.
        expected = {
            **window,
            **asdict(checked),
            "candidate_id": artifact.candidate,
            "submission_digest": digest(asdict(artifact)),
        }
        if (
            self.state["worker"] != encode(asdict(checked))
            or checked.status != "COMPLETED"
            or checked.outcome != "SUPPORTED_ON_FIXTURE"
            or any(actual[k] != v for k, v in expected.items())
        ):
            raise AdmissionRejected("missing or unsuccessful worker receipt")
        for table, key in (
            ("blind_attempt", "attempt_id"),
            ("synthetic_blind_exposure", "exposure_id"),
        ):
            rows = self.conn.execute(
                f"""SELECT * FROM execution.{table} WHERE lineage_id=:lineage_id
                AND series_id=:series_id AND starts<:stops AND stops>:starts""",
                window,
            ).fetchall()
            if (
                len(rows) != 1
                or rows[0][key] != attempt
                or rows[0]["starts"] != window["starts"]
                or rows[0]["stops"] != window["stops"]
                or (key == "exposure_id" and rows[0]["kind"] != "data_seen")
            ):
                raise AdmissionRejected("invalid exposure history")
        return expected

    def preflight(self):
        study = self.study
        record, replay = self.replayed()
        artifact = artifact_for(study)
        outer = study.outer()
        if len(outer) < 2 or any(o["version"] != artifact.version for o in outer):
            raise AdmissionRejected("two disjoint windows of the same version required")
        trades, net, dd = self.config["thresholds"]
        stress = []
        for fold, row in zip(study.folds, outer, strict=True):
            # Independently stress market depth and coverage at every fill.
            minimum_reserve = study.plan.initial_cash
            for day, settled in zip(fold["outer"], row["evidence"]["settlements"], strict=True):
                minimum_reserve = min(minimum_reserve, settled["equity"] - 2 * settled["margin"])
                fills = Counter(leg["contract"] for leg in settled["legs"])
                if minimum_reserve < 0 or any(
                    n * 2 > study.tape.book[day][c]["volume"] for c, n in fills.items()
                ):
                    raise AdmissionRejected("thin delivery depth or margin stress")
            stress.append({"minimum_double_margin_reserve": minimum_reserve})
            for step, factor in ((0, 1), (1, 1), (0, 2)):
                if step or factor != 1:
                    stream = events(
                        study.tape,
                        fold["outer"],
                        artifact.threshold_bps + step,
                        artifact.holding,
                        artifact.initial_cash,
                        fee_factor=factor,
                    )
                    m = metrics([e["settlement"] for e in stream])
                    stress.append(m)
                else:
                    m = row["evidence"]["metrics"]
                if (
                    m["completed_trades"] < trades
                    or Fraction(m["net_return"]) * 10000 < net
                    or Fraction(m["max_drawdown"]) * 10000 > dd
                ):
                    raise AdmissionRejected("futures test threshold not met")
        facts = {
            Gate.G1: [study.pid, study.manifest, self.config["thresholds"], POLICY],
            Gate.G2: asdict(artifact),
            Gate.G3: [o["evidence"]["metrics"] for o in outer],
            Gate.G4: [o["window"] for o in outer],
            Gate.G5: stress,
            Gate.G7_A: replay.events,
        }
        return artifact, record, facts

    def bundle(self, issued):
        study = self.study
        artifact, record, facts = self.preflight()
        facts[Gate.G6] = self.exposure(artifact)
        if not timestamp(record.created_at) <= issued <= self.state["clock"]:
            raise AdmissionRejected("invalid issuance time")
        observed = datetime.fromisoformat(issued)
        expires = datetime.fromisoformat(self.config["expires"])
        partitions = (
            digest([study.pid, study.manifest["calendar_digest"]]),
            digest([f["train"] + f["validation"] for f in study.folds]),
            digest([f["outer"] for f in study.folds]),
            self.config["window"]["blind_set_sha256"],
        )
        if len(set(partitions)) != 4:
            raise AdmissionRejected("duplicate fixture partitions")
        candidate = digest(
            [
                SCOPE,
                asdict(artifact),
                study.identity,
                partitions,
                self.config["thresholds"],
                study.manifest["engine"],
                self.config["binding"],
                POLICY,
            ]
        )

        def receipt(gate, evidence):
            issuer = "SYNTH-FUTURES-" + ISSUERS[gate].removeprefix("SYNTH-")
            partition = candidate if gate == Gate.R else partitions[PART[gate]]
            return TestReceipt(
                gate,
                evidence,
                issuer,
                SCOPE,
                candidate,
                partition,
                observed,
                expires,
                digest([candidate, gate, evidence, issued]),
            )

        prerequisites = tuple(receipt(k, digest([k, facts[k]])) for k in Gate if k != Gate.R)
        gates = tuple(
            GateEvidence(r.gate, Finding.PASS, candidate, digest(asdict(r)), observed, expires)
            for r in prerequisites
        )
        # The final slot covers the structural checks only. Do not mint a
        # passing R record from an inconclusive, non-blind synthetic audit.
        root = prerequisite_digest(gates)
        receipts = (
            *prerequisites,
            receipt(Gate.R, digest([SCOPE, root, record.evidence_digest, POLICY])),
        )
        return FuturesBundle(SCOPE, study.candidate, artifact.version, record.review_id, receipts)


def _status(complete):
    return {"scope": SCOPE, "complete": complete, "formal_qualification": False, "active_r": None}


class FuturesLab:
    def __init__(self, database, protocol_id, panel):
        self.files = _files(database, protocol_id)
        self.pid = protocol_id
        self.panel = panel

    @contextmanager
    def _operation(
        self, now, role=None, grant=None, *, control=False, inspect=False, execution=False
    ):
        db, authority, history, worker = self.files
        if _files(db, self.pid) != self.files:
            raise AdmissionRejected("invalid files")
        binding = _binding(self.files)
        at = timestamp(now)
        with closing(sqlite3.connect(authority)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute("ATTACH DATABASE ? AS history", (str(history),))
            if execution:
                conn.execute("ATTACH DATABASE ? AS execution", (str(worker),))
            conn.execute("BEGIN IMMEDIATE")
            state = conn.execute("SELECT * FROM control").fetchone()
            config = json.loads(state["config"])
            if (
                digest(config) != state["checksum"]
                or config["scope"] != SCOPE
                or config["policy"] != digest(POLICY)
                or config["binding"] != binding
                or at < state["clock"]
            ):
                raise AdmissionRejected("stale clock or invalid test authority")
            if role and (
                type(grant) is not bytes
                or not secrets.compare_digest(sha256(grant).hexdigest(), config["roles"][role])
            ):
                raise AdmissionRejected("wrong futures role")
            expired = at >= config["expires"]
            _write(conn, "UPDATE control SET clock=?,revoked=MAX(revoked,?)", at, int(expired))
            if expired or state["revoked"] or (state["stopped"] and not control):
                if inspect:
                    yield None
                    return
                conn.commit()
                raise AdmissionRejected("expired, withdrawn or stopped")
            conn.execute("SAVEPOINT work")
            try:
                study = FrozenDelivery(db, self.pid, self.panel)
                same(study.identity, config["identity"])
                yield _Session(
                    conn, study, conn.execute("SELECT * FROM control").fetchone(), config
                )
            except Exception:
                conn.execute("ROLLBACK TO work")
                conn.commit()
                raise

    def audit(self, grant, *, now):
        with self._operation(now, "audit", grant) as op:
            if op.state["review"]:
                return op.review(allow_rejection=True)
            record, report = review_deliveries(op.study, now=now)
        # T24 owns the journal transaction. Reacquire and check the live scope
        # before binding the immutable entry, including after an interrupted append.
        ledger = SyntheticReviewLedger(self.files[1])
        try:
            prior = ledger.get(record.review_id)
        except KeyError:
            ledger.append(record, report=report)
        else:
            record = prior
        with self._operation(now, "audit", grant) as op:
            _write(op.conn, "UPDATE control SET review=?", record.review_id)
            op.state = op.conn.execute("SELECT * FROM control").fetchone()
            return op.review(allow_rejection=True)

    def replay(self, grant, *, now, lease, limit=None):
        with self._operation(now, "replay", grant) as op:
            if type(lease) is not int or lease != op.state["lease"]:
                raise AdmissionRejected("stale replay lease")
            op.review()
            return replay_deliveries(op.conn, op.study, limit=limit)

    def stop(self, grant, *, now):
        with self._operation(now, "control", grant, control=True) as op:
            if not op.state["stopped"]:
                _write(op.conn, "UPDATE control SET stopped=1,lease=lease+1")

    def resume(self, grant, *, now):
        with self._operation(now, "control", grant, control=True) as op:
            if not op.state["stopped"]:
                raise AdmissionRejected("not stopped")
            _write(op.conn, "UPDATE control SET stopped=0")
            return op.state["lease"]

    def invalidate(self, grant, *, now):
        with self._operation(now, "control", grant, control=True) as op:
            _write(op.conn, "UPDATE control SET revoked=1")

    def artifact(self, grant, *, now):
        with self._operation(now, "worker", grant) as op:
            return op.preflight()[0]

    def worker(self, grant, artifact, fixture, *, now):
        with self._operation(now, "worker", grant) as op:
            expected, _, _ = op.preflight()
            if type(artifact) is not FuturesArtifact or artifact != expected:
                raise AdmissionRejected("unknown futures artifact")
            same(asdict(artifact), asdict(expected))
            scope = synthetic_set(op.study, fixture)
            same(_scope(scope), op.config["window"])
            if op.state["worker"]:
                raise BlindExecutionRejected("synthetic exposure consumed")
            result = _dispatch(BlindExecutionService(self.files[-1]), scope, expected, fixture)
            _write(op.conn, "UPDATE control SET worker=?", encode(asdict(result)))
            return result

    def bundle(self, grant, *, now):
        with self._operation(now, "issuer", grant, execution=True) as op:
            issued = op.state["issued"] or timestamp(now)
            bundle = op.bundle(issued)
            _write(op.conn, "UPDATE control SET issued=?", issued)
            return bundle

    def publish(self, bundle, *, now, target=SCOPE):
        with self._operation(now, execution=True) as op:
            if (
                target != SCOPE
                or not op.state["issued"]
                or type(bundle) is not FuturesBundle
                or type(bundle.receipts) is not tuple
                or any(
                    type(r) is not TestReceipt or type(r.gate) is not Gate for r in bundle.receipts
                )
            ):
                raise AdmissionRejected("unverified futures test evidence")
            verified = op.bundle(op.state["issued"])
            if bundle != verified:
                raise AdmissionRejected("unverified futures test evidence")
            # Equal instants may carry different offsets. Persist the very
            # representation reconstructed by status(), not a caller's spelling.
            value = digest(asdict(verified))
            if op.state["published"] not in (None, value):
                raise AdmissionRejected("publication conflict")
            _write(op.conn, "UPDATE control SET published=?", value)
            if op.conn.execute("SELECT published FROM control").fetchone()[0] != value:
                raise AdmissionRejected("unconfirmed publication")
            return _status(True)

    def status(self, *, now):
        with self._operation(now, inspect=True, execution=True) as op:
            if not op or not op.state["published"]:
                return _status(False)
            try:
                bundle = op.bundle(op.state["issued"])
            except AdmissionRejected:
                return _status(False)
            return _status(digest(asdict(bundle)) == op.state["published"])
