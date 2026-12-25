"""T12 Host.2 controller. Synthetic only."""

from contextlib import nullcontext

import pytest

from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.x02_authority import worker_lock
from poc.model_gateway.x02_registration import Layout

from . import test_x02_user_policy as policy

host_lab = policy.host_lab
flash = policy.flash
user_station = policy.user_station


@pytest.mark.parametrize("busy", [True, False])
def test_v33_t12_ready_revocation_acknowledged_only_after_exclusive_lock(user_station, busy):
    h = user_station
    h.approve()
    h.stage("requester", "stop", {"run": h.plan["run"]})
    with worker_lock(Layout.locate(h.root)) if busy else nullcontext():
        status = h.do("stop")
        assert status["phase"] == "REVOKED"
        assert status["control"] == ("STOPPING" if busy else "STOPPED")
    with pytest.raises(CallRejected):
        h.do("execute")
    assert not h.flash.requests
