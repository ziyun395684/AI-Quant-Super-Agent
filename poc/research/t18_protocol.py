"""T18. No free-form data or model output in requests. Only categorical inputs."""

import hashlib
import json
import re

from poc.research import autonomous_mission as am
from poc.research import strategy_runtime
from poc.research import strategy_spec_v2 as ss
from poc.research.hypothesis_contract import hypothesis_from_raw

MODEL = "deepseek-flash"
INPUT, OUTPUT = 12288, 3072
ROLES = ("A00", "A02", "A04")
BINS = ("UP", "DOWN", "FLAT")
FEEDBACK = ("FIRST", "LOSS", "LAG", "LEAD", "FLAT", "NO_FILL")
TEXT = {
    "A00": "question reason reject_reason change",
    "A02": "mechanism alternative prediction falsifier negative_control",
    "A04": "rationale",
}
FIELDS = {
    "A00": "selected alternative",
    "A02": "holding signal",
    "A04": "confirmation exit weight_bps",
}
BASE = (
    "日线匿名股票探索。只允许多头或空仓，收盘产生信号，下次收盘成交，整手，有成本。"
    "仅使用提供的训练分档。trend为近期涨跌，volume为成交变化，volatility为波动水平。"
    "feedback为上轮扣费表现：FIRST无历史，LOSS亏损，LAG落后持有，LEAD领先持有，"
    "FLAT持平，NO_FILL无成交。有反馈时据此独立修订，明确解释调整，不推测未给出的历史或身份。"
    '要有可证伪、在较短观察期可检验的经济机制。无可研究机会只返回{"stop":"NO_OP"}。'
    "只输出一个严格JSON对象，禁止多余字段、代码、工具调用。文字字段各用简短中文。"
)
DSL = (
    '表达式必须是JSON嵌套数组。数值N为["field",F]，F只能是字符串open、high、low、close、'
    'volume_lots之一，或["lag",N,k]、["mean",N,k]、["min",N,k]、["max",N,k]，'
    'k为1至15整数。布尔B为["gt",N,N]、["lt",N,N]、["ge",N,N]、["le",N,N]，'
    '两侧单位相同，不能直接比较量和价。可以用["and",B,B]或["or",B,B]组合。'
    "每个B总深度至多5，至多18节点。不要使用任何其他符号、常量或字符串公式。"
)
PROMPTS = {
    "A00": "从全池自主提出一个研究问题。selected和alternative分别填首选及另一候选的不同id。"
    "question写问题，reason写选取理由，reject_reason写不选另一项的理由，change写反馈如何影响选择或初始依据。",
    "A02": "围绕唯一入选对象，自主提出可交易假设。mechanism写机制，alternative写替代解释，"
    "prediction写对比同期持有的预测，falsifier写证伪标准，negative_control写负对照。"
    "holding填最大持有交易日整数1至10。signal填入场主信号布尔B。" + DSL,
    "A04": "围绕唯一入选对象独立设计执行规则。confirmation填可与独立主信号取交集的宽覆盖入场确认条件B，"
    "exit填独立的离场条件B，weight_bps填目标仓位整数1000至5000，rationale写设计理由。" + DSL,
}


def canon(value):
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else canon(value)).hexdigest()


def require(condition, code):
    if not condition:
        raise ValueError(code)


