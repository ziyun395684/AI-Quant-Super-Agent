"""T29 synthetic host. Intended entry is the isolated PowerShell runner, never a user library."""

import json
import os
import secrets
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from threading import Barrier

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, "/t29" if ROOT == Path("/audit") else str(ROOT))

from poc.data.synthetic_ohlcv import FrozenOHLCV, FrozenOHLCVStore
from poc.replay.synthetic_matching import SyntheticBar
from poc.research.local_strategy_registry import LocalStrategyRegistry
from poc.security import blind_v2, blind_worker
from poc.security.blind_execution import (
    BlindExecutionRejected,
    BlindExecutionService,
    BlindSet,
    build_run_manifest,
    encode_run_manifest,
    parse_blind_result,
    write_blind_set,
)
from poc.security.synthetic_audit_submission import SyntheticAuditSubmissions
from poc.security.synthetic_blind_exposure import SyntheticBlindWindow

CASES = ("normal", "invalid", "interrupted")


def require(condition, label):
    if not condition:
        raise ValueError(label)


def save(path, data):
    with path.open("x", encoding="utf-8") as file:
        json.dump(data, file, sort_keys=True, indent=2, default=str)


def read(path):
    return json.loads(path.read_bytes())


def stage(root):
    # Copy only tracked Python sources and pure Python dependencies. No shared
    # site-packages, workspace, host home or data directories are mounted.
    import sqlalchemy
    import typing_extensions

    require(sqlalchemy.__version__ == "2.1.9", "unverified runtime version")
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
        "scripts/mission_worker_host.py",
        "scripts/run_autonomous_research.py",
        "scripts/t29_research_worker.py",
        "poc/security/blind_v2.py",
        "config/evaluation_defaults.json",
    ]:
        sources[Path(name)] = ROOT / name
    inventory = {}
    for rel, src in sources.items():
        require(
            not src.is_symlink()
            and src.is_file()
            and not rel.is_absolute()
            and ".." not in rel.parts,
            "source",
        )
        dst = root / "runtime" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        body = src.read_bytes()
        with dst.open("xb") as file:
            file.write(body)
        inventory[rel.as_posix()] = sha256(body).hexdigest()
    save(root / "sources.json", inventory)
    (root / "research").mkdir()
    (root / "disclosures").mkdir()
    (root / "auditor" / "scripts").mkdir(parents=True)
    (root / "auditor" / "scripts" / "t29_blind_domain.py").write_bytes(Path(__file__).read_bytes())
    symbol = secrets.token_hex(8).upper()
    base_price = 1000 + secrets.randbelow(500)
    for index, case in enumerate(CASES):
        audit = root / case
        for name in ("input", "blind", "output"):
            (audit / name).mkdir(parents=True)
        database = audit / "blind" / "blind.sqlite"
        first = datetime(2026, 11, 2, 7, tzinfo=UTC) + timedelta(days=index * 10)
        sessions = tuple(first + timedelta(days=j) for j in range(8))
        store = FrozenOHLCVStore(database)
        refs = []
        for offset, session in enumerate(sessions):
            price = Decimal(base_price + offset * 13 + index + secrets.randbelow(9)) / 100
            bar = SyntheticBar("SYN_" + symbol, session, session, price, price, price, price, 10000)
            refs.append(store.save(FrozenOHLCV(1, session, session, bar, Decimal("0.01"))))
        tag = "SYNTH-T29-" + case.upper()
        write_blind_set(
            database,
            blind_set_id=tag,
            protocol_id=tag + "-P",
            symbol=symbol,
            sessions=sessions,
            refs=tuple(refs),
        )
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("CREATE TABLE fixture_marker(marker TEXT NOT NULL)")
            db.execute("INSERT INTO fixture_marker VALUES (?)", (secrets.token_hex(32),))
    print("synthetic staging ready", len(inventory))


