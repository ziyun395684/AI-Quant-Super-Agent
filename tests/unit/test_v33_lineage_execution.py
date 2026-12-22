"""T13 execution-local lineage, shared scientific identity (W02 F07)."""

import json
import multiprocessing
import sqlite3
from contextlib import closing
from hashlib import sha256

import pytest

from poc.research import hypothesis_contract as contract

KEY = sha256(b"hypothesis").hexdigest()
OTHER = sha256(b"alternative").hexdigest()
TRAIN = sha256(b"window A").hexdigest()
FRESH = sha256(b"window B").hexdigest()
PROTOCOL = {"hypothesis_id": KEY, "protocol_id": "proto", "trial_cap": 1, "cost_ref": "cost"}
STRATEGY = {"protocol_id": "proto", "strategy_id": "strat", "parameter_space": {"lag": 1}}
RESULT = {
    "strategy_id": "strat",
    "attempt_id": "test",
    "terminal_reason": "BACKTESTED",
    "ledger_ref": "ledger",
}


def _topic(owner):
    return {
        "decision_id": f"decision-{owner}",
        "opportunity_id": f"opportunity-{owner}",
        "selected_ref": "candidate-3",
    }


def _begin(db, owner="alpha", evidence=TRAIN, key=KEY, *, title="one"):
    return contract.begin_lineage(
        db,
        execution_id=owner,
        hypothesis_id=key,
        evidence_digest=evidence,
        topic_payload=_topic(owner),
        hypothesis_payload={"hypothesis_id": key, "hypothesis_key": key, "title": title},
    )


def _append(db, stage, payload, owner="alpha", key=KEY):
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return contract.record_lineage(
        db,
        execution_id=owner,
        hypothesis_id=key,
        decision_id=f"decision-{owner}",
        opportunity_id=f"opportunity-{owner}",
        stage=stage,
        payload_digest=sha256(encoded).hexdigest(),
        payload=payload,
    )


def test_v33_t13_same_claim_fresh_window_and_partial_attempt_never_mix(tmp_path):
    db = tmp_path / "lineage.db"
    first = _begin(db)
    assert first == {
        "execution_id": "alpha",
        "evidence_digest": TRAIN,
        "parent_execution_id": None,
        "change_reason": None,
    }
    protocol = _append(db, "PROTOCOL", PROTOCOL)
    _append(db, "STRATEGY_PARAMS", STRATEGY)
    _append(db, "RESULT", RESULT)
    old = contract.load_lineage(db, KEY)
    assert len(old) == 5 and old[-1].payload == RESULT
    assert all(row.execution_id == "alpha" for row in old)

    second = _begin(db, "beta", FRESH)
    assert second == {
        "execution_id": "beta",
        "evidence_digest": FRESH,
        "parent_execution_id": "alpha",
        "change_reason": "NEW_TRAINING_EVIDENCE",
    }
    beta = contract.load_lineage(db, KEY, execution_id="beta")
    assert [row.stage for row in beta] == ["TOPIC_SELECTION", "HYPOTHESIS"]
    assert all(row.decision_id == "decision-beta" and row.execution_id == "beta" for row in beta)
    assert contract.load_lineage(db, OTHER, execution_id="beta") == ()
    assert contract.load_lineage(db, KEY, execution_id="never-started") == ()
    with pytest.raises(contract.LineageConflict) as error:
        contract.load_lineage(db, KEY)
    assert error.value.code == "AMBIGUOUS_EXECUTION"

    # Retries must not relink to a newer window, issue timestamps or append rows.
    assert _begin(db) == first
    assert _begin(db, "beta", FRESH) == second
    assert _append(db, "PROTOCOL", dict(reversed(PROTOCOL.items()))) == protocol
    assert contract.load_lineage(db, KEY, execution_id="alpha") == old
    assert contract.load_lineage(db, KEY, execution_id="beta") == beta
    assert _begin(db, "gamma", "a" * 64)["parent_execution_id"] == "beta"


def test_v33_t13_same_evidence_cannot_be_renamed_or_reused(tmp_path):
    db = tmp_path / "lineage.db"
    _begin(db)
    _begin(db, "beta", FRESH)
    with pytest.raises(contract.LineageConflict) as error:
        _begin(db, "renamed", "sha256:" + TRAIN.upper(), title="another title")
    assert error.value.code == "NO_NEW_EVIDENCE"
    assert error.value.prior_execution_id == "alpha"
    assert contract.load_lineage(db, KEY, execution_id="renamed") == ()
    assert _begin(db, "competing", TRAIN, OTHER)["parent_execution_id"] is None


def test_v33_t13_rejects_conflicting_retries_and_foreign_stages(tmp_path):
    db = tmp_path / "lineage.db"
    _begin(db)
    _append(db, "PROTOCOL", PROTOCOL)
    original = contract.load_lineage(db, KEY)
    for write in (
        lambda: _begin(db, title="changed"),
        lambda: _begin(db, evidence=FRESH),
        lambda: _begin(db, key=OTHER),
        lambda: _append(db, "PROTOCOL", {**PROTOCOL, "trial_cap": 2}),
        lambda: _append(db, "STRATEGY_PARAMS", STRATEGY, key=OTHER),
    ):
        with pytest.raises(contract.LineageConflict) as error:
            write()
        assert error.value.code == "EXECUTION_CONFLICT"
    with pytest.raises(contract.LineageRejected):
        _append(db, "STRATEGY_PARAMS", {**STRATEGY, "protocol_id": "foreign"})
    with pytest.raises(contract.LineageRejected):
        _append(db, "RESULT", RESULT)
    with pytest.raises(contract.LineageRejected):
        _append(db, "TOPIC_SELECTION", _topic("other"), owner="other")
    assert contract.load_lineage(db, KEY) == original


