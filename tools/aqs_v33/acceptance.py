"""Local V3.3 evidence checks. Never invoke a command or import code from a receipt."""

import hashlib
import json
import re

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
        isinstance(relative, str) and re.fullmatch(r"[a-zA-Z0-9_./ -]+", relative), "invalid path"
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
        info = path.lstat()
        require(
            not path.is_symlink() and not getattr(info, "st_file_attributes", 0) & 1024,
            "redirected path",
        )
    require(path.is_file() and path.stat().st_nlink == 1, "missing or linked evidence")
    return path


def source_digest(root):
    # Count new/deleted inputs too. Ignore checkout line endings, caches and generated evidence.
    paths = set()
    for folder in (
        "poc",
        "adapters",
        "scripts",
        "tools/aqs_v33",
        "tests",
        "fixtures",
        "config",
        "frontend/src",
        "frontend/mission-e2e",
        "frontend/test",
        "openspec/changes",
        "openspec/specs",
    ):
        for path in (root / folder).rglob("*"):
            if path.suffix.lower() in {
                ".py",
                ".ts",
                ".tsx",
                ".css",
                ".js",
                ".cjs",
                ".html",
                ".json",
                ".yaml",
                ".yml",
                ".sql",
                ".ini",
                ".txt",
                ".toml",
                ".csv",
                ".md",
            }:
                name = path.relative_to(root).as_posix()
                if (
                    name != INPUTS
                    and not path.name.startswith(".")
                    and "__pycache__" not in path.parts
                ):
                    paths.add(name)
    paths.update(
        path.relative_to(root).as_posix()
        for path in (root / "frontend").glob("*")
        if path.suffix in {".ts", ".html", ".json"}
    )
    for name in (
        "pyproject.toml",
        "requirements-test.txt",
        "AGENTS.md",
        "ACCEPTANCE_CRITERIA.md",
        "docs/PRD.md",
        "docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md",
        "docs/PRD-REQUIREMENT-TRACE-INDEX.md",
        "docs/AUTONOMOUS-RESEARCH-RUNBOOK.md",
        "BLOCKERS.md",
    ):
        if (root / name).is_file():
            paths.add(name)
    manifest = {}
    workflows = root / ".github"
    if workflows.is_dir():
        require(workflows.resolve() == workflows, "indirect workflow path")
        paths.add(".github/workflows/ci.yml")
    for name in sorted(paths):
        path = (
            file(workflows, "workflows/ci.yml")
            if name == ".github/workflows/ci.yml"
            else file(root, name)
        )
        body = path.read_bytes().replace(b"\r\n", b"\n")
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
    for cmd in record["commands"]:
        require(
            type(cmd["exit_code"]) is int and cmd["stage"] and cmd["command"] and cmd["log_ref"],
            "invalid command",
        )
        counts = [cmd[k] for k in ("passed", "failed", "skipped")]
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
    return {
        "run": run,
        "head": record["head"],
        "digest": observed,
        "artifacts": len(seen),
        "market": record["market"],
        "track": track,
    }
