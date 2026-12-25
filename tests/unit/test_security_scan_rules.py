"""Checks for the offline credential/config/supply-chain scan (MASTER_TODO line 20)."""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "validate_security_scan.py"
ROTATED_PATH = "docs/poc-reports/S1-01-evidence/mysql-connectivity-check.py"


def _scan_module():
    spec = importlib.util.spec_from_file_location("validate_security_scan", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_placeholder_matches_are_not_literal_secrets():
    scan = _scan_module()
    assert scan.classify("password='change-me-local-only'") == "placeholder"
    assert scan.classify("password=" + "'" + "a" * 40 + "'") == "literal"


@pytest.mark.parametrize(
    "prefix,suffix,rule",
    [
        ("TEST_PASSWORD=", "", "assigned_password_env"),
        ("TEST_PASSWORD: '", "'", "assigned_password_env"),
        ("https://test:", "@host.invalid", "credential_url"),
        ("https://u:", "@example.invalid", "credential_url"),
    ],
)
def test_review_placeholder_scope(tmp_path, monkeypatch, capsys, prefix, suffix, rule):
    scan = _scan_module()
    monkeypatch.setattr(scan, "ROOT", tmp_path)
    monkeypatch.setattr(scan, "config_checks", lambda: ([], []))

    def git(*args):
        return subprocess.run(["git", *args], cwd=tmp_path, capture_output=True, check=True)

    git("init", "-q")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    target = tmp_path / "synthetic.txt"
    value = "Z" * 24
    target.write_text(prefix + "change-me" + suffix + "\n", encoding="utf-8")
    git("add", "--", target.name)
    git("commit", "-qm", "placeholder")
    assert not scan.scan_tracked()[1]
    assert not scan.scan_history()[1]
    assert scan.main() == 0
    capsys.readouterr()

    target.write_text(prefix + value + suffix + "\n", encoding="utf-8")
    git("add", "--", target.name)
    git("commit", "-qm", "synthetic negative")
    assert scan.main() == 1
    output = capsys.readouterr().out
    assert value not in output
    assert f"tracked file: {rule} {target.name}" in output
    assert f"history: {rule} {target.name}" in output

    target.write_text("clean\n", encoding="utf-8")
    git("add", "--", target.name)
    git("commit", "-qm", "remove synthetic negative")
    assert not scan.scan_tracked()[1]
    assert scan.main() == 1
    output = capsys.readouterr().out
    assert value not in output
    assert "tracked file:" not in output
    assert f"history: {rule} {target.name}" in output


def test_rotated_history_credential_is_absent_from_head():
    allowed = _scan_module().ROTATED_HISTORY_ALLOW
    path, name, sha = next(iter(allowed))
    assert path == ROTATED_PATH and name == "assigned_password"
    # The rotated commit lives only on a local-only archive ref that is never pushed
    # to the remote. A clean CI clone therefore cannot resolve it. Verify the
    # "credential existed before rotation" evidence when the commit is present
    # (local full clone), and always assert the security invariant: HEAD is clean.
    commit_present = (
        subprocess.run(
            ["git", "cat-file", "-e", f"{sha}^{{commit}}"], cwd=ROOT, check=False
        ).returncode
        == 0
    )
    if commit_present:
        assert (
            subprocess.run(
                ["git", "cat-file", "-e", f"{sha}:{path}"], cwd=ROOT, check=False
            ).returncode
            == 0
        )
    assert (
        subprocess.run(["git", "cat-file", "-e", f"HEAD:{path}"], cwd=ROOT, check=False).returncode
        != 0
    )


def test_offline_security_scan_passes():
    completed = subprocess.run(
        [sys.executable, str(SCRIPT)], cwd=ROOT, capture_output=True, text=True, check=False
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "PASS tracked=" in completed.stdout
    assert "FAIL" not in completed.stdout


@pytest.mark.parametrize(
    "path,rule",
    [
        ("tests/unit/test_role_router.py", "openai_key"),
        ("tests/unit/test_role_model_config.py", "credential_url"),
        ("infrastructure/compose.poc.yaml", "assigned_password_env"),
    ],
)
def test_v33_t06_new_hits_not_hidden_by_historical_path(tmp_path, monkeypatch, path, rule):
    scan = _scan_module()
    monkeypatch.setattr(scan, "ROOT", tmp_path)

    def git(*args):
        return subprocess.run(["git", *args], cwd=tmp_path, capture_output=True, check=True)

    git("init", "-q")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    target = tmp_path / path
    target.parent.mkdir(parents=True)
    literals = {
        "openai_key": "sk" + "-" + "Z" * 32,
        "credential_url": "https" + "://" + "u:" + "Z" * 12 + "@example.invalid",
        "assigned_password_env": "MYSQL_PASSWORD" + ": " + "Z" * 12,
    }
    # First match is a placeholder; the later literal must still be considered.
    target.write_text(
        literals[rule].replace("Z" * (32 if rule == "openai_key" else 12), "fixture" * 5)
        + " "
        + literals[rule]
        + "\n",
        encoding="utf-8",
    )
    git("add", "--", path)
    git("commit", "-qm", "synthetic regression")
    assert (path, rule, "HEAD") in scan.scan_tracked()[1]
    assert any(hit[:2] == (path, rule) for hit in scan.scan_history()[1])
    # Removing the working-tree value must not hide the historical violation.
    target.write_text("clean\n", encoding="utf-8")
    git("add", "--", path)
    git("commit", "-qm", "remove synthetic regression")
    assert not scan.scan_tracked()[1]
    assert any(hit[:2] == (path, rule) for hit in scan.scan_history()[1])


def test_v33_t06_shallow_repository_is_not_full_history(tmp_path, monkeypatch):
    shallow = tmp_path / "shallow"
    subprocess.run(
        ["git", "clone", "--quiet", "--depth=1", "--no-local", str(ROOT), str(shallow)],
        check=True,
        capture_output=True,
    )
    scan = _scan_module()
    monkeypatch.setattr(scan, "ROOT", shallow)
    with pytest.raises(RuntimeError, match="full history unavailable"):
        scan.scan_history()


@pytest.mark.parametrize(
    ("path", "rule"),
    [
        ("tests/unit/test_role_router.py", "openai_key"),
        ("tests/unit/test_unified_console.py", "assigned_password"),
        ("tests/unit/test_x02_host.py", "assigned_password"),
        ("tests/unit/test_x02_station.py", "assigned_password"),
    ],
)
def test_v33_t06_history_exceptions_exact_commit(tmp_path, monkeypatch, path, rule):
    scan = _scan_module()
    monkeypatch.setattr(scan, "ROOT", tmp_path)
    retired = scan.SYNTHETIC_FIXTURE_HISTORY_ALLOW | scan.RETIRED_TEST_INPUTS
    old = next(c for p, r, c in retired if (p, r) == (path, rule))
    new = old[:7] + "f" * 33
    assert new != old
    literal = "sk" + "-" + "Z" * 32 if rule == "openai_key" else "password=" + repr("Z" * 20)
    patch = "\n".join(f"__COMMIT__{c}\n+++ b/{path}\n+{literal}" for c in (old, new))

    def git(*args):
        stdout = (
            b"false\n"
            if args[0] == "rev-parse"
            else b"2\n"
            if args[0] == "rev-list"
            else patch.encode()
        )
        return subprocess.CompletedProcess(args, 0, stdout, b"")

    monkeypatch.setattr(scan, "git", git)
    _, denied, allowed = scan.scan_history()
    assert len(denied) == len(allowed) == 1
