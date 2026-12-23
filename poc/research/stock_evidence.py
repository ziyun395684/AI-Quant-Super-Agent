"""T30 synthetic stock evidence. Only digests of simulated partitions are accepted."""

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from hashlib import sha256

from poc.research.lab_strategy import encode
from poc.research.synthetic_admission import Finding, Gate, GateEvidence, prerequisite_digest

SCOPE = "LAB_OFFLINE_STOCK_TEST_ONLY"
ISSUERS = {
    Gate.G1: "SYNTH-PROTOCOL",
    Gate.G2: "SYNTH-DATA-SAFETY",
    Gate.G3: "SYNTH-ACCOUNT",
    Gate.G4: "SYNTH-ROLLING",
    Gate.G5: "SYNTH-STRESS",
    Gate.G6: "SYNTH-ISOLATION",
    Gate.G7_A: "SYNTH-REPLAY",
    Gate.R: "SYNTH-INDEPENDENT-R",
}
# Stages name their protocol inputs. A historical replay uses the same OOS
# closes as the backtest. G6 is an opaque synthetic reference, never that OOS.
PART = {Gate.G1: 0, Gate.G2: 0, Gate.G3: 2, Gate.G4: 1, Gate.G5: 1, Gate.G6: 3, Gate.G7_A: 2}
REFERENCES = {
    Gate.G1: ("mechanism", "alternative", "research_value", "falsifier", "benchmark"),
    Gate.G2: ("license", "point_in_time", "universe", "rules", "code", "safety"),
    Gate.G3: ("ledger", "engine", "fees", "policy"),
    Gate.G4: ("rolling_windows", "boundaries", "results"),
    Gate.G5: ("cost_stress", "parameters_stress", "liquidity", "extremes", "statistics"),
    Gate.G6: ("authorization", "isolated_execution", "minimal_disclosure"),
    Gate.G7_A: ("ledger", "independent_clock", "recovery", "reconciliation"),
    Gate.R: ("coverage", "audit_version", "policy"),
}


def digest(data):
    return sha256(encode(data)).hexdigest()


def _reference(value):
    return type(value) is str and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def timestamp(at):
    if type(at) is not datetime or at.utcoffset() is None:
        raise ValueError("aware evidence timestamp required")
    return at.astimezone(UTC).isoformat(timespec="microseconds")


@dataclass(frozen=True, slots=True)
class StockManifest:
    asset_id: str
    protocol: str
    code: str
    parameters: str
    rules: str
    fees: str
    engine: str
    policy: str
    audit_version: str
    snapshots: tuple[str, ...]  # train, rolling validation, historical OOS, isolated test
    thresholds: tuple[int, int, int] | None  # min trades, min net bps, max drawdown bps

    @property
    def digest(self):
        return digest(asdict(self))

    def validate(self):
        if type(self.asset_id) is not str or self.asset_id.startswith(
            ("SYNTH-LAB-", "SYNTH-FUTURES-", "SYNTH-ARCHIVE-")
        ):
            raise ValueError("unqualified source cannot provision a stock authority")
        if self.asset_id in ISSUERS.values():
            raise ValueError("candidate cannot act as its own issuer")
        for key in (
            "protocol",
            "code",
            "parameters",
            "rules",
            "fees",
            "engine",
            "policy",
            "audit_version",
        ):
            if not _reference(getattr(self, key)):
                raise ValueError("missing frozen version")
        if (
            type(self.snapshots) is not tuple
            or len(self.snapshots) != 4
            or not all(map(_reference, self.snapshots))
            or len(set(self.snapshots)) != 4
        ):
            raise ValueError("four distinct stock partition references required")
        if (
            type(self.thresholds) is not tuple
            or len(self.thresholds) != 3
            or any(type(n) is not int for n in self.thresholds)
            or self.thresholds[0] <= 0
            or self.thresholds[1] <= 0
            or not 0 <= self.thresholds[2] <= 10000
        ):
            raise ValueError("explicit test thresholds required")