def test_v33_t13_legacy_owner_is_readable_but_never_a_fallback(tmp_path):
    db = tmp_path / "lineage.db"
    original = _append(db, "TOPIC_SELECTION", _topic(None), owner=None)
    assert original.execution_id is None
    assert contract.load_lineage(db, KEY, execution_id="alpha") == ()
    with pytest.raises(contract.LineageConflict) as error:
        _begin(db)
    assert error.value.code == "LEGACY_EVIDENCE_UNKNOWN"
    assert error.value.prior_execution_id is None
    _begin(db, "another", key=OTHER)
    with pytest.raises(contract.LineageConflict):
        _append(db, "TOPIC_SELECTION", _topic(None), owner=None, key=OTHER)
    assert contract.load_lineage(db, KEY) == (original,)
    assert len(contract.load_lineage(db, OTHER)) == 2


def test_v33_t13_rollback_releases_evidence_and_topic(tmp_path):
    db = tmp_path / "lineage.db"
    _begin(db)
    with closing(sqlite3.connect(db)) as conn:
        conn.execute(
            "CREATE TRIGGER fail_second_stage BEFORE INSERT ON m04_execution_lineage "
            "WHEN NEW.stage='HYPOTHESIS' AND NEW.execution_id='interrupted' "
            "BEGIN SELECT RAISE(ABORT,'interrupted'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="interrupted"):
        _begin(db, "interrupted", FRESH)
    assert contract.load_lineage(db, KEY, execution_id="interrupted") == ()
    assert _begin(db, "retry", FRESH)["parent_execution_id"] == "alpha"


def test_v33_t13_execution_reads_and_retries_reject_damaged_rows(tmp_path):
    db = tmp_path / "lineage.db"
    _begin(db)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("UPDATE m04_execution_lineage SET payload='{}' WHERE stage='HYPOTHESIS'")
    with pytest.raises(contract.LineageTampered):
        contract.load_lineage(db, KEY, execution_id="alpha")
    with pytest.raises(contract.LineageTampered):
        _begin(db)
    with pytest.raises(contract.LineageTampered):
        _append(db, "PROTOCOL", PROTOCOL)


@pytest.mark.parametrize("invalid", ["", "z" * 64, "a" * 63, None])
def test_v33_t13_evidence_requires_a_digest(tmp_path, invalid):
    db = tmp_path / "lineage.db"
    with pytest.raises(contract.LineageRejected):
        _begin(db, evidence=invalid)
    assert contract.load_lineage(db, KEY) == ()


def test_v33_t13_execution_cannot_relabel_the_hypothesis_key(tmp_path):
    db = tmp_path / "lineage.db"
    with pytest.raises(contract.LineageRejected) as error:
        contract.begin_lineage(
            db,
            execution_id="alpha",
            hypothesis_id=KEY,
            evidence_digest=TRAIN,
            topic_payload=_topic("alpha"),
            hypothesis_payload={"hypothesis_id": KEY, "hypothesis_key": OTHER},
        )
    assert error.value.code == "LINEAGE_LINK_MISMATCH"
    assert _begin(db)["parent_execution_id"] is None


def _race(db, owner, barrier, outcomes):
    barrier.wait(timeout=20)
    try:
        outcomes.put(("created", _begin(db, owner)["execution_id"]))
    except contract.LineageConflict as exc:
        outcomes.put((exc.code, exc.prior_execution_id))


def test_v33_t13_two_processes_race_for_one_training_window(tmp_path):
    db = tmp_path / "lineage.db"
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(2)
    with closing(context.Queue()) as queue:
        writers = [
            context.Process(target=_race, args=(db, owner, barrier, queue))
            for owner in ("left", "right")
        ]
        for writer in writers:
            writer.start()
        for writer in writers:
            writer.join(timeout=30)
            assert writer.exitcode == 0
        outcomes = dict(queue.get(timeout=5) for _ in writers)
    assert set(outcomes) == {"created", "NO_NEW_EVIDENCE"}
    assert outcomes["created"] == outcomes["NO_NEW_EVIDENCE"]
    winner = outcomes["created"]
    rows = contract.load_lineage(db, KEY)
    assert len(rows) == 2 and rows[0].payload == _topic(winner)


def test_v33_t13_new_controller_must_claim_a_fresh_execution(tmp_path):
    db = tmp_path / "lineage.db"
    first = _begin(db)
    with pytest.raises(contract.LineageConflict) as conflict:
        contract.begin_lineage(
            db,
            execution_id="alpha",
            hypothesis_id=KEY,
            evidence_digest=TRAIN,
            topic_payload=_topic("alpha"),
            hypothesis_payload={"hypothesis_id": KEY, "hypothesis_key": KEY, "title": "one"},
            require_new=True,
        )
    assert conflict.value.code == "EXECUTION_CONFLICT"
    assert _begin(db) == first
    assert len(contract.load_lineage(db, KEY, execution_id="alpha")) == 2
