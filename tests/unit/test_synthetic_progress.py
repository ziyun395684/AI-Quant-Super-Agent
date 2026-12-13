from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event

import pytest

from poc.security.synthetic_progress import (
    ProgressDenied,
    ProgressIdentity,
    ProgressUnavailable,
    SyntheticProgressReader,
    SyntheticProjectProgress,
)

_SCHEMA = (
    Path(__file__).resolve().parents[2] / "poc" / "security" / "synthetic_progress_fixture.sql"
).read_text(encoding="utf-8-sig")

_IDENTITIES = {
    "fixture-current": ProgressIdentity("agent-a", "ref-v1"),
    "fixture-rotated": ProgressIdentity("agent-a", "ref-v2"),
    "fixture-foreign": ProgressIdentity("agent-b", "ref-v1"),
    "fixture-admin": ProgressIdentity("admin-a", "ref-admin"),
}


@pytest.fixture
def authority(tmp_path):
    path = tmp_path / "synthetic progress # fixtures.sqlite3"
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.executescript(_SCHEMA)
        conn.executemany(
            "INSERT INTO synthetic_project_progress VALUES (?, ?, ?)",
            [("syn-alpha", 2, 5), ("syn-beta", 7, 9)],
        )
        conn.execute(
            """INSERT INTO synthetic_project_progress_grant
               VALUES ('syn-alpha', 'agent-a', 'ref-v1', unixepoch('now') + 600, 0)"""
        )
    return path


def test_only_exact_grant_reads_two_aggregate_fields(authority):
    reader = SyntheticProgressReader(authority, _IDENTITIES.get)
    assert reader.read("fixture-current", "syn-alpha") == SyntheticProjectProgress(2, 5)


@pytest.mark.parametrize(
    ("credential", "project"),
    [
        ("fixture-current", "syn-beta"),
        ("fixture-current", "syn-missing"),
        ("fixture-current", "production-project"),
        ("fixture-current", "syn-alpha' OR 1=1"),
        ("fixture-rotated", "syn-alpha"),
        ("fixture-foreign", "syn-alpha"),
        ("fixture-admin", "syn-alpha"),
        ("fixture-unknown", "syn-alpha"),
        (None, "syn-alpha"),
    ],
)
def test_missing_or_mismatched_grant_does_not_disclose_project(authority, credential, project):
    reader = SyntheticProgressReader(authority, _IDENTITIES.get)
    with pytest.raises(ProgressDenied, match="^project progress not authorized$"):
        reader.read(credential, project)


def test_stable_reader_observes_expiry_without_credential_change(authority):
    reader = SyntheticProgressReader(authority, _IDENTITIES.get)
    assert reader.read("fixture-current", "syn-alpha").total_tasks == 5
    with closing(sqlite3.connect(authority)) as conn, conn:
        conn.execute("UPDATE synthetic_project_progress_grant SET expires_at = unixepoch('now')")
    with pytest.raises(ProgressDenied):
        reader.read("fixture-current", "syn-alpha")


def test_committed_revocation_wins_before_resource_read(authority):
    entered, resume = Event(), Event()

    def resolve(credential):
        entered.set()
        if not resume.wait(5):
            raise TimeoutError
        return _IDENTITIES.get(credential)

    reader = SyntheticProgressReader(authority, resolve)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(reader.read, "fixture-current", "syn-alpha")
        try:
            assert entered.wait(5)
            with closing(sqlite3.connect(authority)) as conn, conn:
                conn.execute("UPDATE synthetic_project_progress_grant SET revoked = 1")
        finally:
            resume.set()
        with pytest.raises(ProgressDenied):
            pending.result(timeout=5)


def test_missing_authority_is_not_created(tmp_path):
    absent = tmp_path / "missing.sqlite3"
    with pytest.raises(ProgressUnavailable, match="^progress authority unavailable$"):
        SyntheticProgressReader(absent, _IDENTITIES.get).read("fixture-current", "syn-alpha")
    assert not absent.exists()


def test_authority_busy_fails_closed_no_cached_progress(authority):
    reader = SyntheticProgressReader(authority, _IDENTITIES.get)
    assert reader.read("fixture-current", "syn-alpha").completed_tasks == 2
    with closing(sqlite3.connect(authority)) as locked:
        locked.execute("BEGIN EXCLUSIVE")
        with pytest.raises(ProgressUnavailable, match="^progress authority unavailable$"):
            reader.read("fixture-current", "syn-alpha")


def test_missing_grant_table_is_not_equivalent_to_an_open_project(authority):
    reader = SyntheticProgressReader(authority, _IDENTITIES.get)
    with closing(sqlite3.connect(authority)) as conn, conn:
        conn.execute("DROP TABLE synthetic_project_progress_grant")
    with pytest.raises(ProgressUnavailable, match="^progress authority unavailable$"):
        reader.read("fixture-current", "syn-alpha")


def test_identity_outage_even_with_matching_sqlite_grant(authority):
    def unavailable(_credential):
        raise RuntimeError("test identity provider private diagnostics")

    with pytest.raises(ProgressUnavailable, match="^progress identity unavailable$") as exc:
        SyntheticProgressReader(authority, unavailable).read("fixture-current", "syn-alpha")
    assert exc.value.__suppress_context__
