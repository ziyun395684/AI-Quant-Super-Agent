"""Inspect evidence predicates for the fixed Docker STOP acceptance probe.

They check Docker's reply for one known container. They are not authenticated
receipts and must not be used as a production authorization mechanism.
"""

from collections.abc import Mapping


class InvalidFixtureState(RuntimeError):
    """Docker did not return the exact fixture state required by the probe."""


def _state_for(container_id: str, inspection: object) -> Mapping[str, object]:
    if not isinstance(inspection, Mapping) or inspection.get("Id") != container_id:
        raise InvalidFixtureState("Docker inspection did not identify the fixed container")
    state = inspection.get("State")
    if not isinstance(state, Mapping):
        raise InvalidFixtureState("Docker inspection is missing the fixed container state")
    return state


def require_running_fixture(container_id: str, inspection: object) -> None:
    state = _state_for(container_id, inspection)
    if (
        state.get("Status") != "running"
        or state.get("Running") is not True
        or state.get("Paused") is not False
        or state.get("Restarting") is not False
        or state.get("Dead") is not False
        or state.get("OOMKilled") is not False
        or state.get("Error") != ""
    ):
        raise InvalidFixtureState("fixed fixture was not in a healthy running state before kill")


def require_fixture_sigkill_exit(container_id: str, inspection: object) -> None:
    """Require a matching, settled exit after this probe's successful SIGKILL call."""
    state = _state_for(container_id, inspection)
    exit_code = state.get("ExitCode")
    if (
        state.get("Status") != "exited"
        or state.get("Running") is not False
        or state.get("Paused") is not False
        or state.get("Restarting") is not False
        or state.get("Dead") is not False
        or state.get("OOMKilled") is not False
        or state.get("Error") != ""
        or type(exit_code) is not int
        or exit_code != 137
        or type(state.get("Pid")) is not int
        or state.get("Pid") != 0
    ):
        raise InvalidFixtureState(
            "Docker did not confirm a settled non-OOM SIGKILL exit for the fixture"
        )
