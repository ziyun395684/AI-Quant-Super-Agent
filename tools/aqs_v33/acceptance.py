"""Local V3.3 evidence checks. Never invoke a command or import code from a receipt."""

import hashlib
import json
import re
import stat

from tools.aqs_v33.check_plan import LEGACY, TASKS, parse
from tools.aqs_v33.verification_replay import require

MARKETS = ("STOCK", "FUTURES")
STOCK_ONLY = {"T16", "T18", "T26", "T27", "T28", "T31", "T33", "T34", "T35", "T42"}
DELIVERY_ONLY = {"T36", "T37", "T38", "T39", "T40", "T43"}
GLOBAL_TASKS = {"T02", "T06", "T08", "T10", "T11", "T41"}
INPUTS = "tools/aqs_v33/verification_baseline.json"
STATUS = ("已验证（本地合成）", "部分（本地合成）", "未实现", "阻塞（外部依赖）", "待决策")


def tasks_for(market):
    require(market in MARKETS, "unknown market")
    excluded = STOCK_ONLY if market == "FUTURES" else DELIVERY_ONLY
    return [k for k in TASKS if k not in excluded]


def hash_file(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def digest(data):
    raw = json.dumps(
        data, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def _unique(items):
    result = {}
    for key, value in items:
        require(key not in result, "duplicate field")
        result[key] = value
    return result


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique)


def file(base, relative):
    """A manifest may reference ordinary portable local files under its own folder."""
    require(
        isinstance(relative, str) and re.fullmatch(r"[a-zA-Z0-9_./ \u4e00-\u9fff，-]+", relative),
        "invalid path",
    )
    path = base
    for part in relative.split("/"):
        require(
            part
            and part.rstrip(". ") == part
            and not part.lower().startswith((".env", ".git", ".aws", ".ssh")),
            "invalid component",
        )
        path = path / part
        _direct(path)
    require(path.is_file() and path.stat().st_nlink == 1, "missing or linked evidence")
    return path


# Freeze the names before opening any content. Source archives need no Git metadata.
# Root-level status and handover documents change after acceptance. The plan and
# the receipt index are checked separately; neither may hash its own result here.
_TREES = frozenset(
    [
        ".agents",
        ".github",
        "adapters",
        "config",
        "docs",
        "fixtures",
        "frontend",
        "infrastructure",
        "openspec",
        "openspec-bootstrap",
        "poc",
        "prototypes",
        "scripts",
        "tests",
        "third_party",
        "tools",
    ]
)
_ROOT_FILES = frozenset(
    [
        ".dockerignore",
        ".env.example",
        ".gitignore",
        ".python-version",
        "ACCEPTANCE_CRITERIA.md",
        "AGENTS.md",
        "AQS_OSS_REUSE_V3_2.zip",
        "BLOCKERS.md",
        "MASTER_TODO_V3_2.md",
        "OSS_INTEGRATION_PLAN_V1.md",
        "OSS_SOURCE_RESEARCH_V1.md",
        "README.md",
        "TECHNICAL_DECISIONS.md",
        "pyproject.toml",
        "requirements-test.txt",
        "uv.lock",
        "pytest.ini",
        "conftest.py",
        "setup.cfg",
        "tox.ini",
        "ruff.toml",
        ".ruff.toml",
    ]
)
_GENERATED = frozenset(
    {
        "frontend/node_modules",
        "frontend/dist",
        "frontend/playwright-report",
        "frontend/test-results",
        "docs/DEVELOPER-HANDOFF.md",
        INPUTS,
    }
)
_TOOL_FILES = (".tools/openspec/package.json", ".tools/openspec/package-lock.json")


def _direct(path):
    info = path.lstat()
    require(
        not path.is_symlink() and not getattr(info, "st_file_attributes", 0) & 1024,
        "redirected path",
    )
    return info


def source_paths(root):
    """List the controlled tree, including extensionless and hidden build inputs."""
    names = []

    def walk(directory):
        for path in directory.iterdir():
            if directory == root and path.name not in _TREES and path.name not in _ROOT_FILES:
                continue
            if path.name in {"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"}:
                continue
            name = path.relative_to(root).as_posix()
            if name in _GENERATED:
                continue
            require(
                path.name.casefold() not in {".git", ".secrets", ".ssh", ".aws"}, "private tree"
            )
            info = _direct(path)
            if stat.S_ISDIR(info.st_mode):
                walk(path)
            else:
                require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "invalid input")
                names.append(name)

    walk(root)
    # Never traverse installed packages, local tool caches or private settings.
    for name in _TOOL_FILES:
        path = root
        for part in name.split("/"):
            path = path / part
            try:
                info = _direct(path)
            except FileNotFoundError:
                break
        else:
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "invalid tool input")
            names.append(name)
    return sorted(names)


