from datetime import date

import pytest

from poc.data.exchange_history import Archive
from scripts import exchange_sync as cli


def test_exclusion_count_is_per_delivery(monkeypatch):
    import warnings

    from poc.data.exchange_venues import UnquotedContracts

    def fake(*args):
        warnings.warn(UnquotedContracts(("SC2701", "SC2702")), stacklevel=2)
        return []

    monkeypatch.setattr(cli, "fetch_day", fake)
    assert cli.report("INE", date(2026, 11, 10), None)["excluded"] == ["SC2701", "SC2702"]


def test_offline_never_fetches(tmp_path, monkeypatch):
    monkeypatch.setattr(Archive, "download", lambda *_: pytest.fail("external access"))
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    assert cli.main(["sync", "--from", "2026-11-10", "--venue", "SHFE"]) == 2
    assert not (tmp_path / "current").exists()


def test_incremental_gaps_and_date_bounds(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    calls = []

    def build(venue, day, read):
        calls.append(day)
        if day.day == 9:
            raise ValueError("unavailable")
        read("https://www.shfe.com.cn/sample")
        return {"rows": [{"day": day.isoformat()}]}

    monkeypatch.setattr(cli, "report", build)
    monkeypatch.setattr(Archive, "download", lambda *_: b"public")
    argv = [
        "sync",
        "--from",
        "2026-11-06",
        "--through",
        "2026-11-10",
        "--online",
        "--venue",
        "SHFE",
    ]
    assert cli.main(argv) == 2
    assert set(calls) == {date(2026, 11, i) for i in (6, 9, 10)}
    assert sorted(p.name for p in (tmp_path / "current" / "SHFE").iterdir()) == [
        "2026-11-06",
        "2026-11-10",
    ]
    with pytest.raises(SystemExit):
        cli.main(["sync", "--from", "2026-11-10", "--through", "2026-11-01", "--online"])
    with pytest.raises(SystemExit):
        cli.main(["sync", "--from", "2026-11-10", "--refresh"])
