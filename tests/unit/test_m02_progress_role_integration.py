"""Mixed-worktree proof with the existing role authorizer, not a deployed IdP."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from poc.security.authz import Action, Principal, Role, ServerAuthorizer
from poc.security.synthetic_progress import (
    ProgressDenied,
    ProgressIdentity,
    SyntheticProgressReader,
    SyntheticProjectProgress,
)


def test_role_authorizer_and_resource_grant_must_both_pass(tmp_path):
    path = tmp_path / "role-and-grant.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(
            (
                Path(__file__).resolve().parents[2] / "poc/security/synthetic_progress_fixture.sql"
            ).read_text(encoding="utf-8-sig")
        )
        db.execute("INSERT INTO synthetic_project_progress VALUES ('syn-alpha', 1, 3)")
        db.execute(
            """INSERT INTO synthetic_project_progress_grant
               VALUES ('syn-alpha', 'agent-a', 'ref-a', unixepoch('now') + 600, 0)"""
        )
    verified = {
        "fixture-agent": Principal("agent-a", Role.SPECIALIST, "ref-a"),
        "fixture-admin": Principal("admin-a", Role.HUMAN_ADMIN, "ref-admin"),
    }
    authorizer = ServerAuthorizer(verified.get)

    def role_checked_identity(credential):
        principal = authorizer.require(credential, Action.VIEW_AUTHORIZED_PROGRESS)
        return ProgressIdentity(principal.subject_id, principal.credential_id)

    reader = SyntheticProgressReader(path, role_checked_identity)
    assert reader.read("fixture-agent", "syn-alpha") == SyntheticProjectProgress(1, 3)
    with pytest.raises(ProgressDenied):
        reader.read("fixture-admin", "syn-alpha")
    del verified["fixture-agent"]
    with pytest.raises(ProgressDenied):
        reader.read("fixture-agent", "syn-alpha")
