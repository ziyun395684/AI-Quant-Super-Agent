"""Negative controls for the fixed-fixture receipt predicate (not a Docker run)."""

import pytest

from scripts.m02_fixture_docker_state import (
    require_fixture_sigkill_exit,
    require_running_fixture,
)

_CONTAINER = "1" * 64
_BASE = {
    "Running": False,
    "Paused": False,
    "Restarting": False,
    "OOMKilled": False,
    "Dead": False,
    "Error": "",
    "Status": "exited",
    "ExitCode": 137,
    "Pid": 0,
}


def test_exact_container_is_running_then_has_a_settled_non_oom_exit():
    running = dict(_BASE, Status="running", Running=True, ExitCode=0, Pid=412)
    require_running_fixture(_CONTAINER, {"Id": _CONTAINER, "State": running})
    require_fixture_sigkill_exit(_CONTAINER, {"Id": _CONTAINER, "State": _BASE})
    with pytest.raises(RuntimeError, match="healthy running"):
        require_running_fixture(_CONTAINER, {"Id": _CONTAINER, "State": _BASE})
    with pytest.raises(RuntimeError, match="settled non-OOM"):
        require_fixture_sigkill_exit(_CONTAINER, {"Id": _CONTAINER, "State": running})


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("Status", "removing"),
        ("Running", True),
        ("Running", 0),
        ("Paused", True),
        ("Restarting", True),
        ("OOMKilled", True),
        ("Dead", True),
        ("Error", "runtime reported an error"),
        ("ExitCode", 0),
        ("ExitCode", 137.0),
        ("Pid", 418),
        ("Pid", False),
    ],
)
def test_exit_137_alone_is_not_stop_confirmation(field, value):
    with pytest.raises(RuntimeError, match="settled non-OOM"):
        require_fixture_sigkill_exit(
            _CONTAINER, {"Id": _CONTAINER, "State": dict(_BASE, **{field: value})}
        )


@pytest.mark.parametrize("field", tuple(_BASE))
def test_missing_exit_fields_default_to_denied(field):
    partial = {key: value for key, value in _BASE.items() if key != field}
    with pytest.raises(RuntimeError, match="settled non-OOM"):
        require_fixture_sigkill_exit(_CONTAINER, {"Id": _CONTAINER, "State": partial})


@pytest.mark.parametrize("predicate", [require_fixture_sigkill_exit, require_running_fixture])
def test_wrong_container_or_incomplete_inspection_is_rejected(predicate):
    for inspection in ({"Id": "2" * 64, "State": _BASE}, {"State": _BASE}):
        with pytest.raises(RuntimeError, match="identify"):
            predicate(_CONTAINER, inspection)
    with pytest.raises(RuntimeError, match="missing"):
        predicate(_CONTAINER, {"Id": _CONTAINER, "State": []})
