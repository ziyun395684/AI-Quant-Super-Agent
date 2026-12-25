"""T18 v2. Selected candidate first for A02, the remaining anonymous rows in inventory order."""

import json
import re

from poc.research import t18_protocol as p

COMMON = (
    "日线股票研究，使用匿名训练分档。trend为近期趋势，volume为成交量变化，volatility为波动水平。"
    "feedback是上轮扣费表现类别，FIRST无历史，LOSS亏损，LAG落后持有，LEAD领先持有，"
    "FLAT持平，NO_FILL无成交。有反馈时据此独立修订，并在文字字段中解释调整。"
    "仅做多或空仓，收盘计算信号，下个收盘整手成交，有成本。目标是提出可以被证伪的探索，"
    "假设可以失败，不要求预先证明盈利。分档仅用于比较。后续由本地引擎在独立的短期窗口"
    "逐日计算你定义的条件，无需你知道具体价格、未来行情或身份。不要虚构观测。"
    "仅输出一个严格JSON对象。只填所列字段，文字用简短中文，不允许代码或工具调用。"
)
STOP = '决定放弃时只返回两个字段，stop为字符串"NO_OP"，reason具体说明放弃研究的原因。'
COMPARE = (
    "你负责提出假设。候选列表第一项是已入选的唯一研究对象，余下是全部其他候选。"
    "先对照全池的分档分布，独立选一个有信息量的其他候选作比较，不能更换研究对象。"
    "无论继续或放弃均需三个字段，selected填第一项id，comparator填另一项id，comparison写全池对照及二者的差异。"
    '若决定放弃，只在这三个字段外加stop和reason两个字段，stop为字符串"NO_OP"，reason解释为何不值得检验。'
    "若继续研究，不要输出stop和reason，在前述三个字段外补齐以下七个字段。"
)
PROMPTS = {
    "A00": p.PROMPTS["A00"] + STOP,
    "A02": COMPARE + p.PROMPTS["A02"],
    "A04": p.PROMPTS["A04"] + STOP,
}
PAIR = {"selected", "comparator", "comparison"}


def inputs(role, pool, pick):
    if role == "A00":
        return pool
    p.require(role in ("A02", "A04"), "role")
    p.validate("A00", pick, pool)
    selected = pick["selected"]
    one = [r for r in pool if r["id"] == selected]
    p.require(len(one) == 1, "selected")
    return one + [r for r in pool if r["id"] != selected] if role == "A02" else one


def profile(rows, decision):
    """Count exact training peers locally, including each member itself. Not a prompt."""
    p.envelope("A00", rows, "FIRST")
    p.require(
        decision["selected"] == rows[0]["id"]
        and decision["comparator"] in [x["id"] for x in rows[1:]],
        "pair",
    )
    classes = {x["id"]: (x["trend"], x["volatility"], x["volume"]) for x in rows}
    return {
        **{
            key + "_group": sum(c == classes[decision[key]] for c in classes.values())
            for key in ("selected", "comparator")
        },
        "pool_size": len(rows),
    }


def issued_envelope(role, rows, feedback, repair=False):
    """Exact v2 wire for read-only replay of the already closed experiment."""
    p.require(role in p.ROLES, "role")
    # Reuse the v1 categorical allowlist. No caller-supplied text is added.
    body = json.loads(p.envelope("A00" if role == "A02" else role, rows, feedback, repair))
    body["messages"][0]["content"] = COMMON + PROMPTS[role]
    if repair:
        body["messages"][0]["content"] += (
            "上次结构不符合要求，请再次检查必填字段、数组层级、类型和语法。"
        )
    raw = p.canon(body)
    p.require(len(raw) <= p.INPUT - 1024, "input")
    return raw