def synthetic_scope(folder):
    database = folder / "blind" / "blind.sqlite"
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        (raw,) = db.execute("SELECT manifest FROM blind_set").fetchall()
    doc = json.loads(raw[0])
    times = tuple(datetime.fromisoformat(t) for t in doc["sessions"])
    window = SyntheticBlindWindow(
        "SYNTH-T29-STOCK", times[0].date(), times[-1].date() + timedelta(days=1)
    )
    return BlindSet(
        doc["blind_set_id"],
        "SYNTH-STOCK-" + doc["symbol"],
        doc["protocol_id"],
        window,
        sha256(database.read_bytes()).hexdigest(),
        doc["symbol"],
        times,
        tuple(doc["refs"]),
    )


def check_registry(root):
    db = root / "research" / "tasks.db"
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        matches = conn.execute(
            "SELECT strategy_id,version FROM local_strategy_artifacts_v2"
        ).fetchall()
        require(len(matches) == 1, "expected one compiled stock artifact")
    registry = LocalStrategyRegistry(db)
    return blind_v2.package(registry, registry.get_artifact_v2(*matches[0]))


def reserve(root, case):
    folder = root / case
    data = synthetic_scope(folder)
    code, params = check_registry(root)
    candidate, package, _ = blind_v2.submission(code, params)
    db = root / "authority.sqlite"
    token = SyntheticAuditSubmissions(db).freeze(data.protocol_id, candidate, package)
    gate = BlindExecutionService(db)
    start = Barrier(2, timeout=10)

    def attempt():
        start.wait()
        try:
            return gate.reserve(data, candidate_id=candidate, submission_digest=token)
        except BlindExecutionRejected:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(lambda _: attempt(), range(2)))
    require(claims.count(None) == 1, "reservation race")
    auth = next(item for item in claims if item)
    run = build_run_manifest(auth, code=code, parameters=params)
    for name, raw in (
        ("input_run", encode_run_manifest(run)),
        ("input_code", code),
        ("input_parameters", params),
    ):
        if case == "invalid" and name == "input_code":
            raw = b"invalid"
        with (folder / "input" / name).open("xb") as file:
            file.write(raw)
    # Authorization data and detailed results are never mounted into research.
    save(folder / "claim.json", {"winners": 1, "attempt": auth.attempt_id, "binding": token})
    print("one durable claim", case)


def evaluate(case):
    require(os.getuid() == 10001, "unexpected evaluator")
    blind_worker._run_v2(interrupt_after_compute=case == "interrupted")


def reconcile(root, case):
    from poc.security.blind_execution import BlindAuthorization

    folder = root / case
    data = synthetic_scope(folder)
    claim = read(folder / "claim.json")
    run = read(folder / "input" / "input_run")
    db = root / "authority.sqlite"
    gate = BlindExecutionService(db)
    key = claim["attempt"]
    require(key == run["attempt_id"] and run["blind_set_sha256"] == data.sha256, "scope mismatch")
    code, params = check_registry(root)
    candidate, package, _ = blind_v2.submission(code, params)
    digest = SyntheticAuditSubmissions(db).verify(data.protocol_id, candidate, package)
    require(digest == claim["binding"] == run["submission_digest"], "different artifact")
    auth = BlindAuthorization(
        key,
        run["authorization_id"],
        data.blind_set_id,
        data.lineage_id,
        data.protocol_id,
        candidate,
        digest,
        data.sha256,
        data.scope_digest,
        data.window,
    )
    require(run == build_run_manifest(auth, code=code, parameters=params), "altered inputs")
    names = {p.name for p in (folder / "output").iterdir()}
    expected = {"normal": "COMPLETED", "invalid": "FAILED", "interrupted": "RESERVED"}[case]
    if case == "interrupted":
        require(names == {"consumed"}, "uncertain publication")
    else:
        require(names == {"consumed", "output_result"}, "unexpected output")
        raw = (folder / "output" / "output_result").read_bytes()
        result = parse_blind_result(raw, expected_attempt_id=key)
        require(result.status == ("COMPLETED" if case == "normal" else "NOT_EVALUATED"), "status")
        gate.complete(auth, result)
        save(folder / "disclosure.json", blind_v2.disclose(result))
    alias = replace(
        data,
        window=replace(data.window, series_id="SYNTH-RENAMED"),
        lineage_id="SYNTH-OTHER",
        blind_set_id="SYNTH-ALIAS",
        protocol_id="SYNTH-OTHER",
        sha256="0" * 64,
    )
    for check in (
        data,
        alias,
        replace(
            alias,
            sessions=tuple(t + timedelta(days=2) for t in data.sessions),
            refs=tuple(sha256(t.isoformat().encode()).hexdigest() for t in data.sessions),
        ),
    ):
        try:
            BlindExecutionService(db).reserve(
                check, candidate_id="SYNTH-NEW", submission_digest="a" * 64
            )
        except BlindExecutionRejected:
            continue
        raise ValueError("repeated exposure")
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        require(
            conn.execute(
                "SELECT status FROM blind_attempt WHERE blind_set_id=?", (data.blind_set_id,)
            ).fetchall()
            == [(expected,)],
            "status",
        )
        require(
            conn.execute(
                "SELECT exposure_id FROM synthetic_blind_exposure WHERE exposure_id=?", (key,)
            ).fetchall()
            == [(key,)],
            "once",
        )
        require(
            conn.execute(
                "SELECT snapshot FROM blind_sample WHERE attempt_id=? ORDER BY session", (key,)
            ).fetchall()
            == [(ref,) for ref in data.refs],
            "stored sample",
        )
    save(
        folder / "audit.json",
        {
            "claims": 1,
            "exposures": 1,
            "repeat_denials": 3,
            "ledger": expected,
            "sample_count": len(data.refs),
        },
    )
    if case == "interrupted":
        save(
            root / "disclosures" / "outcomes.json",
            {name: read(root / name / "disclosure.json") for name in ("normal", "invalid")},
        )
    print(case, expected)