@dataclass(frozen=True, slots=True)
class StockReceipt:
    gate: Gate
    candidate: str
    partition: str
    issuer: str
    scope: str
    issued_at: datetime
    expires_at: datetime
    revoke_id: str
    facts: tuple[tuple[str, str | int], ...]
    finding: Finding = Finding.PASS

    def document(self):
        return {
            **asdict(self),
            "issued_at": timestamp(self.issued_at),
            "expires_at": timestamp(self.expires_at),
        }

    def evidence(self):
        return GateEvidence(
            self.gate,
            self.finding,
            self.candidate,
            digest(self.document()),
            self.issued_at,
            self.expires_at,
        )

    def validate(self, manifest, now):
        if (
            type(self.gate) is not Gate
            or self.finding is not Finding.PASS
            or self.candidate != manifest.digest
            or self.scope != SCOPE
            or self.issuer != ISSUERS[self.gate]
            or not _reference(self.revoke_id)
            or self.partition
            != (manifest.digest if self.gate == Gate.R else manifest.snapshots[PART[self.gate]])
            or not self.issued_at <= now < self.expires_at
        ):
            raise ValueError("incorrect stock receipt authority, identity or validity")
        expected = REFERENCES[self.gate]
        facts = dict(self.facts)
        if len(facts) != len(self.facts) or not all(_reference(facts.get(k)) for k in expected):
            raise ValueError("missing or ambiguous gate references")
        for name in ("code", "rules", "engine", "fees", "policy", "audit_version"):
            if name in expected and facts[name] != getattr(manifest, name):
                raise ValueError("gate references another frozen version")
        numeric = {
            Gate.G3: {"trades", "net_bps", "drawdown_bps", "fee_ticks"},
            Gate.G4: {"folds", "independent_samples"},
            Gate.G5: {"open_risks", "failed_checks"},
            Gate.G6: {"exposures"},
            Gate.G7_A: {"unmatched"},
            Gate.R: {"vetoes"},
        }.get(self.gate, set())
        if set(facts) != set(expected) | numeric or any(type(facts[k]) is not int for k in numeric):
            raise ValueError("incomplete gate measurements")
        trades, net, drawdown = manifest.thresholds
        if (
            self.gate == Gate.G3
            and (
                facts["trades"] < trades
                or facts["net_bps"] < net
                or not 0 <= facts["drawdown_bps"] <= drawdown
                or facts["fee_ticks"] < 0
            )
            or self.gate == Gate.G4
            and (facts["folds"] < 2 or facts["independent_samples"] < 2)
            or self.gate == Gate.G5
            and (facts["open_risks"] or facts["failed_checks"])
            or self.gate == Gate.G6
            and facts["exposures"] != 1
            or self.gate == Gate.G7_A
            and facts["unmatched"]
            or self.gate == Gate.R
            and facts["vetoes"]
        ):
            raise ValueError("stock gate or threshold not satisfied")


@dataclass(frozen=True, slots=True)
class StockBundle:
    manifest: StockManifest
    receipts: tuple[StockReceipt, ...]

    @property
    def prerequisites(self):
        return tuple(r.evidence() for r in self.receipts if r.gate != Gate.R)

    @property
    def review_id(self):
        return "SYNTH-R-" + digest(self.document())[:40].upper()

    def document(self):
        return {
            "manifest": asdict(self.manifest),
            "receipts": [r.document() for r in self.receipts],
        }

    @classmethod
    def decode(cls, data):
        m = data["manifest"]
        manifest = StockManifest(
            **{**m, "snapshots": tuple(m["snapshots"]), "thresholds": tuple(m["thresholds"])}
        )
        return cls(
            manifest,
            tuple(
                StockReceipt(
                    **{
                        **r,
                        "gate": Gate(r["gate"]),
                        "finding": Finding(r["finding"]),
                        "issued_at": datetime.fromisoformat(r["issued_at"]),
                        "expires_at": datetime.fromisoformat(r["expires_at"]),
                        "facts": tuple(map(tuple, r["facts"])),
                    }
                )
                for r in data["receipts"]
            ),
        )

    def validate(self, now):
        self.manifest.validate()
        if type(self.receipts) is not tuple or any(
            type(r) is not StockReceipt for r in self.receipts
        ):
            raise ValueError("typed stock receipts required")
        gates = {r.gate: r for r in self.receipts}
        if (
            set(gates) != set(Gate)
            or len(self.receipts) != len(Gate)
            or len({r.revoke_id for r in self.receipts}) != len(Gate)
        ):
            raise ValueError("one uniquely revocable receipt per gate required")
        for r in self.receipts:
            r.validate(self.manifest, now)
        approval = gates[Gate.R]
        if (
            any(r.issued_at > approval.issued_at for r in self.receipts)
            or dict(approval.facts)["coverage"] != prerequisite_digest(self.prerequisites)
            or dict(gates[Gate.G7_A].facts)["ledger"] != dict(gates[Gate.G3].facts)["ledger"]
        ):
            raise ValueError("review or replay does not cover the prerequisites")
        return approval


def stock_store(conn):
    """Fail closed if only half of the dedicated database marker survives."""
    marker = conn.execute("PRAGMA application_id").fetchone()[0] == 0x41515333
    table = conn.execute("SELECT 1 FROM sqlite_master WHERE name='stock_test_scope'").fetchone()
    if marker != bool(table):
        raise ValueError("incomplete stock test store")
    return marker