def source_digest(root, *, inventory=None):
    names = source_paths(root)
    if inventory is not None:
        require(inventory == digest(names), "source inventory changed")
    manifest = {}
    for name in names:
        path = root / name
        # Only the repository's public template can be an environment file.
        if name != ".env.example":
            require(
                not any(
                    part.lower().startswith((".env", ".aws", ".secrets", ".ssh"))
                    for part in path.relative_to(root).parts
                ),
                "private input",
            )
        body = path.read_bytes()
        if b"\x00" not in body:
            body = body.replace(b"\r\n", b"\n")
        manifest[name] = hashlib.sha256(body).hexdigest()
    return digest(manifest)


def _rows(path):
    lines = path.read_text(encoding="utf8").splitlines()
    rows = {}
    for line in lines:
        if re.match(r"^\|\s*[A-Z]{2,4}-\d{3}\s*\|", line):
            key, *data = [s.strip() for s in line.strip("|").split("|")]
            require(key not in rows, "duplicate requirement")
            rows[key] = data
    return rows


def trace(root):
    plan = file(root, "MASTER_TODO_V3_3.md").read_text(encoding="utf8")
    _, cards, _ = parse(plan)
    policy = plan.split("### 9.1 ", 1)[1].split("### 9.2 ", 1)[0]
    require(policy.strip() and "R1-00" in policy, "missing migration policy")
    migration = {
        key: tail.split("|")[-1].split()
        for key, tail in re.findall(
            r"^\| (R[123]-\d\d[SF]?|[XO]-\d\d[SF]?|P2-\d\d\.\d|P2-AT\d\d) \| (.*)\|$",
            plan.split("### 9.2 ", 1)[1],
            re.MULTILINE,
        )
    }
    require(
        set(migration) == LEGACY and all(len(v) == len(set(v)) for v in migration.values()),
        "unmapped legacy scope",
    )
    prd = _rows(file(root, "docs/PRD.md"))
    audit = _rows(file(root, "docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md"))
    index = _rows(file(root, "docs/PRD-REQUIREMENT-TRACE-INDEX.md"))
    require(len(prd) == 196 and prd.keys() == audit.keys() == index.keys(), "unmapped requirements")
    result = {}
    for key, row in audit.items():
        require(len(row) == 5 and len(index[key]) == 3, "invalid trace row")
        _, state, spec, links, _ = row
        require(state in STATUS and index[key][-1].startswith(state), "trace status mismatch")
        require(not key.startswith("TBD-") or state == "待决策", "TBD not settled by trace")
        paths = [s for s in re.findall(r"`([A-Za-z0-9_./-]+)`", links) if "/" in s]
        changes = re.findall(r"`(openspec/changes/[A-Za-z0-9_-]+)`", spec)
        for change in changes:
            file(root, change + "/tasks.md")
        if state in STATUS[:2]:
            require(paths, "no implementation reference")
            for path in paths:
                if path.endswith("/"):
                    require(
                        (root / path).is_dir() and (root / path).resolve() == root / path,
                        "missing package",
                    )
                else:
                    file(root, path)
        result[key] = {"status": state, "implementation": paths, "changes": changes}
    text = file(root, "BLOCKERS.md").read_text(encoding="utf8")
    blockers = dict(re.findall(r"^(?:\*\*|\| )(B\d\d)(?: — | \| )([A-Z_]+)", text, re.MULTILINE))
    require(all(f"B{i:02}" in blockers for i in range(1, 15)), "incomplete blocker register")
    changes = {}
    for change in sorted((root / "openspec/changes").glob("*/tasks.md")):
        rows = file(root, change.relative_to(root).as_posix()).read_text(encoding="utf8")
        changes[change.parent.name] = len(re.findall(r"^\s*[-*] \[ \]", rows, re.MULTILINE))
    require("phase2-autonomous-research" in changes, "missing research specification")
    return {
        "migration": migration,
        "policy_and_cards": digest([policy, cards]),
        "requirements": result,
        "blockers": blockers,
        "open_changes": changes,
    }


