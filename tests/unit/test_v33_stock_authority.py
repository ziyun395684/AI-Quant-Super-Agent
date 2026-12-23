"""T26 task authority must hold inside A08 writes, including the final check."""

import pytest

from poc.replay import lab_stock_replay
from poc.research import mission_service
from poc.research.stock_gate_evidence import _ReviewedReplay
from poc.security.control import OperationBlocked

from .test_v33_stock_e2e import example, read


@pytest.mark.parametrize("boundary", ["claim", "step", "finish", "expired"])
def test_v33_t26_no_effect_after_task_ineligible(tmp_path, monkeypatch, boundary):
    with example(tmp_path, "candidate") as (service, spec, _scope):
        db = tmp_path / "stock-replay.db"
        seen = []
        if boundary == "expired":
            original = lab_stock_replay.apply_day

            def expire(*args, **kwargs):
                original(*args, **kwargs)
                now = mission_service.time()
                monkeypatch.setattr(mission_service, "time", lambda: now + spec.limits.wall_seconds)
                seen.append("expired")

            step = _ReviewedReplay.step

            def expire_during_replay(*args, **kwargs):
                monkeypatch.setattr(lab_stock_replay, "apply_day", expire)
                return step(*args, **kwargs)

            monkeypatch.setattr(_ReviewedReplay, "step", expire_during_replay)
        else:
            original = getattr(_ReviewedReplay, boundary)

            def pause(*args, **kwargs):
                seen.append(service.pause(spec.mission_id)["state"])
                return original(*args, **kwargs)

            monkeypatch.setattr(_ReviewedReplay, boundary, pause)

        with pytest.raises((ValueError, OperationBlocked)):
            service.run_stock(spec)
        assert seen == ["expired" if boundary == "expired" else "PAUSED"]
        assert read(tmp_path / "tasks.db", "SELECT count(*) FROM aqs_stock_projections") == [(0,)]
        if boundary == "claim":
            if db.exists():
                assert not read(
                    db, "SELECT name FROM sqlite_master WHERE name='lab_stock_checkpoint'"
                )
        else:
            assert read(db, "SELECT count(*) FROM lab_stock_replays") == [(0,)]
            events = read(db, "SELECT count(*) FROM lab_stock_events")[0][0]
            assert (events > 0) if boundary == "finish" else (events == 0)
            assert read(db, "SELECT sequence,published FROM lab_stock_checkpoint") == [
                (events, None)
            ]
        if boundary != "expired":
            assert service.resume(spec.mission_id)["state"] != "PAUSED"
            with pytest.raises(ValueError):
                service.run_stock(spec)
            assert read(tmp_path / "tasks.db", "SELECT count(*) FROM aqs_stock_projections") == [
                (0,)
            ]
