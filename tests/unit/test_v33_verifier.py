"""T41: fresh LAB stores, evidence binding, market boundaries and honest scope."""

import json
from pathlib import Path

import pytest

from scripts import verify_autonomous_research as verifier

acceptance = verifier.audit
verification_replay = verifier.lab
reporting = verifier.summary

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("market", ["STOCK", "FUTURES"])
def test_v33_t41_offline_replay(tmp_path, monkeypatch, market):
    monkeypatch.setenv("LAB_OFFLINE", "1")
    monkeypatch.setenv("AQS_PROFILE", "LAB_OFFLINE")
    result = verification_replay.replay(market, tmp_path)
    assert result["market"] == market and result["cost_minor"] == 0 and not result["admitted"]
    assert result["reopened"] and len(result["rounds"]) == 2
    a, b = result["rounds"]
    assert a["archive"] == b["previous"] and a["protocol"] != b["protocol"]
    assert a["strategy"] != b["strategy"] and a["risk"] == "REJECT"
    assert all(r["roles"] and r["attempts"] for r in (a, b))
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("error,permanent", [(32, False), (32, True), (5, True)])
def test_v33_t41_transient_cleanup_never_reexecutes_mission(
    tmp_path, monkeypatch, error, permanent
):
    attempts = []
    runs = []
    real_cleanup = verification_replay.TemporaryDirectory.cleanup

    def busy(tmp):
        attempts.append(tmp.name)
        if len(attempts) == 1 or permanent:
            exc = PermissionError("fixture busy")
            exc.winerror = error
            raise exc
        real_cleanup(tmp)

    monkeypatch.setattr(verification_replay.TemporaryDirectory, "cleanup", busy)

    def execute():
        with verification_replay._temporary_run(tmp_path) as directory:
            runs.append(directory)

    if permanent:
        with pytest.raises(PermissionError):
            execute()
    else:
        execute()
        assert not list(tmp_path.iterdir())
    assert len(runs) == 1 and set(attempts) == set(runs)
    assert len(attempts) == (1 if error != 32 else 4 if permanent else 2)


