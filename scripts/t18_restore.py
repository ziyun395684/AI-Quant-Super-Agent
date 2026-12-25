"""Revalidate one pinned, stopped pre-evaluation incident. Never send, repair or select by results."""

import json
from pathlib import Path

from poc.model_gateway import t18_gateway as gateway
from poc.research import t18_comparison as comparison
from poc.research import t18_history as history
from poc.research import t18_protocol as p
from scripts import t12_operator as op

SOURCE_ID = "t18-stock-261225-2238"
SOURCE = Path(__file__).resolve().parents[1] / "artifacts/v33/T18/run-261225-2238"
PIN = "71afbf757da088b16ca2ddc6c1a039f6d8f9adc1b54939cb34fe71cd0afd2f55"


def validate_calls(events):
    p.require(
        [(e["role"], e["attempt"]) for e in events]
        == [("A00", 1), ("A02", 1), ("A04", 1), ("A04", 2)]
        and len({e["intent"][:32] for e in events}) == 4
        and all(
            e["round"] == 1
            and e["state"] == "SETTLED"
            and e["diagnostic"] == "RECORDED"
            and e["bound_fen"] == 3
            and type(e["estimated_micro_fen"]) is int
            and 0 < e["estimated_micro_fen"] <= e["budget_minor"] * 1000000 <= 3000000
            for e in events
        ),
        "prior calls",
    )
    return sum(e["estimated_micro_fen"] for e in events)


def recover(root, owner, origin, carry, data_root):
    folder = root.parent / SOURCE_ID
    op.ws._root(folder)

    def read(name):
        return op.ui.read_user(folder / (name + ".dpapi"))

    raw = (SOURCE / "result.json").read_bytes()
    p.require(p.digest(raw) == PIN, "receipt")
    receipt = json.loads(raw)
    raw = (SOURCE / "execution.json").read_bytes()
    p.require(
        p.digest(raw)
        == next(
            f["digest"] for f in receipt["artifact_refs"] if f["relative_path"] == "execution.json"
        ),
        "trace",
    )
    terminal = read("terminal")
    plan = read("plan")
    card = read("round-1")
    p.require(
        terminal == json.loads(json.loads(raw)["output"])
        and terminal["state"] == "INVALID_ROLE"
        and terminal["control"] == "STOPPED"
        and terminal["audit"] is True
        and terminal["complete"] is False
        and terminal["approval"] == p.digest(plan) == receipt["real"]["approval"]
        and plan["spec"]["mission_id"] == SOURCE_ID
        and plan["owner"] == p.digest(owner)
        and plan["origin"] == origin
        and plan["carry"] == carry
        and p.digest(plan["history"]) == carry["history"]
        and p.digest(card) == receipt["real"]["rounds"][0]["card_hash"]
        and card["stopped_by"] == "A04"
        and card["state"] == "INVALID_ROLE"
        and not any(
            (folder / (name + ".dpapi")).exists()
            for name in ("r1-frozen", "r1-A05", "r2-opportunities", "round-2", "STOP")
        ),
        "unconsumed",
    )
    events = terminal["events"]
    cost = validate_calls(events)
    pool = history.candidates(data_root, plan["history"], 1)
    decisions = {}
    with op.ws._reader(root / "library.sqlite3", {"model_usage", "personal_model_holds"}) as db:
        for event in events:
            role = event["role"]
            key = event["intent"]
            row = db.execute(
                """SELECT u.estimatedMicroFen,h.fen FROM model_usage u JOIN personal_model_holds h
                   ON u.eventId=h.run AND u.ownerId=h.owner WHERE u.ownerId=? AND u.eventId=?
                   AND u.task='T18' AND u.source='CONTROLLED_HOST' AND u.model=? AND u.role=?""",
                (owner, key[:32], p.MODEL, role),
            ).fetchone()
            p.require(row == (event["estimated_micro_fen"], event["bound_fen"]), "recorded")
            rows = comparison.inputs(role, pool, decisions.get("A00"))
            wire = comparison.envelope(role, rows, "FIRST", event["attempt"] == 2)
            reply = bytes.fromhex(read(key + "-reply")["raw"])
            p.require(
                p.digest(wire) == event["sent_digest"]
                and read(key + "-request")["wire"] == wire.decode()
                and p.digest(reply) == event["reply_digest"]
                and read(key + "-event") == event,
                "wire",
            )
            response = gateway.parse_reply(reply)
            answer = gateway.content(response)
            p.require(
                "stop" not in answer and (role != "A04" or answer.get("id") == rows[0]["id"]),
                "refusal or binding",
            )
            decision = comparison.validate(role, answer, rows, idea=decisions.get("A02"))
            if role != "A04":
                p.require(
                    read("r1-" + role) == decision == card["decisions"][role], "original role"
                )
            # Deterministic precedence: the last already-issued revision supersedes
            # the first. Both must validate. No data-dependent choice between them.
            decisions[role] = decision
    return {
        "source": terminal["approval"],
        "record": PIN,
        "events": events,
        "cost": cost,
        "decision_digest": p.digest(decisions),
        "policy": "last issued A04 (attempt 2), no new round 1 calls",
    }, decisions
