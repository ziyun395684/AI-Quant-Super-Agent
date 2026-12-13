"""Fixed child-process Mock for the zero-fee model gateway PoC."""

import math
import os
import subprocess
import sys
from pathlib import Path
from threading import Event
from time import monotonic

from poc.model_gateway.offline import Fixture, Outcome, Usage

_RESPONSE = b"fixed-model-response-v1"
_SCRIPT = Path(__file__).resolve().with_name("_fixture_worker.py")
_CASES = {("mock-v1", "respond"): "respond", ("mock-v1", "hold"): "hold"}


class ProcessFixture:
    """Read two fixed cases over a pipe. A cancellation after launch is uncertain."""

    def __init__(self, *, timeout: float, cancelled: Event) -> None:
        if not math.isfinite(timeout) or not 0 < timeout <= 10:
            raise ValueError("fixture timeout must be between zero and ten seconds")
        self._timeout = timeout
        self._cancelled = cancelled

    def __call__(self, key: tuple[str, str]) -> Fixture | None:
        case = _CASES.get(key)
        if case is None:
            return None
        if self._cancelled.is_set():
            return Fixture(Outcome.NOT_SENT)

        deadline = monotonic() + self._timeout
        # Preserve only the OS startup setting required on Windows.
        env = {"SystemRoot": os.environ["SystemRoot"]} if "SystemRoot" in os.environ else {}
        try:
            process = subprocess.Popen(
                [sys.executable, "-I", "-S", str(_SCRIPT), case],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            return Fixture(Outcome.TIMEOUT)

        with process:
            try:
                while not self._cancelled.is_set():
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        break
                    try:
                        output, _ = process.communicate(timeout=min(remaining, 0.05))
                    except subprocess.TimeoutExpired:
                        continue
                    if (
                        process.returncode == 0
                        and output == _RESPONSE
                        and monotonic() < deadline
                        and not self._cancelled.is_set()
                    ):
                        return Fixture(Outcome.RESPONSE, "review", "Fixed Mock output", Usage(2, 1))
                    break
            finally:
                if process.poll() is None:
                    process.kill()
        return Fixture(Outcome.TIMEOUT)
