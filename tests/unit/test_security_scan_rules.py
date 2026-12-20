"""Checks for the offline credential/config/supply-chain scan (MASTER_TODO line 20)."""

import importlib.util
import subprocess
import sys
from pathlib import Path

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


def test_rotated_history_credential_is_absent_from_head():
    allowed = _scan_module().ROTATED_HISTORY_ALLOW
    path, name, sha = next(iter(allowed))
    assert path == ROTATED_PATH and name == "assigned_password"
    # The rotated commit lives only on a local-only archive ref that is never pushed
    # to the remote. A clean CI clone therefore cannot resolve it. Verify the
    # "credential existed before rotation" evidence when the commit is present
    # (local full clone), and always assert the security invariant: HEAD is clean.
    commit_present = (
        subprocess.run(["git", "cat-file", "-e", f"{sha}^{{commit}}"], cwd=ROOT, check=False).returncode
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