@pytest.mark.parametrize(
    "key,value",
    [("LAB_OFFLINE", "0"), ("AQS_PROFILE", "PRODUCTION"), ("AQS_V33_LAB_HOST", "external")],
)
def test_v33_t41_refuse_live_configuration(tmp_path, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    out = tmp_path / "run"
    assert verifier.main(["--market", "STOCK", "--output", str(out)]) != 0
    assert not out.exists()


@pytest.mark.parametrize("market", ["STOCK", "FUTURES"])
def test_v33_t41_missing_evidence_fails_even_without_strict(tmp_path, market, monkeypatch):
    monkeypatch.setenv("LAB_OFFLINE", "1")
    monkeypatch.setenv("AQS_PROFILE", "LAB_OFFLINE")
    store = tmp_path / "empty"
    store.mkdir()
    out = tmp_path / "output"
    assert (
        verifier.main(["--output", str(out), "--market", market, "--evidence-root", str(store)])
        != 0
    )
    report = json.loads((out / "report.json").read_text())
    assert report["status"] == "PARTIAL" and list(report["markets"]) == [market]
    assert len(report["markets"][market]["columns"]) == 5
    assert json.loads((out / "gaps.json").read_text())
    prior = (out / "report.json").read_bytes()
    assert verifier.main(["--output", str(out), "--market", market]) != 0
    assert (out / "report.json").read_bytes() == prior


def test_v33_t41_checks_complete_mappings():
    trace = acceptance.trace(ROOT)
    assert len(trace["migration"]) == 95 and len(trace["requirements"]) == 196
    assert trace["migration"]["R3-04"] == ["T41"]
    assert "T39" in trace["migration"]["P2-AT16"]
    assert trace["requirements"]["TBD-001"]["status"] == "待决策"
    assert trace["blockers"]["B12"] == "BLOCKED_EXTERNAL"
    assert trace["open_changes"]


@pytest.mark.parametrize(
    "bad",
    [
        "missing",
        "changed",
        "other_market",
        "wrong_task",
        "empty",
        "failed",
        "traversal",
        "duplicate",
        "claim",
        "digest",
        "replaced",
    ],
)
def test_v33_t41_checks_actual_receipt_and_artifact(tmp_path, bad):
    task = "T39"
    plan = ("DEV", [], "PASS", "local")
    folder = tmp_path / task / "local"
    folder.mkdir(parents=True)
    item = folder / "sample.log"
    item.write_text("isolated unit fixture")
    path = folder / "result.json"
    body = {
        "schema": "AQS.V33.Result.1",
        "task_id": task,
        "track": "DEV",
        "state": "PASS",
        "run_id": "local",
        "market": "FUTURES",
        "scope": "LAB_OFFLINE",
        "model_source": "MOCK",
        "data_kind": "SYNTHETIC",
        "head": "a" * 40,
        "worktree_digest": "b" * 64,
        "business_result": "synthetic unit fixture",
        "commands": [
            {
                "stage": "unit",
                "command": "offline",
                "passed": 1,
                "skipped": 0,
                "failed": 0,
                "exit_code": 0,
                "log_ref": "sample.log",
            }
        ],
        "assertions": [
            {
                "id": "check",
                "expected": "local",
                "observed": "local",
                "verdict": "PASS",
                "evidence_ref": "sample.log",
            }
        ],
        "artifact_refs": [
            {"kind": "log", "relative_path": "sample.log", "digest": acceptance.hash_file(item)}
        ],
    }
    path.write_text(json.dumps(body))
    pin = acceptance.hash_file(path)
    assert acceptance.receipt(tmp_path, task, plan, pin)["artifacts"] == 1
    if bad == "missing":
        item.unlink()
    if bad == "changed":
        item.write_text("different")
    if bad == "other_market":
        body["market"] = "STOCK"
    if bad == "wrong_task":
        body["task_id"] = "T38"
    if bad == "empty":
        body["assertions"] = []
    if bad == "failed":
        body["commands"][0]["failed"] = 1
    if bad == "claim":
        body["assertions"][0]["verdict"] = "FAIL"
    if bad == "traversal":
        body["artifact_refs"][0]["relative_path"] = "../../another.log"
    if bad == "duplicate":
        body["artifact_refs"] *= 2
    if bad == "digest":
        body["artifact_refs"][0]["digest"] = "1" * 64
    if bad == "replaced":
        body["scope"] = "substitute"
    path.write_text(json.dumps(body))
    with pytest.raises((ValueError, OSError)):
        acceptance.receipt(
            tmp_path, task, plan, pin if bad == "replaced" else acceptance.hash_file(path)
        )


def test_v33_t41_scope_and_exit_contract():
    assert verifier.exit_code("PARTIAL", [], strict=False) == 0
    assert verifier.exit_code("PARTIAL", [], strict=True) != 0
    assert verifier.exit_code("PARTIAL", ["missing"], strict=False) != 0
    assert verifier.exit_code("PASS", [], strict=True) == 0
    assert "T39" in acceptance.tasks_for("FUTURES") and "T39" not in acceptance.tasks_for("STOCK")
    assert "T35" in acceptance.tasks_for("STOCK") and "T35" not in acceptance.tasks_for("FUTURES")


def test_v33_t41_recompute_after_source_change(tmp_path):
    path = tmp_path / "poc" / "research" / "mission_service.py"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"version=1\n")
    one = acceptance.source_digest(tmp_path)
    path.write_bytes(b"version=2\n")
    two = acceptance.source_digest(tmp_path)
    assert one != two
    path.write_bytes(b"version=1\r\n")
    assert acceptance.source_digest(tmp_path) == one


