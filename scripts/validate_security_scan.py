"""Offline credential/history, configuration and supply-chain scan (MASTER_TODO line 20).

Prints locations and classifications only; never prints matched secret values.
Exit 0 when every check passes, 1 otherwise. Exit 2 when git is unavailable.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PATTERNS = {
    "private_key_block": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "aws_access_key": r"AKIA[0-9A-Z]{16}",
    "github_token": r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b|github_pat_[A-Za-z0-9_]{30,}",
    "openai_key": r"\bsk-[A-Za-z0-9_-]{20,}\b",
    "slack_token": r"\bxox[baprs]-[A-Za-z0-9-]{10,}",
    "google_api_key": r"\bAIza[0-9A-Za-z_-]{35}\b",
    "credential_url": (
        r"\b(?:mysql|postgres(?:ql)?|mongodb|redis|amqp|https?)://[^/\s:@]+:(?P<value>[^/\s@]+)@"
    ),
    "assigned_password": (
        r"(?i)\b(?:password|passwd|pwd|secret|api_key|apikey|access_token|auth_token|"
        r"client_secret)\b\s*[:=]\s*['\"](?P<value>[^'\"\s]{4,})['\"]"
    ),
    "assigned_password_env": (
        r"(?i)\b(?:MYSQL_ROOT_PASSWORD|MYSQL_PASSWORD|MYSQL_APP_PASSWORD|REDIS_PASSWORD|"
        r"DB_PASSWORD|TEST_PASSWORD)\b[ \t]*[:=][ \t]*['\"]?(?P<value>[^\s'\"$#]{4,})"
    ),
    "bearer_literal": (r"(?i)Authorization\s*[:=]\s*['\"]Bearer\s+(?P<value>[A-Za-z0-9._-]{20,})"),
    "high_entropy_secret": (
        r"(?i)(?:token|secret|password)\s*=\s*['\"](?P<value>[A-Za-z0-9+/=_-]{32,})['\"]"
    ),
}
COMPILED = {k: re.compile(v) for k, v in PATTERNS.items()}
PLACEHOLDER = re.compile(
    r"(?i)(example|placeholder|changeme|change-me|change_me|your_|dummy|test|mock|fake|sample|"
    r"fixture|xxx|\$\{|\$[A-Za-z_]|<[^>]+>|\*\*\*|redacted|notsecret|local_only|local-only)"
)
# No path-wide exceptions in the current tree. Negative inputs are built at runtime.
# Old test credential rotated in the M00 handover (B03); file exists only in archive/local-master.
ROTATED_HISTORY_ALLOW = {
    (
        "docs/poc-reports/S1-01-evidence/mysql-connectivity-check.py",
        "assigned_password",
        "d775b346a3366b08f00ed26a68e684c253a8936b",
    )
}
# The scanner rule test itself briefly contained a synthetic literal in c6fb4c9;
# it is a test fixture, not a credential, and the source no longer holds one.
HISTORY_FIXTURE_ALLOW = {
    (
        "tests/unit/test_security_scan_rules.py",
        "assigned_password",
        "c6fb4c9459c280933231ebc7566ba644d0476665",
    ),
    (
        "tests/unit/test_security_scan_rules.py",
        "high_entropy_secret",
        "c6fb4c9459c280933231ebc7566ba644d0476665",
    ),
    # A progress note briefly quoted the negative-test URL literal in f1a3e6f;
    # HEAD text was rewritten, only that immutable commit still holds it.
    ("DEVELOPMENT_PROGRESS.md", "credential_url", "f1a3e6f0da3e455a4b9d649306277ec9f8b67cd8"),
}
# Temporary test workspaces. Only the reviewed introduction commits contain
# the old fixture literals. Current and subsequent versions remain scanned.
RETIRED_TEST_INPUTS = {
    (
        "tests/unit/test_unified_console.py",
        "assigned_password",
        "609a44de45038c7331e2c58e3c5351beb93dee87",
    ),
    (
        "tests/unit/test_x02_host.py",
        "assigned_password",
        "b36833d0c63fcf0bc2ed249ed8c46a3cbaa0e153",
    ),
    (
        "tests/unit/test_x02_station.py",
        "assigned_password",
        "91def5cfa860409f22f798a6c1e0d5dbec67e18c",
    ),
}

# Synthetic API-key fixtures that were introduced with literal values in 2d4f2a0.
# Immutable introduction commit, never a future change to these test files.
SYNTHETIC_FIXTURE_HISTORY_ALLOW = {
    (path, rule, "2d4f2a00866591d078630e986b8684e368efdfae")
    for path, rule in (
        ("tests/unit/test_discussion_llm.py", "openai_key"),
        ("tests/unit/test_llm_hypothesis.py", "openai_key"),
        ("tests/unit/test_llm_hypothesis.py", "assigned_password"),
        ("tests/unit/test_m14_nl_research.py", "openai_key"),
        ("tests/unit/test_m14_nl_research.py", "assigned_password"),
        ("tests/unit/test_role_model_audits.py", "openai_key"),
        ("tests/unit/test_role_model_audits.py", "assigned_password"),
        ("tests/unit/test_role_model_config.py", "credential_url"),
        ("tests/unit/test_role_router.py", "openai_key"),
    )
}


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=False)


def classify(match_text: str) -> str:
    # Only the credential value can be a placeholder, never its key or URL username.
    for rx in COMPILED.values():
        if "value" in rx.groupindex and (match := rx.fullmatch(match_text)):
            match_text = match["value"]
            break
    return "placeholder" if PLACEHOLDER.search(match_text) else "literal"


def scan_tracked() -> tuple[int, list[tuple[str, str, str]]]:
    tracked = git("ls-files", "-z").stdout.decode().split("\0")
    literal_hits: list[tuple[str, str, str]] = []
    count = 0
    for path in tracked:
        if not path:
            continue
        count += 1
        data = (ROOT / path).read_bytes()
        if b"\x00" in data[:4096] or len(data) > 2_000_000:
            continue
        text = data.decode("utf-8", errors="replace")
        for name, rx in COMPILED.items():
            for m in rx.finditer(text):
                if classify(m.group(0)) == "literal":
                    literal_hits.append((path, name, "HEAD"))
                    break
    return count, literal_hits


def scan_history() -> tuple[int, list[tuple[str, str, str]], list[tuple[str, str, str]]]:
    if git("rev-parse", "--is-shallow-repository").stdout.strip() != b"false":
        raise RuntimeError("full history unavailable")
    log = git(
        "log",
        "--all",
        "--root",
        "--no-renames",
        "--diff-merges=first-parent",
        "-p",
        "--no-color",
        "--unified=0",
        "--format=__COMMIT__%H",
    )
    if log.returncode != 0:
        raise RuntimeError("git log failed")
    commits = git("rev-list", "--all", "--count").stdout.decode().strip()
    literal_hits: list[tuple[str, str, str]] = []
    allowed: list[tuple[str, str, str]] = []
    commit = ""
    path = ""
    seen: set[tuple[str, str, str]] = set()
    for line in log.stdout.decode("utf-8", errors="replace").splitlines():
        if line.startswith("__COMMIT__"):
            commit = line[len("__COMMIT__") :]
            path = ""
            continue
        if line.startswith("+++ b/"):
            path = line[6:]
            continue
        if not line.startswith("+") or line.startswith("+++"):
            continue
        body = line[1:]
        for name, rx in COMPILED.items():
            if not any(classify(m.group(0)) == "literal" for m in rx.finditer(body)):
                continue
            key = (path or "?", name, commit[:7])
            identity = (path, name, commit)
            if identity in seen:
                continue
            seen.add(identity)
            if (
                identity
                in ROTATED_HISTORY_ALLOW
                | HISTORY_FIXTURE_ALLOW
                | SYNTHETIC_FIXTURE_HISTORY_ALLOW
                | RETIRED_TEST_INPUTS
            ):
                allowed.append(key)
            else:
                literal_hits.append(key)
    return int(commits), literal_hits, allowed


def config_checks() -> tuple[list[str], list[str]]:
    failures: list[str] = []
    warnings: list[str] = []

    def require(condition: bool, message: str) -> None:
        if not condition:
            failures.append(message)

    # ".secrets/" carries a trailing slash so it matches the ignore rule even in a
    # shallow clone where the local directory is absent (git check-ignore needs the
    # path to look like a directory to match a "/.secrets/" pattern).
    for ignored_path in (".secrets/", ".env"):
        require(
            git("check-ignore", "-q", "--no-index", ignored_path).returncode == 0,
            f"{ignored_path} is not git-ignored",
        )
    tracked = set(git("ls-files").stdout.decode().splitlines())
    sensitive = [
        p
        for p in tracked
        if re.search(
            r"(^|/)\.secrets/|(^|/)\.env$|\.(pem|key|p12|pfx|token)$|credentials\.json$", p
        )
    ]
    require(not sensitive, f"tracked sensitive-name files: {sensitive}")

    compose = (ROOT / "infrastructure/compose.poc.yaml").read_text(encoding="utf-8")
    images = re.findall(r"^\s*image:\s*(\S+)", compose, re.MULTILINE)
    require(
        bool(images) and all("@sha256:" in image for image in images),
        "compose image not digest-pinned",
    )
    for key, _ in re.findall(r"(?im)^[ \t]*(\w*PASSWORD\w*):[ \t]*(\S+)", compose):
        require(key.upper().endswith("_FILE"), f"compose env {key} is not file-based")
    ports = re.findall(r'^\s*-\s*"([^"]+:\d+)"', compose, re.MULTILINE)
    require(
        bool(ports) and all(p.startswith("127.0.0.1:") for p in ports),
        "compose port not loopback-bound",
    )
    require(
        compose.count("MYSQL_ROOT_PASSWORD_FILE") >= 1 and "secrets:" in compose,
        "compose lacks file secrets",
    )
    require("mem_limit:" in compose and "pids_limit:" in compose, "compose lacks resource limits")

    for dockerfile in sorted(ROOT.glob("infrastructure/**/Dockerfile*")):
        for from_line in re.findall(
            r"^FROM\s+(\S+)", dockerfile.read_text(encoding="utf-8"), re.MULTILINE
        ):
            if from_line == "scratch":
                continue
            require(
                "@sha256:" in from_line,
                f"{dockerfile.relative_to(ROOT)} base image not digest-pinned: {from_line}",
            )

    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    require("change-me" in example, ".env.example lacks placeholder values")

    ci = (ROOT / ".github/workflows").glob("*.yml")
    for workflow in ci:
        text = workflow.read_text(encoding="utf-8")
        require("contents: read" in text, f"{workflow.name} lacks read-only contents permission")
        for action in re.findall(r"uses:\s*([^@\s]+)@(\S+)", text):
            if not re.fullmatch(r"[0-9a-f]{40}", action[1]):
                warnings.append(
                    f"{workflow.name}: action {action[0]} pinned by tag {action[1]} (SHA not pinned)"
                )

    pkg = (ROOT / ".tools/openspec/package.json").read_text(encoding="utf-8")
    require('"@fission-ai/openspec": "2.4.0"' in pkg, "openspec CLI version not fixed at 2.4.0")
    require('"tar": "8.1.8"' in pkg, "openspec tar override not fixed at 8.1.8")
    lock = (ROOT / ".tools/openspec/package-lock.json").read_text(encoding="utf-8")
    require(
        re.search(r'"node_modules/tar":\s*\{\s*"version":\s*"8\.1\.8"', lock) is not None,
        "tar lock version mismatch",
    )
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    for dep in re.findall(r'^\s*"([^"]+)"\s*,?\s*$', pyproject, re.MULTILINE):
        if "==" not in dep:
            require(False, f"pyproject dependency not exact-pinned: {dep}")
    frontend = (ROOT / "frontend/package.json").read_text(encoding="utf-8")
    for section in ("dependencies", "devDependencies"):
        block = re.search(rf'"{section}":\s*\{{([^}}]*)\}}', frontend, re.DOTALL)
        require(block is not None, f"frontend package.json missing {section}")
        if block:
            for name, version in re.findall(r'"([^"]+)":\s*"([^"]+)"', block.group(1)):
                require(
                    bool(re.fullmatch(r"\d+\.\d+\.\d+", version)),
                    f"frontend dep {name} not exact: {version}",
                )
    require((ROOT / "uv.lock").exists(), "uv.lock missing")
    return failures, warnings


def main() -> int:
    if git("rev-parse", "--is-inside-work-tree").returncode != 0:
        print("FAIL git repository unavailable")
        return 2
    tracked_count, head_literal = scan_tracked()
    try:
        commits, history_literal, history_allowed = scan_history()
    except RuntimeError:
        print("FAIL full history scan unavailable")
        return 1
    failures, warnings = config_checks()

    report_ok = True
    if head_literal:
        report_ok = False
        for path, name, where in head_literal:
            print(f"FAIL literal secret pattern in tracked file: {name} {path} [{where}]")
    if history_literal:
        report_ok = False
        for path, name, commit in history_literal:
            print(f"FAIL literal secret pattern in history: {name} {path} @ {commit}")
    for path, name, commit in history_allowed:
        disposition = (
            "rotated B03"
            if any(
                path == p and name == n and sha[:7] == commit for p, n, sha in ROTATED_HISTORY_ALLOW
            )
            else "verified synthetic fixture"
        )
        print(f"ALLOW history: {name} {path} @ {commit} ({disposition})")
    for failure in failures:
        print(f"FAIL config: {failure}")
    for warning in warnings:
        print(f"WARN config: {warning}")
    passed = report_ok and not failures
    print(
        f"{'PASS' if passed else 'FAIL'} tracked={tracked_count} history_commits={commits} "
        f"patterns={len(PATTERNS)} placeholder_allow=0 "
        f"rotated_history_allow={len(ROTATED_HISTORY_ALLOW)} warnings={len(warnings)}"
    )
    if passed:
        print(
            "NOTE npm audit for .tools/openspec and frontend is a separate network check; see docs/SECURITY-SCAN-REPORT.md"
        )
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
