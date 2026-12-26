"""Host-only T40 synthetic isolation check. Not a real-data or qualification path."""

import re
import secrets
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict, replace
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
from threading import Barrier

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from poc.audit.futures_account import digest
from poc.audit.futures_frozen import FrozenDelivery
from poc.security import futures_worker
from poc.security.blind_execution import (
    BlindExecutionRejected,
    BlindExecutionService,
    parse_blind_result,
)
from poc.security.blind_v2 import disclose
from scripts.futures_e2e_fixture import _panels
from scripts.t40_isolation_common import offline, read, require, save
from scripts.t40_isolation_research import approved
from scripts.t40_isolation_worker import CASES, fixture, request

EVIDENCE = ROOT / "artifacts/v33/T40/worker-261226-0840"


def run_root(name):
    offline()
    require(re.fullmatch(r"live[0-9]{2}", name), "invalid run name")
    root = EVIDENCE / name
    require(root.resolve() == root and root.is_dir(), "dedicated run required")
    return root


def stage(root):
    # T29's pure Python runtime. Neither fixture generation nor the evaluator
    # entry is part of the shared mount. Only project Python files are staged.
    import sqlalchemy
    import typing_extensions

    require(sqlalchemy.__version__ == "2.1.9", "runtime version")
    package = Path(sqlalchemy.__file__).parent
    sources = {p.relative_to(package.parent): p for p in package.rglob("*.py")}
    sources[Path("typing_extensions.py")] = Path(typing_extensions.__file__)
    tracked = (
        subprocess.check_output(["git", "ls-files", "-z", "poc/*.py"], cwd=ROOT)
        .decode()
        .split("\0")
    )
    for name in [
        *filter(None, tracked),
        "scripts/run_autonomous_research.py",
        "scripts/stock_e2e_fixture.py",
        "scripts/futures_e2e_fixture.py",
        "scripts/t40_isolation_common.py",
        "scripts/t40_isolation_research.py",
        "config/evaluation_defaults.json",
    ]:
        sources[Path(name)] = ROOT / name
    inventory = {}
    for rel, src in sources.items():
        require(
            not rel.is_absolute()
            and ".." not in rel.parts
            and src.absolute() == src.resolve()
            and src.is_file(),
            "invalid runtime",
        )
        dst = root / "runtime" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        body = src.read_bytes()
        with dst.open("xb") as f:
            f.write(body)
        inventory[rel.as_posix()] = sha256(body).hexdigest()
    save(root / "sources.json", inventory)
    script = Path("scripts/t40_isolation_worker.py")
    (root / "auditor/scripts").mkdir(parents=True)
    with (root / "auditor" / script).open("xb") as f:
        f.write((ROOT / script).read_bytes())
    prepare(root)


def prepare(root):
    (root / "research").mkdir()
    (root / "disclosures").mkdir()
    delivery = _panels("roll")[1].deliveries[0]
    for i, case in enumerate(CASES):
        for folder in ("input", "blind", "output"):
            (root / case / folder).mkdir(parents=True)
        folder = root / case / "blind"
        with (folder / "marker").open("xb") as f:
            f.write(secrets.token_hex(32).encode("ascii"))
        start = date(2026, 3, 2) + timedelta(weeks=i)
        save(
            folder / "fixture.json",
            {
                "market": "FUTURES",
                "source": "SYNTHETIC",
                "delivery": asdict(delivery),
                "days": [start + timedelta(days=j) for j in range(5)],
                "prices": [110 + secrets.randbelow(6) for _ in range(5)],
            },
        )


def binding(root, case):
    published = read(root / "research/candidate.json")
    study = FrozenDelivery(
        root / "research/futures-trials.db", published["protocol"], _panels("roll")[1]
    )
    study.verify()
    item = futures_worker.artifact_for(study)
    require(
        study.identity == published["ledger"]
        and item.version == published["version"]
        and published["market"] == "FUTURES"
        and published["worker"] == "MissionService"
        and published["rounds"] == 2
        and published["stock_denied"] is True
        and published["model_calls"] == 0,
        "unbound research",
    )
    data = futures_worker.synthetic_set(study, fixture(root / case / "blind"))
    return data, item