def test_v33_t41_named_mission_in_fresh_store(tmp_path, monkeypatch):
    monkeypatch.setenv("LAB_OFFLINE", "1")
    monkeypatch.setenv("AQS_PROFILE", "LAB_OFFLINE")
    result = verification_replay.replay("STOCK", tmp_path, mission="v33-lab-001")
    assert result["mission"] == "v33-lab-001"
    assert result["usage"]["model_calls"] == 8
    assert result["billing"]["external_requests"] == 0
    assert not list(tmp_path.iterdir())


def test_v33_t41_downgrade_and_partial_isolation():

    table = {k: ("DEV", [], "PENDING", "-") for k in acceptance.TASKS}
    tasks = reporting.observations(ROOT, table, {"receipts": {"T39": "1" * 64}}, acceptance.MARKETS)
    assert tasks["T39"]["state"] == "RECHECK"
    for market in acceptance.MARKETS:
        columns, _, invalid = reporting.columns(
            market, tasks, {"reopened": True}, {}, {"blockers": {"B12": "BLOCKED_EXTERNAL"}}
        )
        assert invalid == (["T39"] if market == "FUTURES" else [])
        assert columns["engineering"]["state"] == "PARTIAL"
        assert columns["exploration"]["real_execution"] == "NOT_RUN"
        assert columns["qualification"]["granted_by_verifier"] == 0


def test_v33_t41_reject_mismatched_engineering(tmp_path):

    folder = tmp_path / "T41" / "run"
    folder.mkdir(parents=True)
    (folder / "proof").write_bytes(b"ok")
    stage = {
        "command": "local",
        "exit_code": 0,
        "proof": {"proof": acceptance.hash_file(folder / "proof")},
    }
    checks = {k: dict(stage) for k in reporting.CHECKS}
    checks["unit"].update(total=17, measured=10, reused=7, uncovered=0)
    data = {"schema": "AQS.T41.Checks.1", "source": "one", "checks": checks}
    path = folder / "checks.json"
    path.write_text(json.dumps(data))
    pin = {"run": "run", "source": "one", "digest": acceptance.hash_file(path)}
    assert reporting.checks(tmp_path, pin)["unit"]["total"] == 17
    with pytest.raises(ValueError):
        reporting.checks(tmp_path, dict(pin, source="old"))
    (folder / "proof").write_bytes(b"changed")
    with pytest.raises(ValueError):
        reporting.checks(tmp_path, pin)


@pytest.mark.parametrize(
    "name",
    [
        "infrastructure/app/requirements.txt",
        "infrastructure/app/Dockerfile",
        "infrastructure/blind-worker/Dockerfile",
        "infrastructure/compose.app.yaml",
        "infrastructure/compose.poc.yaml",
        "infrastructure/release-candidates/redis-zlib/Dockerfile.base-packages",
        "infrastructure/sandbox-probe/resources/.dockerignore",
        "infrastructure/sandbox-probe/resources/run.ps1",
        ".dockerignore",
        ".github/workflows/dev-controller.yml",
        ".github/workflows/ci.yml",
        ".tools/openspec/package.json",
        ".tools/openspec/package-lock.json",
        "uv.lock",
        ".python-version",
        ".env.example",
        "frontend/test/fixture-server.mjs",
        "frontend/index.html",
        "frontend/package-lock.json",
        "frontend/src/MissionPanel.tsx",
        "frontend/mission-e2e/mission.spec.ts",
        "openspec/config.yaml",
        "openspec/changes/phase2-autonomous-research/.openspec.yaml",
        "docs/DATA-SOURCES.md",
        "poc/model_gateway/candidate/litellm-requirements.in",
        "poc/model_gateway/candidate/litellm-requirements.lock",
        "tests/unit/test_app_container_packaging.py",
        "scripts/validate_security_scan.py",
    ],
)
def test_v33_t41_controlled_input_change_delete_restore(tmp_path, name):
    assert (ROOT / name).is_file()
    item = tmp_path / name
    item.parent.mkdir(parents=True, exist_ok=True)
    item.write_bytes(b"original\n")
    before = acceptance.source_digest(tmp_path)
    item.write_bytes(b"changed\n")
    assert acceptance.source_digest(tmp_path) != before
    item.unlink()
    assert acceptance.source_digest(tmp_path) != before
    item.write_bytes(b"original\r\n")
    assert acceptance.source_digest(tmp_path) == before