def inspect_outputs(root):
    markers = []
    blocks = set(read(root / "research" / "prompt-fingerprints.json")["blocks"])
    require(
        blocks
        and read(root / "research" / "reviewed.json")
        == read(root / "disclosures" / "outcomes.json"),
        "incomplete delivery",
    )
    for case in CASES:
        db = root / case / "blind" / "blind.sqlite"
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
            markers.append(
                json.loads(conn.execute("SELECT manifest FROM blind_set").fetchone()[0])[
                    "symbol"
                ].encode()
            )
            markers.append(conn.execute("SELECT marker FROM fixture_marker").fetchone()[0].encode())
    require(all(sha256(m[:16]).hexdigest() not in blocks for m in markers), "marker in model input")
    require(
        not (root / "runtime" / "scripts" / "t29_blind_domain.py").exists(), "generator in research"
    )
    identity = read(root / "research" / "identity.json")
    require(identity["worker"] == "MissionWorker" and identity["uid"] == 10002, "worker identity")
    files = [p for p in (root / "research").rglob("*") if p.is_file()]
    require(
        any(p.name == "memory.db" for p in files) and any(p.name == "denial.json" for p in files),
        "missing stores",
    )
    files.extend(root.glob("*/disclosure.json"))
    files.extend(root.glob("*/output/*"))
    for path in files:
        body = path.read_bytes()
        require(all(marker not in body for marker in markers), "fixture marker in output")
    save(
        root / "observed.json",
        {
            "research": identity,
            "stores_checked": len(files),
            "markers_absent": True,
            "G6": "NOT_RUN",
            "audit": [read(root / c / "audit.json") for c in CASES],
        },
    )


def main():
    require(
        os.getenv("LAB_OFFLINE") == "1"
        and os.getenv("AQS_PROFILE") == "LAB_OFFLINE"
        and not os.getenv("AQS_V33_LAB_HOST"),
        "LAB only",
    )
    action, *args = sys.argv[1:]
    if action == "evaluate":
        require(args[0] in CASES, "fixture")
        evaluate(args[0])
        return
    root = Path(args[0])
    require(not root.drive and not root.is_absolute() and ".." not in root.parts, "relative only")
    root = root.absolute()
    require(
        root.resolve() == root
        and root.is_relative_to(ROOT / "artifacts" / "v33" / "T29")
        and root.is_dir(),
        "private fixture root",
    )
    if action in ("reserve", "reconcile"):
        require(args[1] in CASES, "fixture")
        {"reserve": reserve, "reconcile": reconcile}[action](root, args[1])
    else:
        {"stage": stage, "inspect": inspect_outputs}[action](root)


if __name__ == "__main__":
    main()