def _prior_observation(record):
    """Keep historical exploration distinct from this offline verification."""
    futures = record.get("task_id") == "T40"
    if not (
        record["track"] == "REAL"
        and record["market"] == ("FUTURES" if futures else "STOCK")
        and record["model_source"] == "EXTERNAL_AUTHORIZED"
        and record["data_kind"] == "LOCAL_HISTORY"
    ):
        return {}
    real = record.get("real", {})
    if not (
        real.get("complete") is True
        and real.get("replay") == "matched"
        and real.get("control") == "STOPPED"
        and real.get("reserved_fen") == 0
    ):
        return {}
    task = record["task_id"]
    if futures:
        rounds = real["rounds"]
        timing = real["timing"]
        worker = real["worker"]
        require(
            real["market"] == "FUTURES"
            and real["registration"] is False
            and real["qualification"] == "NOT_RUN"
            and real["paused"] is True
            and real["resumed"] is True
            and all(re.fullmatch("[0-9a-f]{64}", worker[k]) for k in ("events", "observed"))
            and [r["round"] for r in rounds] == [1, 2]
            and rounds[0]["received"] == "FIRST"
            and rounds[1]["received"] == rounds[0]["feedback"]
            and rounds[1]["revision"]["changed"] is True
            and all(
                type(timing[k]) is int and timing[k] > 0
                for k in ("active_ns", "paused_ns", "wall_ns")
            )
            and timing["wall_ns"] == timing["active_ns"] + timing["paused_ns"],
            "unbound futures experiment",
        )
        for r in rounds:
            test = r["test"]
            require(
                r["state"] == "EVALUATED"
                and r["audit"] == "PASS"
                and r["replay"] == "MATCHED"
                and (r["risk"], r["review_scope"])
                in (("PASS", "NONBLIND"), ("REJECT", "FAILURE_ONLY"))
                and all(
                    type(test[k]) is int and test[k] >= 0
                    for k in ("fills", "rolls", "long", "short")
                )
                and test["fills"] > 0
                and test["rolls"] <= 1
                and 0 < test["long"] + test["short"] <= 3
                and test["roll_scenario"] == ("OBSERVED" if test["rolls"] else "NOT_RUN"),
                "unconfirmed futures ledger",
            )
        return {
            "rounds": 2,
            "wall_ns": timing["wall_ns"],
            "rolls": sum(r["test"]["rolls"] for r in rounds),
            "candidate_test_short": "OBSERVED"
            if any(r["test"]["short"] for r in rounds)
            else "NOT_RUN",
            "risk": [r["risk"] for r in rounds],
        }
    if task == "T28" and real.get("inference") == "INCONCLUSIVE" and real.get("promotion") is False:
        return {"inference": "INCONCLUSIVE"}
    if task == "T18" and len(real.get("rounds", [])) == 2:
        return {"rounds": 2}
    if task == "T35":
        report = real["report"]
        timing = real["timing"]
        require(
            report["approval"] == real["approval"]
            and report["status"] == "STOPPED"
            and report["paused"] is True
            and report["resumed"] is True
            and [r["round"] for r in report["rounds"]] == [1, 2]
            and all(r["audit"] == "PASS" and r["replay"] == "MATCHED" for r in report["rounds"])
            and all(
                type(timing[k]) is int and timing[k] > 0
                for k in ("active_ns", "paused_ns", "wall_ns")
            )
            and timing["wall_ns"] == timing["active_ns"] + timing["paused_ns"],
            "short observation mismatch",
        )
        return {"rounds": 2, "wall_ns": timing["wall_ns"]}
    return {}