# Compact expressions describe the same v2 AST. No source evaluation, literal
# inference, bracket completion or insertion of default strategy parameters.
EXPRESSION = (
    "布尔条件写成一个JSON字符串，不用数组。使用半角符号。数值N为字段名open、high、low、close、"
    "volume_lots之一，或lag(N,k)、mean(N,k)、min(N,k)、max(N,k)，k是1至15的整数。"
    "布尔B为gt(N,N)、lt(N,N)、ge(N,N)、le(N,N)，两边同单位，或and(B,B)、or(B,B)。"
    "每个B深度至多5，共至多18个节点。禁止其他运算，字段名直接写，不加引号。"
)
SCHEMAS = {
    "A00": PROMPTS["A00"],
    "A02": (
        "首项为已入选的唯一研究对象，余下是全池其他候选。自主构思可检验假设或明确放弃。"
        "不估计频数、不宣称唯一，分档数量由本机统计。只能二选一，不能只返回对照。"
        "继续时严格输出十个字段，selected填第一项id，"
        "comparator填另一项id，comparison说明全池比较和二者差异，mechanism写机制，"
        "alternative写替代解释，prediction和falsifier分别写预测及证伪条件，"
        "唯一检验基准是同期持有该入选对象，其他候选仅供训练对照。"
        "negative_control写负对照，holding填最大持有日整数1至10，signal写入场条件B。"
        "若放弃则只输出五个字段，selected、comparator、comparison与上面相同，stop固定为NO_OP，reason写原因。"
    )
    + EXPRESSION,
    "A04": p.PROMPTS["A04"].removesuffix(p.DSL) + EXPRESSION + STOP,
}


def envelope(role, rows, feedback, repair=False):
    p.require(role in p.ROLES, "role")
    body = json.loads(p.envelope("A00" if role == "A02" else role, rows, feedback, repair))
    body["messages"][0]["content"] = COMMON + SCHEMAS[role]
    if repair:
        body["messages"][0]["content"] += "上次结构错误，请一次性填写所选分支的全部字段。"
    raw = p.canon(body)
    p.require(len(raw) <= p.INPUT - 1024, "input")
    return raw


def expression(text):
    p.require(len(text) <= 512 and text.isascii() and text.isprintable(), "expression")
    pos = 0
    count = 0

    def token():
        nonlocal pos
        match = re.compile(r" *([a-z_]+|[1-9][0-9]?|[(),])").match(text, pos)
        p.require(match, "token")
        pos = match.end()
        return match[1]

    def parse(depth):
        nonlocal count
        count += 1
        p.require(depth <= 5 and count <= 18, "complexity")
        op = token()
        if op in ("open", "high", "low", "close", "volume_lots"):
            return ["field", op]
        windows = ("lag", "mean", "min", "max")
        p.require(
            op in (*windows, "gt", "ge", "lt", "le", "and", "or") and token() == "(", "operator"
        )
        left = parse(depth + 1)
        p.require(token() == ",", "arity")
        if op in windows:
            raw = token()
            p.require(raw.isdigit() and 1 <= int(raw) <= 15, "window")
            right = int(raw)
        else:
            right = parse(depth + 1)
        p.require(token() == ")", "arity")
        return [op, left, right]

    ast = parse(1)
    p.require(not text[pos:].strip(), "trailing")
    p._boolean(ast)
    return ast


def _explanation(text):
    p.require(
        type(text) is str
        and text.isprintable()
        and 4 <= len(text.strip()) <= 600
        and text.strip().upper() not in ("NO_OP", "NONE", "NULL", "STOP"),
        "explanation",
    )


def validate(role, decision, rows, *, idea=None):
    envelope(role, rows, "FIRST")
    p.require(type(decision) is dict, "role")
    if "stop" not in decision:
        keys = {"A00": (), "A02": ("signal",), "A04": ("confirmation", "exit")}[role]
        decision = {
            **decision,
            **{k: expression(decision[k]) for k in keys if type(decision.get(k)) is str},
        }
    rest = decision
    if role == "A04" and "id" in decision:
        p.require(decision["id"] == rows[0]["id"], "binding")
        rest = {k: v for k, v in decision.items() if k != "id"}
    if role == "A02":
        p.require(
            PAIR <= decision.keys()
            and decision["selected"] == rows[0]["id"]
            and decision["comparator"] in [r["id"] for r in rows[1:]],
            "comparison",
        )
        _explanation(decision["comparison"])
        rest = {k: v for k, v in decision.items() if k not in PAIR}
    if "stop" in rest:
        p.require(set(rest) == {"stop", "reason"} and rest["stop"] == "NO_OP", "stop")
        _explanation(rest["reason"])
    else:
        p.validate(role, rest, rows[:1] if role == "A02" else rows, idea=idea)
    return decision
