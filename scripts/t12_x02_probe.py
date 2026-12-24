"""Run only synthetic X-02 scenarios with ephemeral, project-owned HTTP fixtures."""

from __future__ import annotations

import argparse
import json
import multiprocessing
import os
import re
import sqlite3
import stat
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poc.model_gateway.x02_offline import OfflineA02, offline, payload, recover

_CRASH = {"reserved": "CANCELLED", "sent": "UNKNOWN", "ack": "VALID_ROLE", "settled": "VALID_ROLE"}
_EXPECTED = {
    "tokenized": "VALID_ROLE",
    "race": "VALID_ROLE",
    "stop_inflight": "VALID_ROLE",
    "stop": "CANCELLED",
    "revoked": "CANCELLED",
    "wrong_ref": "INVALID_ROLE",
    "self_report": "INVALID_ROLE",
    "repair": "INVALID_ROLE",
    "timeout": "UNKNOWN",
    "lost": "UNKNOWN",
    "redirect": "UNKNOWN",
    "refused": "UNKNOWN",
    "oversize": "UNKNOWN",
    "fee_unknown": "UNKNOWN",
    "no_basis": "UNKNOWN",
    "meter_conflict": "UNKNOWN",
    **_CRASH,
}


def _check(ok):
    if not ok:
        raise RuntimeError("X02 offline evidence mismatch")


def _now():
    return datetime.now(UTC).isoformat()


def evidence_directory(run_id, tag):
    if (
        not offline()
        or not re.fullmatch("x02-dev-[a-z0-9-]{1,48}", run_id)
        or not re.fullmatch("host-[a-z0-9-]{1,24}", tag)
    ):
        raise ValueError("LAB_OFFLINE and fresh local evidence ID required")
    root = Path(__file__).resolve().parents[1]
    for part in ("artifacts", "v33", "T12", run_id):
        root = root / part
        root.mkdir(exist_ok=True)
        s = root.lstat()
        if (
            root.is_symlink()
            or getattr(s, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or root.resolve(strict=True) != root
        ):
            raise ValueError("nonlocal evidence destination")
    out = root / tag
    out.mkdir()
    return out


def _observe(host):
    return {
        "received": host.endpoint.received,
        "meter": host.endpoint.meter,
        "accounts": host.accounts(),
        "control": host.control.snapshot().status,
    }


def _crash(directory, phase, sender):
    with OfflineA02(directory, "tokenized") as host:
        req = host.approve()

        def interrupt(*_args, **_kwargs):
            sender.send((req, _observe(host)))
            sender.close()
            os._exit(71)

        if phase == "reserved":
            host.gate.reserve(req, payload())
            interrupt()
        target, method = {
            "sent": (host.gate, "_accept_receipt"),
            "ack": (host.gate, "_settle"),
            "settled": (host, "report"),
        }[phase]
        setattr(target, method, interrupt)
        host.invoke(req)
        raise RuntimeError("missed interruption")


def _interrupted(directory, phase):
    ctx = multiprocessing.get_context("spawn")
    reader, sender = ctx.Pipe(duplex=False)
    child = ctx.Process(target=_crash, args=(directory, phase, sender))
    with reader, sender:
        child.start()
        sender.close()
        try:
            _check(reader.poll(30))
            req, obs = reader.recv()
            child.join(10)
            _check(child.exitcode == 71)
            obs.update(child_pid=child.pid, child_exit=child.exitcode)
        finally:
            if child.is_alive():
                child.terminate()
                child.join(5)
            child.close()
    return req, obs, None


def _normal(directory, case):
    fixture = "tokenized" if case in ("race", "stop", "revoked", "stop_inflight") else case
    with OfflineA02(directory, fixture) as host:
        req = host.approve()
        if case in ("stop", "revoked"):
            host.gate.reserve(req, payload())
            if case == "stop":
                host.stop()
            else:
                host.revoke()
        if case == "stop_inflight":
            accept = host.gate._accept_receipt

            def after_response(key, receipt):
                _check(host.endpoint.received == 1)
                host.stop()
                return accept(key, receipt)

            host.gate._accept_receipt = after_response
        if case == "race":
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(host.invoke, [req] * 8))
            result = results[0]
            _check(all(item == result for item in results))
        else:
            result = host.invoke(req)
        _check(host.invoke(req) == result)
        obs = _observe(host)
    _check(host.endpoint.closed.is_set())
    return req, obs, result


