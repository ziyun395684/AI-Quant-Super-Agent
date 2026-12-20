"""AQS V3.3 · 只读任务表检查。仅依赖 Python 3.11 标准库，绝不执行文档命令。"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from collections import Counter

ROOT = Path(__file__).resolve().parents[2]
TASKS = [f"T{i:02}" for i in range(1, 44)]
TRACKS = {"HOST": {16, 29, 32, 37}, "REAL": {12, 18, 28, 35, 40}, "QUAL": {42, 43}}
STATES = {"PENDING", "RECHECK", "ACTIVE", "PASS", "BLOCKED", "WAIT_EXT"}
LEGACY = set("R1-00 R1-01 R1-02 R1-03 R1-04 R1-05 R1-06 R1-07 R1-08 R1-09 X-01 X-02 X-03 R2-01 R2-02 R2-03 R2-04 R2-05S R2-05F R2-06 R2-07S R2-07F R2-08S R2-08F R2-09 R2-10S R2-10F R2-11S R2-11F R3-01 R3-02 R3-03S R3-03F X-04S X-04F R3-04 O-01 O-02 O-03 O-04 O-05 P2-00.1 P2-00.2 P2-01.1 P2-01.2 P2-01.3 P2-01.4 P2-01.5 P2-02.1 P2-02.2 P2-02.3 P2-02.4 P2-03.1 P2-03.2 P2-03.3 P2-04.1 P2-04.2 P2-04.3 P2-05.1 P2-05.2 P2-05.3 P2-05.4 P2-06.1 P2-06.2 P2-06.3 P2-06.4 P2-07.1 P2-07.2 P2-07.3 P2-08.1 P2-08.2 P2-08.3 P2-08.4 P2-AT01 P2-AT02 P2-AT03 P2-AT04 P2-AT05 P2-AT06 P2-AT07 P2-AT08 P2-AT09 P2-AT10 P2-AT11 P2-AT12 P2-AT13 P2-AT14 P2-AT15 P2-AT16 P2-AT17 P2-AT18 P2-AT19 P2-AT20 P2-AT21 P2-AT22".split())
# 冻结发版时的任务依赖。计划正式修订时同步审查，禁止为了跳过前置随意删边。
EDGES = {
    "T05": "T01 T03 T04",
    "T07": "T05",
    "T08": "T07",
    "T09": "T08",
    "T10": "T07",
    "T11": "T03 T10",
    "T12": "T06 T09",
    "T13": "T04 T07 T09 T10",
    "T14": "T13",
    "T15": "T11 T14",
    "T16": "T10 T11",
    "T17": "T05 T09 T13 T15",
    "T18": "T12 T16 T17",
    "T19": "T17",
    "T20": "T17",
    "T21": "T15 T17",
    "T22": "T21",
    "T23": "T19 T20 T22",
    "T24": "T22",
    "T25": "T15 T21",
    "T26": "T23 T24 T25",
    "T27": "T19 T20 T21 T22",
    "T28": "T18 T26 T27",
    "T29": "T24 T26",
    "T30": "T24 T25 T26",
    "T31": "T17 T20",
    "T32": "T08 T26 T31",
    "T33": "T20 T24 T27 T31",
    "T34": "T26 T31",
    "T35": "T18 T26 T29 T30 T32 T34",
    "T36": "T10 T14 T15 T21",
    "T37": "T36",
    "T38": "T24 T25 T30 T36",
    "T39": "T23 T36 T38",
    "T40": "T12 T29 T32 T37 T39",
    "T41": "T02 T26 T27 T30 T31 T33 T34",
    "T42": "T29 T30 T35",
    "T43": "T38 T40"
}
SEE = """5.1 8.1 5.2 6.1 5.1 8.1 5.3 5.4 5.4 5.5 5.5 5.4 6.1 6.2 6.2 5.5 5.3 5.4
6.1 6.4 6.5 6.5 6.3 7.3 5.5 6.3 7.1 7.2 7.3 7.3 6.3 6.3 6.4 6.3 7.3 5.5 5.5 7.3
6.3 7.3 8.3 7.3 7.3""".split()


def check(ok, why):
    if not ok:
        raise ValueError(why)


def nonempty(val):
    return isinstance(val, str) and val.strip() not in ("", "-", "null")


def parse(md):
    table, cards = {}, {}
    for line in md.splitlines():
        if not re.match(r"^\|\s*T\d+\s*\|", line):
            continue
        cols = [v.strip() for v in line.strip().strip("|").split("|")]
        check(len(cols) == 6, "任务行须为六列")
        tid, track, parents, status, run, label = cols
        check(tid in TASKS and tid not in table, f"重复或未知任务 {tid}")
        idx = int(tid[1:])
        expected = next((k for k, slots in TRACKS.items() if idx in slots), "DEV")
        check(track == expected and status in STATES, f"{tid} 轨道或状态无效")
        deps = [] if parents == "-" else parents.split()
        check(len(deps) == len(set(deps)) and set(deps) <= set(TASKS), f"{tid} 依赖异常")
        ref = f"v33-{tid.lower()}"
        anchor = f'<a id="{ref}"></a>'
        check(md.count(anchor) == 1, f"{tid} 锚点异常")
        card = re.split(r"(?m)^(?:<a id=|###? )", md.split(anchor)[1], 1)[0].strip()
        first = card.split("\n", 1)[0]
        prefix = f"#### {tid}　"
        check(first.startswith(prefix) and label == f"[{first[len(prefix):]}](#{ref})", f"{tid} 标题不匹配")
        markers = [f"**{track} ·", "1. **接入**", "2. **实现**", "3. **验收**", f"-k v33_{tid.lower()} "]
        check(all(s in card for s in markers), f"{tid} 卡片或测试定位不完整")
        if status == "PASS" or run != "-":
            check(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", run)
                  and not run.endswith(".") and run != "-", f"{tid} 缺少或错误的运行短名")
        table[tid] = (track, deps, status, run)
        cards[tid] = card
    check(list(table) == TASKS, "任务缺失或顺序异常 " + str(sorted(set(TASKS) - table.keys())))
    check(re.findall(r"^#### (T\d+)\s", md, re.M) == TASKS, "任务卡缺失或重复")
    active = [k for k, v in table.items() if v[2] == "ACTIVE"]
    check(len(active) <= 1, "只能有一项 ACTIVE")
    visited = set()

    def visit(t, path):
        check(t not in path, "依赖闭环 " + " → ".join(path + [t]))
        if t not in visited:
            for p in table[t][1]:
                visit(p, path + [t])
            visited.add(t)

    for t in TASKS:
        visit(t, [])
    for t in TASKS:
        track, deps, status, _ = table[t]
        check(set(deps) == set(EDGES.get(t, "").split()), f"{t} 前置与 V3.3 约定不符")
        if track == "DEV":
            check(all(table[p][0] == "DEV" for p in deps), f"{t} 离线依赖外部")
        if status in ("ACTIVE", "PASS"):
            check(all(table[p][2] == "PASS" for p in deps), f"{t} 前置未通过")
    seen = set()
    for key, tail in re.findall(r"^\| (R[123]-\d\d[SF]?|[XO]-\d\d[SF]?|P2-\d\d\.\d|P2-AT\d\d) \| (.*)\|$", md.split("### 9.2 ", 1)[-1], re.M):
        mapped = tail.split("|")[-1].split()
        check(key not in seen and mapped and set(mapped) <= table.keys(), f"{key} 追溯异常")
        if not key.startswith("P2-"):
            check(set(mapped) == {t for t, s in cards.items() if key in s.splitlines()[2].split("`")[1].split()},
                  f"{key} 与卡片的承接范围不一致")
        seen.add(key)
    check(seen == LEGACY, "迁移缺项或非预期编号 " + str(sorted(LEGACY ^ seen)))
    return table, cards, active


def within(base, relative):
    check(nonempty(relative) and not Path(relative).is_absolute(), "需相对路径")
    path = (base / relative).resolve()
    check(path.is_relative_to(base) and path.is_file(), "材料不存在或路径越界")
    return path


def verify(root, t, row):
    track, _, _, run = row
    path = within(root, f"artifacts/v33/{t}/{run}/result.json")
    record = json.loads(path.read_text(encoding="utf-8-sig"))
    check(isinstance(record, dict), f"{t} 记录格式错误")
    for k, expected in dict(schema="AQS.V33.Result.1", task_id=t, track=track, state="PASS", run_id=run).items():
        check(record.get(k) == expected, f"{t} 记录不符 {k}")
    for key in ("head", "worktree_digest", "market", "model_source", "data_kind", "scope", "business_result"):
        check(nonempty(record.get(key)), f"{t} 记录缺 {key}")
    for key, fields in (
        ("commands", "stage command exit_code passed failed skipped log_ref"),
        ("assertions", "id expected observed verdict evidence_ref"),
        ("artifact_refs", "kind relative_path digest"),
    ):
        arr = record.get(key)
        check(isinstance(arr, list) and arr and all(isinstance(x, dict) and set(fields.split()) <= x.keys()
              for x in arr), f"{t} 记录缺 {key} 或明细字段")
    check(any(c["exit_code"] == 0 and nonempty(c["command"]) for c in record["commands"]), f"{t} 无成功命令")
    check(all(a["verdict"] == "PASS" for a in record["assertions"]), f"{t} 有未过断言")
    for item in record["artifact_refs"]:
        file = within(path.parent, item["relative_path"])
        check(file != path and nonempty(item["digest"]), f"{t} 工件引用不合法")
        with file.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        check(item["digest"].removeprefix("sha256:").lower() == digest, f"{t} 工件摘要不一致")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, default=ROOT / "MASTER_TODO_V3_3.md")
    parser.add_argument("--task", choices=TASKS, help="只显示指定任务卡，不能越过调度表")
    parser.add_argument("--include", nargs="+", choices=tuple(TRACKS), default=[], help="附加预览轨道，不代表授权")
    parser.add_argument("--receipts", action="store_true", help="额外核对本地 PASS 记录及工件 SHA-256")
    args = parser.parse_args()
    plan = args.plan.resolve()
    table, cards, active = parse(plan.read_text(encoding="utf-8-sig"))
    if args.receipts:
        for t, row in table.items():
            if row[2] == "PASS":
                verify(plan.parent, t, row)
    states = Counter(v[2] for v in table.values())
    print("计划结构通过 · 43 项 · 41 个切片 / 32 个父项 / 22 个场景", dict(states))
    print("本地 PASS 记录及工件摘要已检查" if args.receipts else "未读取本地证据。仅检查计划结构。")
    scopes = {"DEV", *args.include}
    ready = [t for t, (track, deps, status, _) in table.items()
             if track in scopes and status in ("PENDING", "RECHECK") and all(table[p][2] == "PASS" for p in deps)]
    if active:
        label = "恢复" if table[active[0]][0] in scopes else "先处理未关闭的外部在研项"
        print(label, active[0])
    else:
        print("建议", ready[0] if ready else "无就绪任务，请看 §3 解锁条件")
    for track in ["DEV", *TRACKS]:
        ids = [t for t, v in table.items() if v[0] == track]
        print(track, f"{sum(table[t][2] == 'PASS' for t in ids)}/{len(ids)}")
    waiting = [t for t, v in table.items() if v[2] in ("BLOCKED", "WAIT_EXT")]
    if waiting:
        print("等待新证据", *waiting)
    if args.task:
        t = args.task
        print("\n仅预览，依赖与状态", table[t])
        print("配套阅读 §1–3、§" + SEE[int(t[1:]) - 1] + "、卡片内引用及 §8。")
        print(cards[t])
    print("\n只读建议，外部调用、盲测、付费与准入权限须独立核验。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, IndexError, TypeError) as exc:
        print("检查未通过", exc, file=sys.stderr)
        sys.exit(2)
