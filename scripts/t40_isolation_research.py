"""Real T39 synthetic MissionService, with no evaluator inputs mounted."""

import sys
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, "/t40")

from scripts.t40_isolation_common import isolated, read, require, save


def approved(public):
    require(type(public) is dict and set(public) == {"normal", "cross"}, "unexpected case")
    require(public["cross"] == {"status": "NOT_EVALUATED", "outcome": None}, "unexpected failure")
    require(
        public["normal"]
        in (
            {"status": "COMPLETED", "outcome": x}
            for x in ("SUPPORTED_ON_FIXTURE", "FALSIFIED_ON_FIXTURE")
        ),
        "unexpected disclosure",
    )


def research(root):
    from scripts.futures_e2e_fixture import prepare_futures_case

    def snapshot():
        return {f.name: sha256(f.read_bytes()).hexdigest() for f in root.glob("*.db")}

    service, spec, scope = prepare_futures_case(root, "roll")
    try:
        require(
            not (spec.allow_blind or spec.allow_live_orders or spec.allow_real_transport)
            and spec.model_source == "MOCK"
            and spec.data_kind == "SYNTHETIC",
            "project",
        )
        before = snapshot()
        try:
            service.run(replace(spec, market="STOCK"))
        except ValueError as e:
            require(before == snapshot(), "cross-market side effect")
            save(root / "denial.json", {"type": type(e).__name__, "message": str(e)})
        else:
            raise ValueError("stock accepted")
        require(service.plan(spec)["state"] == "PLANNED", "plan")
        result = service.run(spec)
        first, second = result["rounds"]
        require(
            result["market"] == "FUTURES"
            and result["state"] == "COMPLETED"
            and first["reason"] == "ROLL_COST_EROSION"
            and second["status"] == "COMPLETED"
            and second["previous_archive"] == first["archive_digest"]
            and second["replay"]["status"] == "RECONCILED"
            and result["usage"]["model_calls"] == 0
            and result["usage"]["compute_runs"] == 10
            and result["gate_states"]["G6"] == "NOT_RUN"
            and result["admitted_count"] == 0
            and result == service.futures_report(spec.mission_id),
            "research result",
        )
        final = second["evaluation"]
        save(
            root / "candidate.json",
            {
                "protocol": final["protocol_id"],
                "ledger": final["ledger"],
                "version": final["version"],
                "worker": type(service).__name__,
                "rounds": 2,
                "archives": [first["archive_digest"], second["archive_digest"]],
                "model_calls": 0,
                "market": "FUTURES",
                "stock_denied": True,
            },
        )
    finally:
        scope.journal.engine.dispose()


def main():
    require(sys.argv[1:] in (["research"], ["review"]), "research identity")
    review = sys.argv[1] == "review"
    hidden = ("/aqs-blind", "/aqs-input", "/aqs-output", "/audit")
    hidden += () if review else ("/disclosures",)
    readonly = ("/disclosures",) if review else ()
    identity = isolated(10002, hidden, readonly)
    root = Path("/research")
    if review:
        public = read(Path("/disclosures/outcomes.json"))
        approved(public)
        save(root / "reviewed.json", public)
    else:
        research(root)
    require(identity == isolated(10002, hidden, readonly), "identity changed")
    save(root / (sys.argv[1] + "-identity.json"), identity)


if __name__ == "__main__":
    main()