def _snapshot(directory):
    db = directory / "x02.db"
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        row = conn.execute(
            "SELECT state,bound_minor,reservation_id,receipt FROM aqs_model_call_intent"
        ).fetchall()
        _check(len(row) == 1 and row[0][1:3] == (0, None))
        _check(conn.execute("SELECT count(*) FROM aqs_budget_ledger").fetchone() == (0,))
        _check(conn.execute("SELECT count(*) FROM aqs_budget_reservations").fetchone() == (0,))
        balance = conn.execute(
            "SELECT limit_cents,reserved_cents,spent_cents FROM aqs_budget_accounts"
        ).fetchall()
        _check(balance == [(0, 0, 0)] * 4)
        events = [
            s for (s,) in conn.execute("SELECT state FROM aqs_model_call_events ORDER BY sequence")
        ]
        proof = conn.execute("SELECT count(*) FROM x02_proof").fetchone()[0]
        control = conn.execute("SELECT status FROM safety_control_state").fetchone()[0]
        sent = conn.execute("SELECT sent FROM x02_grant").fetchone()[0]
        return {
            "state": row[0][0],
            "sent": sent,
            "events": events,
            "control": control,
            "proof": proof,
            "receipt": json.loads(row[0][3]) if row[0][3] else None,
        }


def _exercise(case, tmp):
    start = _now()
    root = tmp / case
    if case in _CRASH:
        req, obs, report = _interrupted(root, case)
    else:
        req, obs, report = _normal(root, case)
    before = _snapshot(root)
    result = recover(root, req)
    after = _snapshot(root)
    _check(recover(root, req) == result and _snapshot(root) == after)
    _check(report is None or report == result)
    _check(result["outcome"] == _EXPECTED[case] and req.intent_key == result["intent"])
    count = int(case not in ("stop", "revoked", "reserved"))
    _check(obs["received"] == before["sent"] == after["sent"] == count)
    _check(after["events"].count("DISPATCH_INTENT") == count)
    _check(after["state"] == result["state"])
    if count:
        _check(
            obs["meter"]["request_digest"] == req.message_digest
            and obs["meter"]["intent"] == req.intent_key
        )
    if result["state"] == "SETTLED":
        _check(after["proof"] == after["events"].count("SETTLED") == 1)
        _check(all(result[k] == v for k, v in obs["meter"].items()))
        _check(all(result[k] == v for k, v in after["receipt"].items()))
        _check(result["actual_minor"] == 0)
        if case == "tokenized":
            _check(
                result["input_bytes"] != result["input_tokens"]
                and result["output_bytes"] != result["output_tokens"]
            )
    else:
        _check(not after["proof"] and after["receipt"] is None)
    if result["state"] == "UNKNOWN":
        _check(result["actual_minor"] is None and after["control"] != "RUNNING")
    if case in ("stop", "stop_inflight"):
        _check(after["control"] != "RUNNING")
    raw = (root / "x02.db").read_bytes()
    _check(payload() not in raw and b"X02-UNTRUSTED" not in raw)
    return {
        "start": start,
        "end": _now(),
        "case": case,
        "observation": obs,
        "pre_reopen": before,
        "post_reopen": after,
        "result": result,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--tag", required=True)
    args = parser.parse_args()
    out = evidence_directory(args.run_id, args.tag)
    started = _now()
    records = []
    with tempfile.TemporaryDirectory(dir=out) as directory:
        for name in _EXPECTED:
            result = _exercise(name, Path(directory))
            with (out / f"{name}.json").open("x", encoding="utf-8") as handle:
                json.dump(result, handle, indent=2)
            records.append(result)
            print(name, result["observation"]["received"], result["result"]["outcome"], flush=True)
    _check(not Path(directory).exists())
    summary = {
        "task": "T12",
        "state": "WAIT_EXT",
        "real_x02": "NOT_RUN",
        "source": "TEST_TRANSPORT",
        "data": "SYNTHETIC",
        "start": started,
        "end": _now(),
        "cases": len(records),
        "received": sum(r["observation"]["received"] for r in records),
        "actual_external_cost": 0,
        "children_joined": len(_CRASH),
        "temporary_databases_removed": True,
    }
    with (out / "summary.json").open("x", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2)


if __name__ == "__main__":
    main()