def receipt(store, task, row, pin):
    track, _, state, run = row
    require(
        task in TASKS and state == "PASS" and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}", run),
        "unbound run",
    )
    path = file(store, f"{task}/{run}/result.json")
    observed = hash_file(path)
    require(observed == pin, "receipt changed since review")
    record = load(path)
    for k, v in {
        "schema": "AQS.V33.Result.1",
        "task_id": task,
        "run_id": run,
        "track": track,
        "state": "PASS",
    }.items():
        require(record[k] == v, "receipt identity mismatch")
    for k in (
        "scope",
        "head",
        "worktree_digest",
        "model_source",
        "data_kind",
        "business_result",
        "market",
    ):
        require(
            type(record[k]) is str and record[k].strip() not in ("", "-", "null"),
            "incomplete scope",
        )
    require(re.fullmatch("[0-9a-f]{40}", record["head"]), "invalid source revision")
    if task not in GLOBAL_TASKS:
        require(
            record["market"] == ("FUTURES" if task in DELIVERY_ONLY else "STOCK"), "wrong market"
        )
    for group in ("commands", "assertions", "artifact_refs"):
        require(type(record[group]) is list and record[group], "missing proof")
    passed = 0
    lost = {}
    for cmd in record["commands"]:
        require(
            "exit_code" in cmd and cmd["stage"] and cmd["command"] and cmd["log_ref"],
            "invalid command",
        )
        counts = [cmd[k] for k in ("passed", "failed", "skipped")]
        if cmd.get("outcome") == "INCOMPLETE":
            # Non-counting HOST diagnostics require a separate, pinned interruption log.
            require(
                track == "HOST"
                and cmd["exit_code"] is None
                and all(type(n) is int and n == 0 for n in counts)
                and cmd["log_ref"] not in lost,
                "invalid interrupted observation",
            )
            lost[cmd["log_ref"]] = cmd
            continue
        require(type(cmd["exit_code"]) is int, "invalid exit code")
        # Old non-test commands use null for all three counters.
        if counts == [None, None, None]:
            continue
        require(all(type(n) is int and n >= 0 for n in counts), "invalid command counts")
        if cmd["exit_code"] == 0:
            require(cmd["failed"] == 0, "conflicting successful command")
            passed += cmd["passed"]
    require(passed > 0, "no verified tests")
    for check in record["assertions"]:
        require(
            check["verdict"] == "PASS"
            and check["id"]
            and check["evidence_ref"]
            and all(check["evidence_ref"] != name for name in lost)
            and check["expected"] is not None
            and check["observed"] is not None,
            "unconfirmed assertion",
        )
    seen = set()
    for ref in record["artifact_refs"]:
        name = ref["relative_path"]
        require(ref["kind"] and name.casefold() not in seen, "repeated artifact")
        seen.add(name.casefold())
        item = file(path.parent, name)
        checksum = ref["digest"].removeprefix("sha256:")
        require(
            re.fullmatch("[0-9a-f]{64}", checksum) and checksum == hash_file(item),
            "artifact changed",
        )
    if lost:
        # Bind every reference by its exact inventoried spelling before counting
        # completed stages. A diagnostic cannot double as a successful run.
        listed = {ref["relative_path"] for ref in record["artifact_refs"]}
        completed = listed - lost.keys()
        stages = {cmd["stage"] for cmd in lost.values()}
        require(
            len(stages) == len(lost)
            and all(
                cmd["log_ref"] in completed and cmd["stage"] not in stages
                for cmd in record["commands"]
                if cmd.get("outcome") != "INCOMPLETE"
            )
            and all(c["evidence_ref"] in completed for c in record["assertions"]),
            "ambiguous interruption",
        )
    for name, cmd in lost.items():
        require(
            any(
                r["relative_path"] == name and r["kind"] == "json" for r in record["artifact_refs"]
            ),
            "missing interruption record",
        )
        log = load(file(path.parent, name))
        require(
            log["command"] == cmd["command"]
            and log["exit_code"] is None
            and log["worker_exit_code"] is None
            and log["status"] == "INCOMPLETE"
            and log["reason"],
            "unverified interruption",
        )
    return {
        "run": run,
        "incomplete": [c["stage"] for c in lost.values()],
        "observed": _prior_observation(record),
        "head": record["head"],
        "digest": observed,
        "artifacts": len(seen),
        "market": record["market"],
        "track": track,
    }
