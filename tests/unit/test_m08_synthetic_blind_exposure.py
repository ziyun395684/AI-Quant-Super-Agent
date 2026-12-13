from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier

import pytest

from poc.security.synthetic_blind_exposure import (
    ExposureConflict,
    ExposureKind,
    SyntheticBlindExposure,
    SyntheticBlindWindow,
)

LINEAGE = "SYNTH-LINEAGE"


def window(start, stop, *, series="SYNTH-SERIES"):
    return SyntheticBlindWindow(series, date(2024, 1, start), date(2024, 1, stop))


@pytest.mark.parametrize("kind", list(ExposureKind))
def test_valid_overlap_survives_reopen_without_treating_adjacent_windows_as_exposed(tmp_path, kind):
    path = tmp_path / "exposure.sqlite"
    exposure = SyntheticBlindExposure(path)
    exposure.record("SYNTH-RECORD", LINEAGE, window(5, 10), kind)
    exposure.record("SYNTH-RECORD", LINEAGE, window(5, 10), kind)
    reopened = SyntheticBlindExposure(path)
    assert reopened.recorded_overlap(LINEAGE, window(1, 6))
    assert reopened.recorded_overlap(LINEAGE, window(9, 12))
    assert not reopened.recorded_overlap(LINEAGE, window(1, 5))
    assert not reopened.recorded_overlap(LINEAGE, window(10, 12))
    assert not reopened.recorded_overlap("SYNTH-OTHER", window(5, 10))
    assert not reopened.recorded_overlap(LINEAGE, window(5, 10, series="SYNTH-ANOTHER"))


def test_distinct_concurrent_payload_cannot_overwrite_exposure(tmp_path):
    exposure = SyntheticBlindExposure(tmp_path / "exposure.sqlite")
    aligned = Barrier(2, timeout=5)

    def record(candidate):
        aligned.wait()
        try:
            exposure.record("SYNTH-RECORD", LINEAGE, candidate, ExposureKind.DATA_SEEN)
        except ExposureConflict:
            return None
        return candidate

    early, late = window(1, 3), window(10, 12)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(record, (early, late)))
    assert results.count(None) == 1
    for candidate in (early, late):
        assert exposure.recorded_overlap(LINEAGE, candidate) == (candidate in results)


def test_untrusted_window_or_unsynthetic_identifier_rejected(tmp_path):
    exposure = SyntheticBlindExposure(tmp_path / "exposure.sqlite")
    with pytest.raises(ValueError, match="half-open"):
        window(7, 7)
    with pytest.raises(ValueError, match="identifier"):
        window(1, 2, series="real-series")
    with pytest.raises(ValueError, match="identifier"):
        exposure.recorded_overlap("unregistered-lineage", window(1, 2))