def delivered(item, case):
    return replace(item, market="STOCK") if case == "cross" else item


def reserve(root, case):
    data, item = binding(root, case)
    gate = BlindExecutionService(root / "authority.sqlite")
    barrier = Barrier(2, timeout=10)

    def claim(_):
        barrier.wait()
        try:
            return gate.reserve(
                data, candidate_id=item.candidate, submission_digest=digest(asdict(item))
            )
        except BlindExecutionRejected:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(claim, range(2)))
    require(claims.count(None) == 1, "reservation race")
    auth = next(c for c in claims if c)
    folder = root / case
    verify_ledger(root, data, auth, "RESERVED", None)
    save(folder / "claim.json", {"attempt": auth.attempt_id, "winners": 1, "contenders": 2})
    save(folder / "input/claim.json", asdict(auth))
    save(folder / "input/candidate.json", asdict(delivered(item, case)))


def verify_ledger(root, data, auth, status, result):
    with closing(
        sqlite3.connect((root / "authority.sqlite").as_uri() + "?mode=ro", uri=True)
    ) as db:
        rows = db.execute(
            "SELECT attempt_id,authorization_id,lineage_id,protocol_id,candidate_id,"
            "submission_digest,blind_set_sha256,blind_scope_digest,status,outcome,failure_category,evidence_digest "
            "FROM blind_attempt WHERE blind_set_id=?",
            (data.blind_set_id,),
        ).fetchall()
        expected = (
            (result.outcome, result.failure_category, result.evidence_digest)
            if result
            else (None,) * 3
        )
        require(
            rows
            == [
                (
                    auth.attempt_id,
                    auth.authorization_id,
                    data.lineage_id,
                    data.protocol_id,
                    auth.candidate_id,
                    auth.submission_digest,
                    data.sha256,
                    data.scope_digest,
                    status,
                    *expected,
                )
            ],
            "ledger",
        )
        require(
            db.execute(
                "SELECT exposure_id,kind FROM synthetic_blind_exposure "
                "WHERE lineage_id=? AND series_id=? AND starts=? AND stops=?",
                (
                    data.lineage_id,
                    data.window.series_id,
                    data.window.start.isoformat(),
                    data.window.stop.isoformat(),
                ),
            ).fetchall()
            == [(auth.attempt_id, "data_seen")],
            "exposure",
        )
        require(
            db.execute(
                "SELECT session,snapshot FROM blind_sample WHERE attempt_id=? ORDER BY session",
                (auth.attempt_id,),
            ).fetchall()
            == [(t.isoformat(), ref) for t, ref in zip(data.sessions, data.refs, strict=True)],
            "coverage",
        )


def reconcile(root, case):
    data, item = binding(root, case)
    folder = root / case
    output = folder / "output"
    auth, artifact = request(folder / "input")
    require(
        auth.attempt_id == read(folder / "claim.json")["attempt"]
        and auth.window == data.window
        and auth.blind_set_id == data.blind_set_id
        and auth.candidate_id == item.candidate
        and auth.submission_digest == digest(asdict(item))
        and artifact == delivered(item, case),
        "unbound request",
    )
    verify_ledger(root, data, auth, "RESERVED", None)
    names = {p.name for p in output.iterdir()}
    require((output / "consumed").read_bytes() == auth.attempt_id.encode("ascii"), "attempt marker")
    expected = {"normal": "COMPLETED", "cross": "FAILED", "interrupted": "RESERVED"}[case]
    db = root / "authority.sqlite"
    result = None
    if case == "interrupted":
        require(names == {"consumed"}, "uncertain output")
    else:
        require(names == {"consumed", "result"}, "unexpected output")
        result = parse_blind_result(
            (output / "result").read_bytes(), expected_attempt_id=auth.attempt_id
        )
        if case == "cross":
            require(
                result.status == "NOT_EVALUATED"
                and result.failure_category == "EVAL_REJECTED"
                and result.evidence_digest == digest([auth.attempt_id, "STOCK"]),
                "stock result",
            )
        else:
            require(result.status == "COMPLETED", "missing computation")
        BlindExecutionService(db).complete(auth, result)
    alias = replace(
        data,
        window=replace(data.window, series_id="SYNTH-OTHER"),
        lineage_id="SYNTH-OTHER",
        blind_set_id="SYNTH-ALIAS",
        protocol_id="SYNTH-OTHER",
        sha256="0" * 64,
    )
    delta = timedelta(days=1)
    overlap = replace(
        alias,
        sessions=tuple(t + delta for t in data.sessions),
        refs=tuple(digest(["new", r]) for r in data.refs),
        window=replace(
            alias.window, start=data.window.start + delta, stop=data.window.stop + delta
        ),
    )
    for retry in (data, alias, overlap):
        try:
            BlindExecutionService(db).reserve(
                retry, candidate_id="SYNTH-NEW", submission_digest="a" * 64
            )
        except BlindExecutionRejected:
            continue
        raise ValueError("repeat consumption")
    verify_ledger(root, data, auth, expected, result)
    save(
        folder / "audit.json",
        {
            "claims": 1,
            "exposures": 1,
            "repeat_denials": 3,
            "ledger": expected,
            "samples": len(data.sessions),
            "version": item.version,
            "scope_digest": data.scope_digest,
        },
    )
    if result:
        save(folder / "disclosure.json", disclose(result))
    if case == "interrupted":
        public = {k: read(root / k / "disclosure.json") for k in ("normal", "cross")}
        approved(public)
        save(root / "disclosures/outcomes.json", public)


