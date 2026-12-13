from __future__ import annotations

import hashlib
import json
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import create_engine, inspect, text

from .conftest import DB_NAME, ROOT, _url


def test_db13_whole_test_database_logical_backup_and_isolated_restore(root_password, engine):
    """Dump every table in the synthetic test schema and restore into a new schema."""
    admin = create_engine(_url("root", root_password, "mysql"), pool_pre_ping=True)
    restore_db = f"aqs_db13_restore_{uuid.uuid4().hex[:12]}"
    run_dir = ROOT / "artifacts" / "db13"
    run_dir.mkdir(parents=True, exist_ok=True)
    dump_path = run_dir / f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{restore_db}.sql"
    try:
        inspector = inspect(engine)
        source_tables = sorted(inspector.get_table_names())
        assert source_tables, "DB13 source schema unexpectedly has no tables"
        source_rows = {}
        source_columns = {}
        with engine.connect() as conn:
            for table in source_tables:
                safe = table.replace("`", "``")
                source_rows[table] = conn.execute(text(f"SELECT COUNT(*) FROM `{safe}`")).scalar_one()
                source_columns[table] = [
                    (col["name"], str(col["type"]), col["nullable"])
                    for col in inspect(conn).get_columns(table)
                ]

        # The secret is read only inside the existing MySQL container; it is never
        # placed in host command-line arguments, report output, or the dump itself.
        dump = subprocess.run(
            ["docker", "exec", "aqs-poc-mysql", "sh", "-c",
             'MYSQL_PWD="$(cat /run/secrets/mysql_root_password)" exec mysqldump -h127.0.0.1 '
             f"-uroot --single-transaction --routines --triggers --events {DB_NAME}"],
            check=True, capture_output=True, timeout=300,
        )
        assert dump.stdout, "mysqldump returned an empty artifact"
        dump_path.write_bytes(dump.stdout)
        digest = hashlib.sha256(dump.stdout).hexdigest()

        with admin.begin() as conn:
            conn.execute(text(f"CREATE DATABASE `{restore_db}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci"))
        restored = subprocess.run(
            ["docker", "exec", "-i", "aqs-poc-mysql", "sh", "-c",
             'MYSQL_PWD="$(cat /run/secrets/mysql_root_password)" exec mysql -h127.0.0.1 -uroot '
             f"{restore_db}"],
            input=dump.stdout, check=True, capture_output=True, timeout=300,
        )
        assert not restored.stderr.strip(), "mysql restore emitted diagnostics"

        restored_inspector = inspect(admin)
        assert sorted(restored_inspector.get_table_names(schema=restore_db)) == source_tables
        restored_columns = {
            table: [(col["name"], str(col["type"]), col["nullable"])
                    for col in restored_inspector.get_columns(table, schema=restore_db)]
            for table in source_tables
        }
        assert restored_columns == source_columns
        with admin.connect() as conn:
            restored_rows = {
                table: conn.execute(text(
                    f"SELECT COUNT(*) FROM `{restore_db}`.`{table.replace('`', '``')}`"
                )).scalar_one()
                for table in source_tables
            }
        assert restored_rows == source_rows

        evidence = {
            "test": "DB13 whole synthetic test database logical backup and isolated restore",
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "source_schema": DB_NAME,
            "restore_schema": restore_db,
            "tables": len(source_tables),
            "rows_by_table": source_rows,
            "dump_bytes": len(dump.stdout),
            "sha256": digest,
            "isolated_restore_reconciled": True,
            "secrets_included": False,
        }
        (run_dir / f"{restore_db}.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
        assert dump_path.stat().st_size == len(dump.stdout)
    finally:
        with admin.begin() as conn:
            conn.execute(text(f"DROP DATABASE IF EXISTS `{restore_db}`"))
        admin.dispose()
