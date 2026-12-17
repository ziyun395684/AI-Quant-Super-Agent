"""Deterministic local instrument resolution for typed chat research plans.

The A00 model only extracts a market and the user's instrument words; this
module maps them onto a concrete local file (a TDX main-continuous
``<market>#<code>L9.day`` file or an A-share daily CSV) without guessing.
Missing directories, unknown names and ambiguous groups return an explicit
issue and optional candidates instead of inventing a contract.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

_MARKETS = ("futures", "stock")
_MAIN_FILE = re.compile(r"^([0-9]{2})#([A-Z0-9]+L9)\.day$")
_CONTRACT = re.compile(r"^([0-9]{2})#([A-Z0-9]+?)(?:L9)?$")
_STOCK_CODE = re.compile(r"^(?:SH|SZ|BJ)?([0-9]{6})$", re.IGNORECASE)
_SUFFIXES = (
    "主力连续合约",
    "连续合约",
    "主力合约",
    "主力连续",
    "主连",
    "连续",
    "主力",
    "期货",
)

# Canonical name first, followed by accepted aliases; codes are TDX base symbols.
FUTURES_NAMES: dict[str, tuple[str, ...]] = {
    "A": ("豆一", "黄大豆1号", "大豆"),
    "AD": ("铸造铝合金",),
    "AG": ("沪银", "白银", "白银期货"),
    "AL": ("沪铝", "铝"),
    "AO": ("氧化铝",),
    "AP": ("苹果", "红富士苹果"),
    "AU": ("沪金", "黄金", "黄金期货"),
    "B": ("豆二", "黄大豆2号"),
    "BB": ("胶合板",),
    "BC": ("国际铜", "阴极铜"),
    "BR": ("合成橡胶", "丁二烯橡胶"),
    "BU": ("沥青", "石油沥青"),
    "BZ": ("纯苯", "苯"),
    "C": ("玉米",),
    "CF": ("棉花", "郑棉"),
    "CJ": ("红枣", "灰枣"),
    "CS": ("玉米淀粉", "淀粉"),
    "CU": ("沪铜", "铜", "铜期货"),
    "CY": ("棉纱",),
    "EB": ("苯乙烯",),
    "EC": ("集运欧线", "集运指数"),
    "EG": ("乙二醇",),
    "FB": ("纤维板",),
    "FG": ("玻璃", "平板玻璃"),
    "FU": ("燃料油",),
    "HC": ("热卷", "热轧卷板", "热轧板卷"),
    "I": ("铁矿石", "铁矿"),
    "IC": ("中证500", "中证500股指"),
    "IF": ("沪深300", "沪深300股指"),
    "IH": ("上证50", "上证50股指"),
    "IM": ("中证1000", "中证1000股指"),
    "J": ("焦炭", "冶金焦炭"),
    "JD": ("鸡蛋",),
    "JM": ("焦煤", "炼焦煤"),
    "L": ("塑料", "聚乙烯", "LLDPE"),
    "LC": ("碳酸锂",),
    "LG": ("原木",),
    "LH": ("生猪",),
    "LU": ("低硫燃料油", "低硫燃油"),
    "M": ("豆粕",),
    "MA": ("甲醇",),
    "NI": ("沪镍", "镍"),
    "NR": ("20号胶", "天然橡胶20号"),
    "OI": ("菜油", "菜籽油"),
    "P": ("棕榈油", "棕油"),
    "PB": ("沪铅", "铅"),
    "PD": ("钯", "钯金"),
    "PF": ("短纤", "涤纶短纤"),
    "PG": ("液化石油气", "LPG"),
    "PK": ("花生", "花生仁"),
    "PP": ("聚丙烯", "PP"),
    "PR": ("瓶片", "聚酯瓶片"),
    "PS": ("多晶硅",),
    "PT": ("铂", "铂金"),
    "PX": ("对二甲苯",),
    "RB": ("螺纹钢", "螺纹"),
    "RM": ("菜粕", "菜籽粕"),
    "RR": ("粳米",),
    "RS": ("油菜籽", "菜籽"),
    "RU": ("天然橡胶", "橡胶", "沪胶"),
    "SA": ("纯碱",),
    "SC": ("原油", "上海原油", "SC原油"),
    "SF": ("硅铁",),
    "SH": ("烧碱", "液碱"),
    "SI": ("工业硅",),
    "SM": ("锰硅", "硅锰"),
    "SN": ("沪锡", "锡"),
    "SP": ("纸浆", "漂白浆"),
    "SR": ("白糖", "郑糖"),
    "SS": ("不锈钢",),
    "T": ("十年国债", "十债", "10年期国债"),
    "TA": ("PTA", "精对苯二甲酸"),
    "TF": ("五年国债", "五债", "5年期国债"),
    "TL": ("三十年国债", "三十债", "30年期国债"),
    "TS": ("二年国债", "两债", "二年期国债", "2年期国债"),
    "UR": ("尿素",),
    "V": ("PVC", "聚氯乙烯"),
    "WR": ("线材",),
    "Y": ("豆油",),
    "ZN": ("沪锌", "锌"),
}

# Explicitly grouped aliases that need the user to pick a concrete contract.
AMBIGUOUS_GROUPS: dict[str, tuple[str, ...]] = {
    "股指": ("IF", "IH", "IC", "IM"),
    "股指期货": ("IF", "IH", "IC", "IM"),
    "国债": ("T", "TF", "TS", "TL"),
    "国债期货": ("T", "TF", "TS", "TL"),
}

DEFAULT_SUGGESTIONS = ("螺纹钢", "沪铜", "沪深300")


@dataclass(frozen=True, slots=True)
class ResolvedInstrument:
    market: str
    input_text: str
    code: str
    contract: str
    display_name: str
    source_name: str


@dataclass(frozen=True, slots=True)
class InstrumentResolution:
    resolved: ResolvedInstrument | None = None
    issue: str | None = None
    candidates: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.resolved is not None


@dataclass(frozen=True, slots=True)
class _FuturesEntry:
    market_code: str
    symbol: str
    base: str
    file_name: str
    label: str

    @property
    def contract(self) -> str:
        return f"{self.market_code}#{self.symbol}"


def _strip_suffix(raw: str) -> str:
    value = raw
    changed = True
    while changed and value:
        changed = False
        for suffix in _SUFFIXES:
            if len(value) > len(suffix) and value.endswith(suffix):
                value = value[: -len(suffix)]
                changed = True
                break
    return value


class InstrumentResolver:
    """Resolve a typed market/instrument pair against local read-only data."""

    def __init__(
        self,
        *,
        tdx_futures_dir: Path | str,
        stock_csv_dir: Path | str,
    ) -> None:
        self._tdx_futures_dir = Path(tdx_futures_dir)
        self._stock_csv_dir = Path(stock_csv_dir)

    @property
    def tdx_futures_dir(self) -> Path:
        return self._tdx_futures_dir

    @property
    def stock_csv_dir(self) -> Path:
        return self._stock_csv_dir

    def _futures_inventory(self) -> tuple[_FuturesEntry, ...]:
        entries: list[_FuturesEntry] = []
        try:
            names = sorted(path.name for path in self._tdx_futures_dir.iterdir())
        except OSError:
            return ()
        for file_name in names:
            match = _MAIN_FILE.fullmatch(file_name)
            if match is None:
                continue
            market_code, symbol = match[1], match[2]
            base = symbol[:-2]
            label = FUTURES_NAMES.get(base, (base,))[0]
            entries.append(_FuturesEntry(market_code, symbol, base, file_name, label))
        return tuple(entries)

    @staticmethod
    def _resolve_futures_entry(entry: _FuturesEntry, raw: str) -> ResolvedInstrument:
        return ResolvedInstrument(
            market="futures",
            input_text=raw,
            code=entry.base,
            contract=entry.contract,
            display_name=f"{entry.label}主力连续（{entry.contract}）",
            source_name=entry.file_name,
        )

    def _identify_futures_bases(
        self, raw: str, entries: tuple[_FuturesEntry, ...]
    ) -> tuple[list[str], str | None]:
        """Return matched base codes, or an ambiguity group key when grouped."""
        compact = "".join(raw.split())
        stripped = _strip_suffix(compact)
        upper_compact = compact.upper()
        upper_stripped = stripped.upper()
        upper_compact = upper_compact.removesuffix(".DAY")
        upper_stripped = upper_stripped.removesuffix(".DAY")
        by_contract = {entry.contract: entry for entry in entries}
        by_base: dict[str, list[_FuturesEntry]] = {}
        for entry in entries:
            by_base.setdefault(entry.base, []).append(entry)

        explicit = _CONTRACT.fullmatch(upper_compact)
        if explicit is not None:
            market_code, symbol = explicit[1], explicit[2]
            for candidate in (f"{market_code}#{symbol}", f"{market_code}#{symbol}L9"):
                entry = by_contract.get(candidate)
                if entry is not None:
                    return [entry.base], None
        for entry in entries:
            if entry.symbol == upper_compact or entry.symbol == upper_stripped:
                return [entry.base], None
        if upper_compact in by_base:
            return [upper_compact], None
        if upper_stripped in by_base:
            return [upper_stripped], None

        folded = compact.casefold()
        stripped_folded = stripped.casefold()
        for group, bases in AMBIGUOUS_GROUPS.items():
            if folded == group.casefold() or stripped_folded == group.casefold():
                return [base for base in bases if base in by_base], None

        exact: set[str] = set()
        contained: set[str] = set()
        for base, aliases in FUTURES_NAMES.items():
            if base not in by_base:
                continue
            for alias in aliases:
                alias_folded = alias.casefold()
                if folded == alias_folded or stripped_folded == alias_folded:
                    exact.add(base)
                if len(alias) >= 2 and alias_folded in folded:
                    contained.add(base)
        if exact:
            return sorted(exact), None
        if contained:
            return sorted(contained), None
        return [], None

    def _resolve_futures(self, instrument: str) -> InstrumentResolution:
        if not self._tdx_futures_dir.is_dir():
            return InstrumentResolution(
                issue=(
                    f"本地通达信期货日线目录不存在或未挂载：{self._tdx_futures_dir}。"
                    "请确认 vipdoc/ds/lday 已下载并只读挂载到该目录。"
                )
            )
        entries = self._futures_inventory()
        if not entries:
            return InstrumentResolution(
                issue=f"目录 {self._tdx_futures_dir} 中没有可用的期货主力连续日线（*L9.day）。"
            )
        bases, _group = self._identify_futures_bases(instrument, entries)
        if not bases:
            suggestions = "、".join(DEFAULT_SUGGESTIONS)
            return InstrumentResolution(
                issue=(
                    f"未在本地期货主力连续数据中找到品种：{instrument}。"
                    f"可尝试常见品种（{suggestions}）或直接使用合约代码（如 RB、IF）。"
                )
            )
        if len(bases) > 1:
            labels = []
            for base in bases:
                for entry in entries:
                    if entry.base == base:
                        labels.append(f"{base}（{entry.label}）")
                        break
            return InstrumentResolution(
                issue=f"“{instrument}”对应多个期货品种，请指定具体品种或代码。",
                candidates=tuple(labels),
            )
        base = bases[0]
        matched = sorted(
            (entry for entry in entries if entry.base == base),
            key=lambda entry: (entry.market_code, entry.symbol),
        )
        if len(matched) > 1:
            return InstrumentResolution(
                issue=f"“{instrument}”在本地数据中匹配到多个主力连续文件，请指定合约。",
                candidates=tuple(f"{entry.contract}（{entry.label}）" for entry in matched),
            )
        return InstrumentResolution(resolved=self._resolve_futures_entry(matched[0], instrument))

    def _resolve_stock(self, instrument: str) -> InstrumentResolution:
        if not self._stock_csv_dir.is_dir():
            return InstrumentResolution(
                issue=(
                    f"本地 A 股日线目录不存在或未挂载：{self._stock_csv_dir}。"
                    "请确认日线 CSV 目录已只读挂载到该目录。"
                )
            )
        compact = "".join(instrument.split())
        match = _STOCK_CODE.fullmatch(compact)
        if match is None:
            return InstrumentResolution(
                issue=f"股票研究需要 6 位股票代码（例如 600000），收到：{instrument}。"
            )
        code = match[1]
        path = self._stock_csv_dir / f"{code}.csv"
        if not path.is_file():
            return InstrumentResolution(
                issue=f"未找到本地股票日线文件：{code}.csv（目录：{self._stock_csv_dir}）。"
            )
        return InstrumentResolution(
            resolved=ResolvedInstrument(
                market="stock",
                input_text=instrument,
                code=code,
                contract=code,
                display_name=f"股票 {code}",
                source_name=f"{code}.csv",
            )
        )

    def resolve(self, market: str, instrument: str) -> InstrumentResolution:
        """Resolve one typed plan without raising on missing or unknown data."""
        if market not in _MARKETS:
            return InstrumentResolution(issue=f"不支持的本地研究市场：{market}")
        if not isinstance(instrument, str) or not instrument.strip():
            return InstrumentResolution(issue="缺少待研究的品种名称或代码")
        raw = instrument.strip()
        if market == "futures":
            return self._resolve_futures(raw)
        return self._resolve_stock(raw)