def envelope(role, pool, feedback, repair=False):
    require(role in ROLES and feedback in FEEDBACK and type(repair) is bool, "scope")
    require(
        type(pool) is list and (2 <= len(pool) <= 50 if role == "A00" else len(pool) == 1), "pool"
    )
    ids = set()
    for row in pool:
        require(
            type(row) is dict
            and set(row) == {"id", "trend", "volume", "volatility"}
            and all(type(x) is str for x in row.values())
            and re.fullmatch(r"C[0-9]{2}", row["id"])
            and row["id"] not in ids
            and row["trend"] in BINS
            and row["volume"] in BINS
            and row["volatility"] in ("LOW", "MID", "HIGH"),
            "egress",
        )
        ids.add(row["id"])
    instructions = BASE + PROMPTS[role]
    if repair:
        instructions += "上次返回结构不符合约定。重新检查必填字段、类型与表达式语法。"
    body = canon(
        {
            "model": MODEL,
            "max_tokens": OUTPUT,
            "temperature": 0,
            "stream": False,
            "response_format": {"type": "json_object"},
            "thinking": {"type": "disabled"},
            "messages": [
                {"role": "system", "content": instructions},
                {
                    "role": "user",
                    "content": canon({"feedback": feedback, "candidates": pool}).decode(),
                },
            ],
        }
    )
    require(len(body) <= INPUT - 1024, "input")
    return body


def _grammar(node):
    op = node[0]
    if op == "field":
        return
    require(
        op in ("lag", "mean", "min", "max", "gt", "ge", "le", "lt", "and", "or") and len(node) == 3,
        "operator",
    )
    _grammar(node[1])
    if op in ("lag", "mean", "min", "max"):
        require(type(node[2]) is int and 1 <= node[2] <= 15, "window")
    else:
        _grammar(node[2])


def _boolean(node):
    try:
        stats = [0, 0]
        _, info = ss._validate_node(
            node, market="STOCK", registry=ss.DEFAULT_REGISTRY, depth=1, stats=stats
        )
        require(stats[0] <= 18 and stats[1] <= 5, "complexity")
        _grammar(node)
        require(info.result_type == "BOOL" and info.warmup <= ss.MAX_WARMUP, "signal")
    except ss.InvalidStrategySpec as exc:
        raise ValueError("expression") from exc


def validate(role, decision, rows, *, idea=None):
    envelope(role, rows, "FIRST")
    require(type(decision) is dict, "decision")
    if decision == {"stop": "NO_OP"}:
        return decision
    require(set(decision) == set((FIELDS[role] + " " + TEXT[role]).split()), "shape")
    for field in TEXT[role].split():
        value = decision[field]
        require(
            type(value) is str and value.strip() and len(value) <= 600 and value.isprintable(),
            "text",
        )
    if role == "A00":
        require(
            decision["selected"] != decision["alternative"]
            and all(decision[k] in [r["id"] for r in rows] for k in ("selected", "alternative")),
            "selection",
        )
    elif role == "A02":
        require(type(decision["holding"]) is int and 1 <= decision["holding"] <= 10, "holding")
        _boolean(decision["signal"])
        hypothesis_from_raw(_hypothesis(decision), allowed_refs=am.AUTHORIZED_FEATURES)
    else:
        require(
            type(decision["weight_bps"]) is int and 1000 <= decision["weight_bps"] <= 5000, "size"
        )
        _boolean(decision["confirmation"])
        _boolean(decision["exit"])
        compile_proposal(idea, decision)
    return decision


def _hypothesis(idea):
    return {
        **{k: idea[k] for k in TEXT["A02"].split()},
        "holding": idea["holding"],
        "domain": "STOCK",
        "signal_time": "daily-close",
        "direction": "LONG_OR_FLAT",
        "benchmark": "same-stock-hold",
        "permitted_features": list(am.AUTHORIZED_FEATURES),
        "parameter_space": {"signal": idea["signal"]},
    }


def compile_proposal(idea, rule):
    raw = _hypothesis(idea)
    proposal = hypothesis_from_raw(raw, allowed_refs=am.AUTHORIZED_FEATURES)
    spec = {
        "schema": ss.SCHEMA,
        "market": "STOCK",
        "period": "1d",
        "entry": ["and", idea["signal"], rule["confirmation"]],
        "exit": rule["exit"],
        "sizing": {"kind": "target_weight_bps", "value": rule["weight_bps"]},
        "max_holding_sessions": idea["holding"],
        "execution_ref": "next-close-v2",
        "risk_ref": "host-policy-fixture-v2",
    }
    return raw, strategy_runtime._compile_checked_spec(proposal, am.search_scope(), spec).spec
