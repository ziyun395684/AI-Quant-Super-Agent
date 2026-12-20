"""Fixed R2-09 synthetic blind-domain and container-isolation probe.

Run from the project root with no arguments.  It proves one built-in synthetic
candidate path only: a read-only blind mount for the fixed worker, a research
container with no blind mount or network, controlled output, and refusal of a
second reservation for the same blind scope.  It is not a production blind-test
deployment or a formal G6 acceptance.
"""

from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from tempfile import mkdtemp
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from poc.data.synthetic_ohlcv import FrozenOHLCV, FrozenOHLCVStore
from poc.replay.synthetic_matching import SyntheticBar
from poc.research.local_strategy_forge import forge_strategy
from poc.security.blind_execution import (
    FAILURE_CATEGORIES,
    BlindExecutionRejected,
    BlindExecutionService,
    BlindSet,
    build_run_manifest,
    encode_run_manifest,
    parse_blind_result,
    write_blind_set,
)
from poc.security.sandbox_artifacts import (
    InputSlot,
    OutputSlot,
    SandboxArtifactManifest,
    SandboxRunScope,
)
from poc.security.sandbox_fixture_staging import FixtureStaging
from poc.security.synthetic_audit_submission import (
    SubmissionArtifacts,
    SyntheticAuditSubmissions,
)
from poc.security.synthetic_blind_exposure import SyntheticBlindWindow

CONTEXT = "desktop-linux"
IMAGE_TAG = "aqs-poc-blind-worker:r209"
BASE_IMAGE = "docker.io/library/python@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34"
MEMORY_FLOOR_KIB = 2 * 1024 * 1024
LABEL = "r209-blind-domain"
SHANGHAI = timezone(timedelta(hours=8))
SESSIONS = tuple(
    datetime(2026, 2, day, 15, tzinfo=SHANGHAI) for day in (2, 3, 4)
)
CLOSES = (Decimal("10.00"), Decimal("10.20"), Decimal("10.40"))
CANDIDATE_ID = "SYNTH-R209-CANDIDATE-001"
SUBMISSION_ID = "SYNTH-R209-SUBMISSION-001"
BLIND_SET_ID = "SYNTH-R209-BLIND-001"
LINEAGE_ID = "SYNTH-R209-LINEAGE-001"
PROTOCOL_ID = "SYNTH-R209-PROTO-001"
SERIES_ID = "SYNTH-R209-SERIES-001"
HEX_ID = re.compile(r"[0-9a-f]{64}")


class ProbeError(RuntimeError):
    pass


class ResourceBlocked(ProbeError):
    pass