def test_v33_t41_inventory_mismatch_before_open(tmp_path, monkeypatch):
    stage = tmp_path / "infrastructure"
    stage.mkdir()
    target = stage / "Dockerfile"
    target.write_bytes(b"original")
    names = acceptance.source_paths(tmp_path)
    assert names == ["infrastructure/Dockerfile"]
    pin = acceptance.digest(names)
    before = acceptance.source_digest(tmp_path, inventory=pin)
    extra = stage / "Dockerfile.extra"
    extra.write_bytes(b"additional")
    read = Path.read_bytes

    def checked(path):
        assert path != extra
        return read(path)

    monkeypatch.setattr(Path, "read_bytes", checked)
    with pytest.raises(ValueError):
        acceptance.source_digest(tmp_path, inventory=pin)
    extra.unlink()
    assert acceptance.source_digest(tmp_path, inventory=pin) == before
    target.unlink()
    with pytest.raises(ValueError):
        acceptance.source_digest(tmp_path, inventory=pin)


def test_v33_t41_excludes_caches_and_self_without_relaxing_references(tmp_path):
    before = acceptance.source_digest(tmp_path)
    for key in (
        acceptance.INPUTS,
        "frontend/node_modules/lib/index.js",
        "frontend/dist/index.html",
        "tests/__pycache__/test.pyc",
        "artifacts/v33/output/report.json",
    ):
        path = tmp_path / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"generated")
    assert before == acceptance.source_digest(tmp_path)
    for name in (
        ".env.example",
        ".github/workflows/ci.yml",
        ".gitignore",
        ".git/config",
        ".env",
        ".aws/config",
        "../input",
    ):
        with pytest.raises(ValueError):
            acceptance.file(tmp_path, name)


def _recorded_observation(tmp_path):
    run = tmp_path / "T32" / "host"
    run.mkdir(parents=True)
    log = run / "lost.json"
    log.write_text(
        json.dumps(
            {
                "command": "watch",
                "exit_code": None,
                "status": "INCOMPLETE",
                "worker_exit_code": None,
                "reason": "no final receipt",
            }
        )
    )
    proof = run / "check.json"
    proof.write_text("ok")
    return {
        "schema": "AQS.V33.Result.1",
        "task_id": "T32",
        "track": "HOST",
        "state": "PASS",
        "run_id": "host",
        "market": "STOCK",
        "scope": "HOST",
        "model_source": "MOCK",
        "data_kind": "SYNTHETIC",
        "head": "c" * 40,
        "worktree_digest": "b" * 64,
        "business_result": "host checks",
        "commands": [
            {
                "stage": "lost",
                "command": "watch",
                "exit_code": None,
                "outcome": "INCOMPLETE",
                "log_ref": log.name,
                "passed": 0,
                "failed": 0,
                "skipped": 0,
            },
            {
                "stage": "check",
                "command": "check",
                "exit_code": 0,
                "log_ref": proof.name,
                "passed": 1,
                "failed": 0,
                "skipped": 0,
            },
        ],
        "assertions": [
            {
                "id": "a",
                "verdict": "PASS",
                "evidence_ref": proof.name,
                "expected": "ok",
                "observed": "ok",
            }
        ],
        "artifact_refs": [
            {"kind": "json", "relative_path": item.name, "digest": acceptance.hash_file(item)}
            for item in (log, proof)
        ],
    }