def check_stores(root):
    markers = [(root / c / "blind/marker").read_bytes() for c in CASES]
    paths = [p for p in (root / "research").rglob("*") if p.is_file()]
    require(
        {"tasks.db", "futures-trials.db", "denial.json", "candidate.json"}
        <= {p.name for p in paths},
        "research evidence",
    )
    paths.extend(root.glob("*/output/*"))
    paths.extend(root.glob("*/disclosure.json"))
    paths.append(root / "disclosures/outcomes.json")
    for p in paths:
        require(
            p.is_file() and p.absolute() == p.resolve() and p.stat().st_nlink == 1, "unsafe output"
        )
        raw = p.read_bytes()
        require(not any(m in raw for m in markers), "marker in output")
    with closing(
        sqlite3.connect((root / "authority.sqlite").as_uri() + "?mode=ro", uri=True)
    ) as db:
        for table, count in (
            ("blind_attempt", 3),
            ("synthetic_blind_exposure", 3),
            ("blind_sample", 15),
        ):
            require(
                db.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (count,), "claim count"
            )
    return len(paths)


def inspect_run(root):
    public = read(root / "disclosures/outcomes.json")
    approved(public)
    require(public == read(root / "research/reviewed.json"), "different disclosure")
    identities = [
        read(root / "research" / (case + "-identity.json")) for case in ("research", "review")
    ]
    require(
        all(r["uid"] == 10002 and "/aqs-blind" in r["excluded_paths"] for r in identities),
        "research identity",
    )
    runtime = root / "runtime"
    manifest = read(root / "sources.json")
    actual = {
        p.relative_to(runtime).as_posix(): sha256(p.read_bytes()).hexdigest()
        for p in runtime.rglob("*")
        if p.is_file()
    }
    require(
        manifest == actual
        and "scripts/t40_isolation_worker.py" not in actual
        and "scripts/t40_isolation.py" not in actual,
        "runtime changed",
    )
    require(
        (root / "auditor/scripts/t40_isolation_worker.py").read_bytes()
        == (ROOT / "scripts/t40_isolation_worker.py").read_bytes(),
        "worker changed",
    )
    save(
        root / "observed.json",
        {
            "research": read(root / "research/candidate.json"),
            "identities": identities,
            "stores_checked": check_stores(root),
            "audit": {c: read(root / c / "audit.json") for c in CASES},
            "markers_absent": True,
            "public": public,
            "G6": "NOT_RUN",
            "qualification": "NOT_RUN",
        },
    )


if __name__ == "__main__":
    op, name, *rest = sys.argv[1:]
    root = run_root(name)
    if op in ("reserve", "reconcile"):
        require(len(rest) == 1 and rest[0] in CASES, "fixture")
        {"reserve": reserve, "reconcile": reconcile}[op](root, rest[0])
    else:
        require(not rest, "unexpected input")
        {"stage": stage, "inspect": inspect_run}[op](root)
