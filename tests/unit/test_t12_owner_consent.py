"""A synthetic activated user only. This test never enters any deployment path."""

import os
import secrets
import sqlite3
from contextlib import closing

import pytest

from poc.dashboard.workspace_console import activate_workspace, prepare_workspace
from poc.model_gateway.call_gate import CallRejected
from poc.security.workspace_accounts import AccountError
from scripts import t12_enroll as ui


@pytest.mark.skipif(os.name != "nt", reason="temporary DPAPI user")
@pytest.mark.parametrize("case", ["match", "different_owner", "wrong_password"])
def test_fresh_login_and_logout(case, tmp_path, monkeypatch, capsys):
    root = tmp_path / "new"
    owner = prepare_workspace(root)["id"]
    password = secrets.token_urlsafe(24)
    activate_workspace(root, password)
    monkeypatch.setattr(ui, "attached", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: "YES")
    monkeypatch.setattr(
        ui.getpass,
        "getpass",
        lambda _: password if case != "wrong_password" else secrets.token_urlsafe(24),
    )
    system = "a" * 64
    if case == "match":
        issuer = ui.consent(root, owner, system)
        assert len(issuer.public_key().public_bytes_raw()) == 32
    else:
        with pytest.raises((AccountError, CallRejected)):
            ui.consent(root, "b" * 32 if case == "different_owner" else owner, system)
    with closing(sqlite3.connect(root / "accounts.sqlite3")) as conn:
        assert not conn.execute("select count(*) from workspace_session").fetchone()[0]
    assert not (root / "owners" / owner).exists()
    logs = capsys.readouterr()
    assert password not in logs.out + logs.err
    assert owner not in logs.out + logs.err