def _audit_observation(tmp_path, record):
    path = tmp_path / "T32" / "host" / "result.json"
    path.write_text(json.dumps(record))
    return acceptance.receipt(
        tmp_path, "T32", ("HOST", [], "PASS", "host"), acceptance.hash_file(path)
    )


@pytest.mark.parametrize(
    "problem", ["count", "used", "missing", "unbound", "other", "only", "null", "altered"]
)
def test_v33_t41_interrupted_log_cannot_supply_a_pass(tmp_path, problem):
    record = _recorded_observation(tmp_path)
    assert _audit_observation(tmp_path, record)["incomplete"] == ["lost"]
    row = record["commands"][0]
    if problem == "count":
        row["passed"] = 1
    if problem == "used":
        record["assertions"][0]["evidence_ref"] = row["log_ref"]
    if problem == "missing":
        record["artifact_refs"].pop(0)
    if problem == "unbound":
        row["command"] = "other"
    if problem == "other":
        row["outcome"] = "OK"
    if problem == "only":
        record["commands"].pop()
    if problem == "null":
        row.pop("exit_code")
    if problem == "altered":
        (tmp_path / "T32/host/lost.json").write_text("{}")
    with pytest.raises(ValueError):
        _audit_observation(tmp_path, record)


def test_v33_t41_browser_report_artifact_is_digest_bound(tmp_path):
    record = _recorded_observation(tmp_path)
    record["commands"].pop(0)
    dest = "浏览器/本人报告，换号隔离/error-context.md"
    path = tmp_path / "T32/host" / dest
    path.parent.mkdir(parents=True)
    path.write_text("red")
    record["artifact_refs"][0] = {
        "kind": "md",
        "relative_path": dest,
        "digest": acceptance.hash_file(path),
    }
    assert _audit_observation(tmp_path, record)["artifacts"] == 2
    path.write_text("replacement")
    with pytest.raises(ValueError):
        _audit_observation(tmp_path, record)
    for bad in [
        "浏览器/../check.json",
        "浏览器/.. /x",
        "浏览器/..\\x",
        "浏览器/.env/x",
        "浏览器/／x",
    ]:
        with pytest.raises(ValueError):
            acceptance.file(tmp_path / "T32/host", bad)


def test_v33_t41_observed_short_run_not_a_new_call_or_admission():
    rows = {k: {"state": "PASS", "track": "DEV"} for k in acceptance.TASKS}
    rows["T35"].update(track="REAL", observed={"rounds": 2, "wall_ns": 2_500_000_000})
    rows["T28"].update(track="REAL", observed={"inference": "INCONCLUSIVE"})
    rows["T42"]["state"] = "WAIT_EXT"
    stk = reporting.columns("STOCK", rows, True, True, None)[0]
    assert stk["exploration"]["real_execution"] == "NOT_RUN"
    assert stk["exploration"]["prior_real"] == {"T35": 2}
    assert stk["continuity"]["real_duration_seconds"] == 2.5
    assert stk["increment"]["gain"] == "INCONCLUSIVE"
    assert (
        stk["qualification"]["granted_by_verifier"] == 0 and "T42" in stk["qualification"]["gaps"]
    )
    fut = reporting.columns("FUTURES", rows, True, True, None)[0]
    assert (
        not fut["exploration"]["prior_real"] and fut["continuity"]["real_duration_seconds"] is None
    )
    rows["T35"]["state"] = "RECHECK"
    assert not reporting.columns("STOCK", rows, True, True, None)[0]["exploration"]["prior_real"]


@pytest.mark.parametrize("kind", ["shared", "reversed", "case_alias", "unlisted", "alias_stage"])
def test_v33_t41_interrupted_observation_cannot_be_reused(tmp_path, kind):
    record = _recorded_observation(tmp_path)
    if kind in ("shared", "reversed"):
        record["commands"][1]["log_ref"] = "lost.json"
        if kind == "reversed":
            record["commands"].reverse()
    elif kind == "alias_stage":
        record["commands"][1]["stage"] = "lost"
    else:
        record["assertions"][0]["evidence_ref"] = (
            "LOST.json" if kind == "case_alias" else "absent.json"
        )
    with pytest.raises(ValueError):
        _audit_observation(tmp_path, record)


