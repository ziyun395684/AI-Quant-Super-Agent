"""Non-commercial public exchange reports. No model, credentials or order interface."""

import hashlib
import json
import os
import re
import time
import urllib.request
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from poc.data.tdx_futures_daily import TdxFuturesBar

HOSTS = {
    "SHFE": ("www.shfe.com.cn",),
    "DCE": ("www.dce.com.cn",),
    "CZCE": ("www.czce.com.cn",),
    "CFFEX": ("www.cffex.com.cn",),
    "GFEX": ("www.gfex.com.cn",),
    "INE": ("www.ine.cn",),
}
MAX_BYTES = 8 * 1024 * 1024
FIELDS = ("open", "high", "low", "close", "settlement")
CONTRACT = re.compile(r"[A-Z]{1,4}\d{2}(?:0[1-9]|1[0-2])", re.ASCII)


def validate_url(url: str, venue: str | None = None) -> None:
    if (
        not isinstance(url, str)
        or not re.fullmatch(r"https://[A-Za-z0-9./_?=,:&-]{1,480}", url)
        or ".." in url
    ):
        raise ValueError("invalid public report URL")
    origin = urlsplit(url).netloc
    if not any(origin in hosts for name, hosts in HOSTS.items() if venue is None or name == venue):
        raise ValueError("unregistered exchange origin")


def number(value: object) -> Decimal:
    if not re.fullmatch(r"[0-9]{1,15}(?:\.[0-9]{1,12})?", str(value)):
        raise ValueError("invalid decimal field")
    return Decimal(str(value))


def check_rows(rows: list[dict], day: date) -> list[dict]:
    seen = set()
    if not rows:
        raise ValueError("empty daily report")
    for row in rows:
        cid = row.get("contract")
        if (
            not isinstance(cid, str)
            or not CONTRACT.fullmatch(cid)
            or cid in seen
            or row.get("day") != day.isoformat()
        ):
            raise ValueError("invalid, duplicate or wrong-day contract")
        seen.add(cid)
        opening, high, low, close, settle = (number(row.get(f)) for f in FIELDS)
        if not (0 < low <= min(opening, close) <= max(opening, close) <= high and settle > 0):
            raise ValueError("invalid price range")
        for key in ("volume", "open_interest"):
            if type(row.get(key)) is not int or not 0 <= row[key] < 10**12:
                raise ValueError("invalid lots")
    return sorted(rows, key=lambda r: r["contract"])


def match_tdx(row: dict, bar: TdxFuturesBar) -> str:
    """The legacy decoder calls the first integer volume. Resolve only on dated proof."""
    if row["day"] != bar.trading_day.isoformat() or any(
        number(row[f]) != getattr(bar, f) for f in FIELDS
    ):
        raise ValueError("TDX date, OHLC or settlement mismatch")
    lots = (row["volume"], row["open_interest"])
    if lots == (bar.volume, bar.open_interest):
        return "VOLUME_OI" if bar.volume != bar.open_interest else "INDISTINGUISHABLE"
    if lots == (bar.open_interest, bar.volume):
        return "OI_VOLUME"
    raise ValueError("TDX volume / open interest mismatch")


def encode(value) -> bytes:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(delete=False, dir=path.parent) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


class Archive:
    """Independent per-day commits. Rebuild from pinned bytes before trusting a cache hit."""

    def __init__(self, root: Path, *, online: bool = False):
        self.root = root
        self.online = online
        self._last = 0.0

    def download(self, url: str) -> bytes:
        validate_url(url)
        if not self.online:
            raise ValueError("network disabled")
        time.sleep(max(0, 0.55 - (time.monotonic() - self._last)))
        self._last = time.monotonic()
        request = urllib.request.Request(
            url,
            headers={"User-Agent": "AQS-Historical-Research/1.0", "Accept-Encoding": "identity"},
        )
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=18) as response:
            if response.status != 200 or response.geturl() != url:
                raise ValueError("unexpected exchange response")
            data = response.read(MAX_BYTES + 1)
            if response.headers.get("Content-Length") and int(
                response.headers["Content-Length"]
            ) != len(data):
                raise ValueError("incomplete response")
        return data

    def _get(self, kind: str, key: str) -> bytes:
        if not re.fullmatch(r"[0-9a-f]{64}", key):
            raise ValueError("invalid snapshot id")
        path = self.root / kind / key
        if not path.is_file() or path.is_symlink() or path.stat().st_size > MAX_BYTES:
            raise ValueError("missing or oversized snapshot")
        data = path.read_bytes()
        if digest(data) != key:
            raise ValueError("snapshot digest mismatch")
        return data

    def _put(self, kind: str, data: bytes) -> str:
        if not 0 < len(data) <= MAX_BYTES:
            raise ValueError("empty or oversized exchange report")
        key = digest(data)
        path = self.root / kind / key
        if path.exists():
            self._get(kind, key)
        else:
            _atomic(path, data)
        return key

    def record(self, key: str) -> dict:
        return json.loads(self._get("manifests", key))

    def _from_record(self, key: str, build):
        record = self.record(key)
        urls = set()

        def read(url):
            validate_url(url, record["venue"])
            if url not in record["sources"]:
                raise ValueError("unbound source")
            urls.add(url)
            return self._get("objects", record["sources"][url]["sha256"])

        result = build(read)
        if urls != set(record["sources"]):
            raise ValueError("changed input set")
        return record, result

    def replay(self, key: str, build):
        record, result = self._from_record(key, build)
        if digest(encode(result)) != record["normalized"]:
            raise ValueError("report parser or input set changed")
        return result

    def reindex(self, venue: str, day: date, build) -> str:
        """Explicit parser upgrade. No network, retain the original dated downloads."""
        if venue not in HOSTS or type(day) is not date:
            raise ValueError("invalid daily key")
        pointer = self.root / "current" / venue / day.isoformat()
        previous = pointer.read_text("ascii")
        record, result = self._from_record(previous, build)
        if (record["venue"], record["day"]) != (venue, day.isoformat()):
            raise ValueError("wrong daily pointer")
        key = self._put("manifests", encode(record | {"normalized": digest(encode(result))}))
        self.replay(key, build)
        if pointer.read_text("ascii") != previous:
            raise ValueError("source changed during reindex")
        _atomic(pointer, key.encode("ascii"))
        return key

    def update(self, venue: str, day: date, build, *, refresh: bool = False) -> str:
        if venue not in HOSTS or type(day) is not date:
            raise ValueError("invalid daily key")
        pointer = self.root / "current" / venue / day.isoformat()
        if pointer.exists() and not refresh:
            key = pointer.read_text("ascii")
            record = self.record(key)
            if (record["venue"], record["day"]) != (venue, day.isoformat()):
                raise ValueError("wrong daily pointer")
            self.replay(key, build)
            return key
        if not self.online:
            raise ValueError("report not cached or refresh disabled")
        sources = {}

        def read(url):
            validate_url(url, venue)
            if url not in sources:
                data = self.download(url)
                sources[url] = {
                    "sha256": self._put("objects", data),
                    "fetched": datetime.now(UTC).isoformat(),
                }
                return data
            return self._get("objects", sources[url]["sha256"])

        result = build(read)
        if not sources:
            raise ValueError("no authoritative source")
        key = self._put(
            "manifests",
            encode(
                {
                    "schema": 1,
                    "venue": venue,
                    "day": day.isoformat(),
                    "sources": sources,
                    "normalized": digest(encode(result)),
                }
            ),
        )
        self.replay(key, build)
        _atomic(pointer, key.encode("ascii"))
        return key