def _docker(*args: str, timeout: int = 10, include_stderr: bool = False) -> str:
    try:
        result = subprocess.run(
            ["docker", "--context", CONTEXT, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise ProbeError(f"docker {args[0]} timed out") from None
    if result.returncode:
        # Never echo raw engine output; it can contain host or runtime data.
        raise ProbeError(f"docker {args[0]} exited {result.returncode}")
    return (result.stdout + (result.stderr if include_stderr else "")).strip()


def _resource_gate() -> None:
    if sys.platform != "win32":
        raise ResourceBlocked("this probe requires Windows Docker Desktop")
    try:
        output = subprocess.check_output(
            [
                "pwsh",
                "-NoProfile",
                "-Command",
                "(Get-CimInstance Win32_OperatingSystem -OperationTimeoutSec 5).FreePhysicalMemory",
            ],
            text=True,
            timeout=10,
        )
        free_kib = int(output.strip())
    except (OSError, subprocess.SubprocessError, ValueError):
        raise ResourceBlocked("host memory could not be measured") from None
    print(f"host free KiB={free_kib}; floor={MEMORY_FLOOR_KIB}", flush=True)
    if free_kib < MEMORY_FLOOR_KIB:
        raise ResourceBlocked("below the project memory floor; no container started")
    running = _docker("ps", "--format", "{{.Names}}").splitlines()
    project = sorted(name for name in running if name.startswith("aqs-poc-"))
    if not project:
        print("no running aqs-poc containers", flush=True)
        return
    metrics = _docker(
        "stats", "--no-stream", "--format", "{{.Name}} {{.MemPerc}}", *project
    ).splitlines()
    samples: dict[str, float] = {}
    for line in metrics:
        match = re.fullmatch(r"(aqs-poc-[a-z0-9_-]+) ([0-9.]+)%", line)
        if match is None or match[1] in samples:
            raise ResourceBlocked("invalid project container metrics")
        samples[match[1]] = float(match[2])
    if samples.keys() != set(project) or not all(value < 75 for value in samples.values()):
        raise ResourceBlocked("project container memory incomplete or at/above 75%")
    print("project container memory %:", ", ".join(sorted(samples.items())), flush=True)


def _inspect(kind: str, resource: str) -> dict:
    return json.loads(_docker("inspect", "--type", kind, resource))[0]


def _mount_sources(path: Path) -> set[str]:
    host = path.as_posix().casefold()
    drive = path.drive.rstrip(":").lower()
    tail = path.as_posix()[len(path.drive) :].casefold()
    return {host, f"/run/desktop/mnt/host/{drive}{tail}", f"/host_mnt/{drive}{tail}"}


def _verify_container(
    info: dict,
    *,
    cid: str,
    image_id: str,
    role: str,
    mounts: dict[str, tuple[Path, bool]],
    entrypoint: list[str],
    cmd: list[str],
) -> None:
    host, config = info["HostConfig"], info["Config"]
    if (
        info["Id"] != cid
        or info["Image"] != image_id
        or info["State"]["Status"] != "created"
        or config["User"] != "10001:10001"
        or config["Entrypoint"] != entrypoint
        or (config["Cmd"] or []) != cmd
        or config["Volumes"]
        or config["Labels"].get("com.aqs.scope") != LABEL
        or config["Labels"].get("com.aqs.role") != role
        or host["NetworkMode"] != "none"
        or host["IpcMode"] != "none"
        or host["CgroupnsMode"] != "private"
        or host["PidMode"]
        or host["Privileged"]
        or not host["ReadonlyRootfs"]
        or host["CapAdd"]
        or host["CapDrop"] != ["ALL"]
        or host["SecurityOpt"] != ["no-new-privileges=true"]
        or host["Memory"] != 128 * 1024**2
        or host["MemorySwap"] != host["Memory"]
        or host["NanoCpus"] != 500_000_000
        or host["PidsLimit"] != 32
        or host["Devices"]
        or host["DeviceRequests"]
        or host["PortBindings"]
        or host["PublishAllPorts"]
        or host["Tmpfs"] != {"/tmp": "rw,noexec,nosuid,nodev,size=16m"}
        or host["LogConfig"]
        != {
            "Type": "local",
            "Config": {"max-size": "1m", "max-file": "1", "compress": "false"},
        }
    ):
        raise ProbeError("container configuration differs from the fixed contract")
    actual = [
        mount
        for mount in info["Mounts"]
        if not (mount["Type"] == "tmpfs" and mount["Destination"] == "/tmp")
    ]
    settings = host.get("Mounts") or []
    if host.get("Binds"):
        raise ProbeError("unexpected legacy Docker binds")
    if len(actual) != len(mounts) or len(settings) != len(mounts):
        raise ProbeError("container mount count differs from the fixed contract")
    if {mount["Destination"] for mount in actual} != mounts.keys():
        raise ProbeError("container mount targets differ from the fixed contract")
    if {setting.get("Target") for setting in settings} != mounts.keys():
        raise ProbeError("host mount settings differ from the fixed contract")
    for mount in actual:
        path, writable = mounts[mount["Destination"]]
        if (
            mount["Type"] != "bind"
            or mount["Source"].replace("\\", "/").casefold() not in _mount_sources(path)
            or mount["RW"] is not writable
            or mount["Propagation"] != "rprivate"
        ):
            raise ProbeError("container mount source, mode, or propagation differs")
    for setting in settings:
        destination = setting.get("Target")
        _, writable = mounts[destination]
        # Docker omits ReadOnly=false on writable mounts and may omit an empty
        # BindOptions; normalize absent fields instead of comparing identity.
        read_only = bool(setting.get("ReadOnly", False))
        non_recursive = setting.get("BindOptions", {}).get("NonRecursive") is True
        if read_only is not (not writable) or not non_recursive:
            raise ProbeError("container mount read-only or nonrecursive policy differs")


def _build_image(root: Path) -> str:
    image = _docker(
        "build",
        "--quiet",
        "--pull=false",
        "--network",
        "none",
        "--tag",
        IMAGE_TAG,
        "-f",
        str(root / "infrastructure" / "blind-worker" / "Dockerfile"),
        str(root),
        timeout=180,
    )
    if re.fullmatch(r"sha256:[0-9a-f]{64}", image) is None:
        raise ProbeError("invalid fixed worker image ID")
    image_info = _inspect("image", image)
    config = image_info["Config"]
    if (
        config["User"] != "10001:10001"
        or config["Entrypoint"]
        != ["python3", "-B", "-s", "-m", "poc.security.blind_worker"]
        or config["Cmd"] != ["worker"]
    ):
        raise ProbeError("fixed worker image contract differs")
    return image


def _make_snapshots(blind_db: Path) -> tuple[tuple[FrozenOHLCV, ...], tuple[str, ...]]:
    store = FrozenOHLCVStore(blind_db)
    snapshots: list[FrozenOHLCV] = []
    refs: list[str] = []
    for session, close in zip(SESSIONS, CLOSES, strict=True):
        bar = SyntheticBar(
            "SYN_AAA",
            session,
            session,
            close,
            close,
            close,
            close,
            1000,
        )
        snapshot = FrozenOHLCV(1, session, session, bar, Decimal("0.01"))
        snapshots.append(snapshot)
        refs.append(store.save(snapshot))
    return tuple(snapshots), tuple(refs)


def _prepare_host(run_root: Path) -> dict[str, object]:
    blind_dir = run_root / "blind"
    host_dir = run_root / "host"
    stage_parent = run_root / "stage"
    for directory in (blind_dir, host_dir, stage_parent):
        directory.mkdir(parents=True, exist_ok=True)
    blind_db = blind_dir / "blind.sqlite"
    snapshots, refs = _make_snapshots(blind_db)
    write_blind_set(
        blind_db,
        blind_set_id=BLIND_SET_ID,
        protocol_id=PROTOCOL_ID,
        symbol="AAA",
        sessions=SESSIONS,
        refs=refs,
    )
    with closing(sqlite3.connect(blind_db)) as conn, conn:
        conn.execute("PRAGMA journal_mode = DELETE")
    blind_db_hash = sha256(blind_db.read_bytes()).hexdigest()

    forged = forge_strategy(
        mode="breakout",
        threshold_ticks=20,
        fee_per_change=5,
        initial_cash=100_000,
        max_drawdown_pct=20,
    )
    code = forged.code.encode("utf-8")
    parameters = json.dumps(
        {
            "schema": 1,
            "initial_cash": 100_000,
            "threshold_ticks": 20,
            "fee_per_change": 5,
            "mode": "breakout",
            "max_drawdown_pct": 20,
            "min_volume_lots": 1,
            "feature": "CLOSE_DELTA",
            "sell_surcharge": 0,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("ascii")
    protocol = json.dumps(
        {"schema": 1, "protocol_id": PROTOCOL_ID, "g6": "NOT_RUN"},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("ascii")
    ledger = host_dir / "ledger.sqlite"
    submission_digest = SyntheticAuditSubmissions(ledger).freeze(
        SUBMISSION_ID,
        CANDIDATE_ID,
        SubmissionArtifacts(code, parameters, b"python-stdlib", protocol),
    )
    window = SyntheticBlindWindow(SERIES_ID, date(2026, 2, 2), date(2026, 2, 5))
    blind_set = BlindSet(
        blind_set_id=BLIND_SET_ID,
        lineage_id=LINEAGE_ID,
        protocol_id=PROTOCOL_ID,
        window=window,
        sha256=blind_db_hash,
        symbol="AAA",
        sessions=SESSIONS,
        refs=refs,
    )
    service = BlindExecutionService(ledger)
    authorization = service.reserve(
        blind_set, candidate_id=CANDIDATE_ID, submission_digest=submission_digest
    )
    run_manifest = build_run_manifest(authorization, code=code, parameters=parameters)
    run_bytes = encode_run_manifest(run_manifest)
    manifest = SandboxArtifactManifest(
        SandboxRunScope("r209-blind-domain", uuid4().hex, 0),
        (
            InputSlot("input_run", len(run_bytes), sha256(run_bytes).hexdigest()),
            InputSlot("input_code", len(code), sha256(code).hexdigest()),
            InputSlot("input_parameters", len(parameters), sha256(parameters).hexdigest()),
        ),
        (OutputSlot("output_result", 2048),),
    )
    staging = FixtureStaging.prepare(
        stage_parent,
        manifest,
        {
            "input_run": run_bytes,
            "input_code": code,
            "input_parameters": parameters,
        },
    )
    return {
        "blind_dir": blind_dir,
        "blind_db": blind_db,
        "blind_db_hash": blind_db_hash,
        "blind_set": blind_set,
        "service": service,
        "authorization": authorization,
        "submission_digest": submission_digest,
        "staging": staging,
        "stage_parent": stage_parent,
        "run_bytes": run_bytes,
        "code": code,
        "parameters": parameters,
        "snapshots": snapshots,
        "refs": refs,
        "window": window,
    }


def _create_worker(image: str, prepared: dict[str, object], created: list[str]) -> str:
    staging = prepared["staging"]
    assert isinstance(staging, FixtureStaging)
    blind_dir = prepared["blind_dir"]
    assert isinstance(blind_dir, Path)
    cid = _docker(
        "create",
        "--pull",
        "never",
        "--name",
        f"aqs-poc-r209-worker-{uuid4().hex[:12]}",
        "--label",
        f"com.aqs.scope={LABEL}",
        "--label",
        "com.aqs.role=worker",
        "--network",
        "none",
        "--ipc",
        "none",
        "--cgroupns",
        "private",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges=true",
        "--user",
        "10001:10001",
        "--memory",
        "128m",
        "--memory-swap",
        "128m",
        "--cpus",
        "0.5",
        "--pids-limit",
        "32",
        "--no-healthcheck",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,nodev,size=16m",
        "--log-driver",
        "local",
        "--log-opt",
        "max-size=1m",
        "--log-opt",
        "max-file=1",
        "--log-opt",
        "compress=false",
        "--mount",
        f"type=bind,source={staging.inputs},target=/aqs-input,readonly,bind-recursive=disabled",
        "--mount",
        f"type=bind,source={staging.outputs},target=/aqs-output,bind-recursive=disabled",
        "--mount",
        f"type=bind,source={blind_dir},target=/aqs-blind,readonly,bind-recursive=disabled",
        image,
    )
    if re.fullmatch(r"[0-9a-f]{64}", cid) is None:
        raise ProbeError("invalid worker container ID")
    created.append(cid)
    _verify_container(
        _inspect("container", cid),
        cid=cid,
        image_id=image,
        role="worker",
        mounts={
            "/aqs-input": (staging.inputs, False),
            "/aqs-output": (staging.outputs, True),
            "/aqs-blind": (blind_dir, False),
        },
        entrypoint=["python3", "-B", "-s", "-m", "poc.security.blind_worker"],
        cmd=["worker"],
    )
    return cid


def _create_research(image: str, created: list[str]) -> str:
    cid = _docker(
        "create",
        "--pull",
        "never",
        "--name",
        f"aqs-poc-r209-research-{uuid4().hex[:12]}",
        "--label",
        f"com.aqs.scope={LABEL}",
        "--label",
        "com.aqs.role=research",
        "--network",
        "none",
        "--ipc",
        "none",
        "--cgroupns",
        "private",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges=true",
        "--user",
        "10001:10001",
        "--memory",
        "128m",
        "--memory-swap",
        "128m",
        "--cpus",
        "0.5",
        "--pids-limit",
        "32",
        "--no-healthcheck",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,nodev,size=16m",
        "--log-driver",
        "local",
        "--log-opt",
        "max-size=1m",
        "--log-opt",
        "max-file=1",
        "--log-opt",
        "compress=false",
        "--entrypoint",
        "python3",
        image,
        "-B",
        "-s",
        "-m",
        "poc.security.blind_worker",
        "probe",
    )
    if re.fullmatch(r"[0-9a-f]{64}", cid) is None:
        raise ProbeError("invalid research container ID")
    created.append(cid)
    _verify_container(
        _inspect("container", cid),
        cid=cid,
        image_id=image,
        role="research",
        mounts={},
        entrypoint=["python3"],
        cmd=["-B", "-s", "-m", "poc.security.blind_worker", "probe"],
    )
    return cid


def _remove_container(cid: str) -> None:
    try:
        _docker("rm", "-f", cid, timeout=10)
    except ProbeError:
        try:
            _docker("inspect", "--type", "container", cid)
        except ProbeError:
            return
        raise


def _run() -> Path:
    _resource_gate()
    root = Path(__file__).resolve().parents[1]
    artifacts = root / "artifacts" / "r209-blind-domain"
    artifacts.mkdir(parents=True, exist_ok=True)
    run_root = Path(mkdtemp(prefix="run-", dir=artifacts))
    created: list[str] = []
    evidence: dict[str, object] = {}
    try:
        image = _build_image(root)
        print(f"fixed worker image ID={image}", flush=True)
        prepared = _prepare_host(run_root)
        service = prepared["service"]
        authorization = prepared["authorization"]
        staging = prepared["staging"]
        assert isinstance(service, BlindExecutionService)
        assert isinstance(staging, FixtureStaging)
        worker = _create_worker(image, prepared, created)
        research = _create_research(image, created)
        print(f"worker={worker} research={research}", flush=True)

        _docker("start", worker, timeout=10)
        if _docker("wait", worker, timeout=60) != "0":
            raise ProbeError("worker did not exit zero")
        state = _inspect("container", worker)["State"]
        if state["Running"] or state["Status"] != "exited" or state["ExitCode"] != 0 or state["OOMKilled"]:
            raise ProbeError("worker termination or resource state differed")
        if _docker("logs", worker, include_stderr=True):
            raise ProbeError("worker emitted unexpected log output")

        batch = staging.collect_after_writer_exit()
        if len(batch.artifacts) != 1 or batch.artifacts[0].name != "output_result":
            raise ProbeError("worker did not produce exactly the controlled output slot")
        result = parse_blind_result(
            batch.artifacts[0].data, expected_attempt_id=authorization.attempt_id
        )
        if result.status != "COMPLETED":
            raise ProbeError(
                f"worker did not complete the synthetic evaluation: {result.failure_category}"
            )
        service.complete(authorization, result)

        _docker("start", research, timeout=10)
        if _docker("wait", research, timeout=30) != "0":
            raise ProbeError("research negative probe did not exit zero")
        research_logs = _docker("logs", research, include_stderr=True)
        try:
            probe = json.loads(research_logs)
        except ValueError:
            raise ProbeError("research negative probe output is not controlled JSON") from None
        expected_probe = {
            "blind_dir_absent": True,
            "blind_file_absent": True,
            "input_dir_absent": True,
            "output_dir_absent": True,
            "docker_socket_absent": True,
            "network_blocked": True,
        }
        if probe != expected_probe:
            raise ProbeError("research container proved a missing isolation boundary")

        window = prepared["window"]
        assert isinstance(window, SyntheticBlindWindow)
        retry_set = BlindSet(
            blind_set_id="SYNTH-R209-BLIND-RETRY-001",
            lineage_id="SYNTH-R209-LINEAGE-RETRY-001",
            protocol_id="SYNTH-R209-PROTO-RETRY-001",
            window=window,
            sha256=prepared["blind_db_hash"],
            symbol="AAA",
            sessions=SESSIONS,
            refs=prepared["refs"],
        )
        try:
            service.reserve(
                retry_set,
                candidate_id="SYNTH-R209-CANDIDATE-RETRY-001",
                submission_digest=prepared["submission_digest"],
            )
        except BlindExecutionRejected:
            repeat_rejected = True
        else:
            repeat_rejected = False
        if not repeat_rejected:
            raise ProbeError("a second blind reservation was not rejected")
        with closing(sqlite3.connect(run_root / "host" / "ledger.sqlite")) as conn:
            attempts = conn.execute("SELECT COUNT(*) FROM blind_attempt").fetchone()[0]
            row = conn.execute(
                "SELECT status, outcome, failure_category FROM blind_attempt "
                "WHERE attempt_id = ?",
                (authorization.attempt_id,),
            ).fetchone()
        if attempts != 1 or row != ("COMPLETED", result.outcome, None):
            raise ProbeError("blind ledger did not retain exactly one completed attempt")

        # Failure-category-only must also be proven inside a real container, not
        # only by the host unit test.  Tamper a frozen input so the worker rejects
        # it, then assert the controlled output discloses only a fixed category.
        run_bytes = prepared["run_bytes"]
        parameters = prepared["parameters"]
        assert isinstance(run_bytes, bytes) and isinstance(parameters, bytes)
        tampered_code = b"not the frozen candidate"
        failure_manifest = SandboxArtifactManifest(
            SandboxRunScope("r209-blind-domain", uuid4().hex, 0),
            (
                InputSlot("input_run", len(run_bytes), sha256(run_bytes).hexdigest()),
                InputSlot(
                    "input_code", len(tampered_code), sha256(tampered_code).hexdigest()
                ),
                InputSlot(
                    "input_parameters", len(parameters), sha256(parameters).hexdigest()
                ),
            ),
            (OutputSlot("output_result", 2048),),
        )
        stage_parent = prepared["stage_parent"]
        assert isinstance(stage_parent, Path)
        failure_staging = FixtureStaging.prepare(
            stage_parent,
            failure_manifest,
            {
                "input_run": run_bytes,
                "input_code": tampered_code,
                "input_parameters": parameters,
            },
        )
        failure_prepared = dict(prepared)
        failure_prepared["staging"] = failure_staging
        failure_worker = _create_worker(image, failure_prepared, created)
        _docker("start", failure_worker, timeout=10)
        if _docker("wait", failure_worker, timeout=60) != "0":
            raise ProbeError("failure-path worker did not exit zero")
        failure_state = _inspect("container", failure_worker)["State"]
        if (
            failure_state["Running"]
            or failure_state["Status"] != "exited"
            or failure_state["ExitCode"] != 0
            or failure_state["OOMKilled"]
        ):
            raise ProbeError("failure-path worker termination differed")
        if _docker("logs", failure_worker, include_stderr=True):
            raise ProbeError("failure-path worker emitted unexpected log output")
        failure_batch = failure_staging.collect_after_writer_exit()
        if len(failure_batch.artifacts) != 1 or failure_batch.artifacts[0].name != "output_result":
            raise ProbeError("failure-path worker did not produce exactly the controlled slot")
        failure_raw = failure_batch.artifacts[0].data
        failure_result = parse_blind_result(
            failure_raw, expected_attempt_id=authorization.attempt_id
        )
        if (
            failure_result.status != "NOT_EVALUATED"
            or failure_result.outcome is not None
            or failure_result.failure_category not in FAILURE_CATEGORIES
        ):
            raise ProbeError("failure path did not disclose only a fixed failure category")
        # No raw market data, symbol, window, or failure detail may leak in the
        # controlled output: the disclosure is a whitelist of fixed keys/values.
        for forbidden in (b"SYN_AAA", b"2026-02", b"10.20", b"10.40", b"not the frozen"):
            if forbidden in failure_raw:
                raise ProbeError("failure output leaked raw data")

        evidence = {
            "schema": 1,
            "image_id": image,
            "worker": {
                "exit_code": 0,
                "oom_killed": False,
                "mounts": ["/aqs-input", "/aqs-output", "/aqs-blind"],
                "blind_mount_read_only": True,
                "network": "none",
            },
            "research": {"exit_code": 0, "probe": probe},
            "blind": {
                "db_sha256": prepared["blind_db_hash"],
                "session_count": len(SESSIONS),
                "snapshot_count": len(prepared["refs"]),
            },
            "result": {
                "status": result.status,
                "outcome": result.outcome,
                "failure_category": result.failure_category,
                "evidence_digest": result.evidence_digest,
            },
            "failure_path": {
                "exit_code": 0,
                "status": failure_result.status,
                "outcome": failure_result.outcome,
                "failure_category": failure_result.failure_category,
                "evidence_digest": failure_result.evidence_digest,
                "raw_data_absent": True,
            },
            "repeat_rejected": True,
        }
        evidence_path = run_root / "evidence.json"
        evidence_path.write_text(
            json.dumps(evidence, sort_keys=True, indent=2) + "\n", encoding="utf-8"
        )
        print(
            f"PASS: worker exit=0 outcome={result.outcome}; research exit=0; "
            f"failure category={failure_result.failure_category}; "
            f"repeat rejected; evidence={evidence_path}",
            flush=True,
        )
        return evidence_path
    finally:
        for cid in created:
            try:
                _remove_container(cid)
            except ProbeError as exc:
                print(f"cleanup failed: {exc}", file=sys.stderr, flush=True)


def main() -> int:
    if len(sys.argv) != 1:
        print("this probe accepts no arguments", file=sys.stderr, flush=True)
        return 2
    try:
        _run()
    except ResourceBlocked as exc:
        print(f"BLOCKED: {exc}", flush=True)
        return 2
    except ProbeError as exc:
        print(f"FAILED: {exc}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