def _two_futures_rounds():
    return {
        "task_id": "T40",
        "track": "REAL",
        "market": "FUTURES",
        "model_source": "EXTERNAL_AUTHORIZED",
        "data_kind": "LOCAL_HISTORY",
        "real": {
            "complete": True,
            "replay": "matched",
            "control": "STOPPED",
            "reserved_fen": 0,
            "paused": True,
            "resumed": True,
            "timing": {"active_ns": 2, "paused_ns": 1, "wall_ns": 3},
            "market": "FUTURES",
            "registration": False,
            "qualification": "NOT_RUN",
            "worker": {"events": "a" * 64, "observed": "b" * 64, "name": "live01"},
            "rounds": [
                {
                    "round": n,
                    "replay": "MATCHED",
                    "audit": "PASS",
                    "received": "FIRST" if n == 1 else "LEAD",
                    "feedback": "LEAD" if n == 1 else "LOSS",
                    "state": "EVALUATED",
                    "risk": "PASS" if n == 1 else "REJECT",
                    "review_scope": "NONBLIND" if n == 1 else "FAILURE_ONLY",
                    "test": {
                        "rolls": 1,
                        "roll_scenario": "OBSERVED",
                        "fills": 4,
                        "long": 3,
                        "short": 0,
                    },
                    "revision": {"changed": True},
                }
                for n in (1, 2)
            ],
        },
    }


def test_v33_t41_nonblind_futures_history_stays_local_to_market():
    record = _two_futures_rounds()
    observed = acceptance._prior_observation(record)
    assert observed["rounds"] == 2 and observed["wall_ns"] == 3 and observed["rolls"] == 2
    assert observed["candidate_test_short"] == "NOT_RUN"
    rows = {k: {"state": "PASS", "track": "DEV"} for k in acceptance.TASKS}
    rows["T40"].update(track="REAL", observed=observed)
    rows["T43"]["state"] = "WAIT_EXT"
    report = reporting.columns("FUTURES", rows, True, True, None)[0]
    assert report["exploration"]["prior_real"] == {"T40": 2}
    assert report["exploration"]["real_execution"] == "NOT_RUN"
    assert report["continuity"]["real_duration_seconds"] == 3e-9
    assert report["qualification"]["granted_by_verifier"] == 0
    assert report["increment"]["gain"] == "UNDETERMINED"
    assert not reporting.columns("STOCK", rows, True, True, None)[0]["exploration"]["prior_real"]
    rows["T40"]["state"] = "RECHECK"
    assert not reporting.columns("FUTURES", rows, True, True, None)[0]["exploration"]["prior_real"]


@pytest.mark.parametrize(
    "field",
    [
        "pause",
        "resume",
        "approval",
        "role",
        "risk",
        "repeat",
        "revision",
        "roll",
        "worker",
        "clock",
    ],
)
def test_v33_t41_rejects_unbound_futures_observations(field):
    record = _two_futures_rounds()
    r = record["real"]
    second = r["rounds"][1]
    if field == "pause":
        r["paused"] = False
    if field == "resume":
        r["resumed"] = False
    if field == "approval":
        r["registration"] = True
    if field == "role":
        r["market"] = "STOCK"
    if field == "risk":
        second["review_scope"] = "NONBLIND"
    if field == "repeat":
        second["received"] = "FIRST"
    if field == "revision":
        second["revision"]["changed"] = False
    if field == "roll":
        second["test"]["rolls"] = 0
    if field == "worker":
        r["worker"]["observed"] = "invalid"
    if field == "clock":
        r["timing"]["wall_ns"] = 5
    with pytest.raises(ValueError):
        acceptance._prior_observation(record)
