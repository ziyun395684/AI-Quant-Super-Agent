"""Consistency checks for the PRD requirement evidence audit document."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PRD = ROOT / "docs" / "PRD.md"
AUDIT = ROOT / "docs" / "PRD-REQUIREMENT-EVIDENCE-AUDIT.md"
INDEX = ROOT / "docs" / "PRD-REQUIREMENT-TRACE-INDEX.md"
STATUSES = {
    "已验证（本地合成）",
    "部分（本地合成）",
    "未实现",
    "阻塞（外部依赖）",
    "待决策",
}
ROW = re.compile(
    r"^\|\s*([A-Z]{2,4}-\d{3})\s*\|([^|]*)\|([^|]*)\|([^|]*)\|([^|]*)\|([^|]*)\|\s*$", re.MULTILINE
)


def _prd_ids():
    return set(
        re.findall(r"^\|\s*([A-Z]{2,4}-\d{3})\s*\|", PRD.read_text(encoding="utf-8"), re.MULTILINE)
    )


def _audit_rows():
    rows = {}
    for match in ROW.finditer(AUDIT.read_text(encoding="utf-8")):
        rid = match.group(1)
        assert rid not in rows, f"duplicate audit row {rid}"
        rows[rid] = {
            "status": match.group(3).strip(),
            "evidence": match.group(5),
            "gap": match.group(6),
        }
    return rows


def test_audit_covers_every_prd_id_once_with_known_status():
    rows = _audit_rows()
    assert set(rows) == _prd_ids()
    assert all(row["status"] in STATUSES for row in rows.values())
    assert len(rows) == 196


def test_implemented_claims_cite_existing_code_or_test_evidence():
    for rid, row in _audit_rows().items():
        if row["status"] == "未实现":
            continue
        paths = re.findall(r"`([A-Za-z0-9_./-]+)`", row["evidence"])
        cited = [p for p in paths if "/" in p and p not in {"docs/DATA-SOURCES.md"}]
        if row["status"] == "待决策":
            assert "待定" in row["evidence"], rid
            continue
        if row["status"] == "阻塞（外部依赖）":
            assert "B0" in row["gap"], rid
            continue
        assert cited, f"{rid} claims {row['status']} without code/test evidence"
        missing = [p for p in cited if not (ROOT / p).exists()]
        assert not missing, f"{rid} cites missing paths {missing}"


def test_tbd_rows_are_pending_decisions():
    for rid, row in _audit_rows().items():
        if rid.startswith("TBD-"):
            assert row["status"] == "待决策"


def test_audit_summary_counts_match_rows():
    text = AUDIT.read_text(encoding="utf-8")
    match = re.search(
        r"\*\*统计\*\*：已验证（本地合成） (\d+) 项；部分（本地合成） (\d+) 项；"
        r"未实现 (\d+) 项；阻塞（外部依赖） (\d+) 项；待决策 (\d+) 项；合计 (\d+) 项。",
        text,
    )
    assert match, "audit summary line is missing or malformed"
    counts = {}
    for row in _audit_rows().values():
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    expected = (
        counts.get("已验证（本地合成）", 0),
        counts.get("部分（本地合成）", 0),
        counts.get("未实现", 0),
        counts.get("阻塞（外部依赖）", 0),
        counts.get("待决策", 0),
        len(_audit_rows()),
    )
    assert tuple(int(n) for n in match.groups()) == expected


def test_trace_index_statuses_match_audit():
    rows = _audit_rows()
    index = INDEX.read_text(encoding="utf-8")
    seen = {}
    for line in index.splitlines():
        if line.startswith("|"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            if cells and cells[0] in rows:
                assert len(cells) == 4, f"bad index row {cells[0]}"
                seen[cells[0]] = cells[3]
    assert set(seen) == set(rows)
    for rid, cell in seen.items():
        assert cell.startswith(
            ("已验证（本地合成）", "部分（本地合成）", "未实现", "阻塞（外部依赖）", "待决策")
        ), rid
        assert rows[rid]["status"] in cell, rid
