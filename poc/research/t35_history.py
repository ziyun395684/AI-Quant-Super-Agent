"""Pre-T18 non-blind short windows. Universe eligibility determined at the first close."""

from poc.research import t18_history as h
from poc.research.t18_protocol import require

FIRST = "2021-01-15"
BEFORE = "2022-03-02"
TRAIN = 60
LENGTH = TRAIN + h._TEST


def split(days):
    require(
        len(days) >= LENGTH * 2
        and days == sorted(set(days))
        and FIRST <= days[0] <= days[-1] < BEFORE,
        "dates",
    )
    return [
        {
            "train_start": days[i],
            "train_end": days[i + TRAIN - 1],
            "test_start": days[i + TRAIN],
            "test_end": days[i + LENGTH - 1],
        }
        for i in (0, LENGTH)
    ]


def freeze(root):
    from poc.research.t35_mission import mission

    original, all_members = h._freeze(root)
    require(original["windows"][0]["train_start"] == BEFORE, "T18")
    members = {}
    common = None
    for key, member in all_members.items():
        dates = h._calendar(member[1])
        if min(dates) > FIRST:
            continue
        members[key] = member
        accepted = {d for d in dates if FIRST <= d < BEFORE}
        common = accepted if common is None else common & accepted
    require(len(members) >= 2, "universe")
    windows = split(sorted(common))
    plan = {
        **original,
        "format": "T35.History.1",
        "pool_size": len(members),
        "members": list(members),
        "windows": windows,
        "split": "first two 60+60 common blocks after T28, ending before T18, eligible by first close",
        "mission": mission(len(members)).to_dict(),
        "previous": h._digest(original),
    }
    return plan, members


def window(root, plan, n):
    data, members = freeze(root)
    require(data == plan and type(n) is int and n in (1, 2), "unregistered")
    return data["windows"][n - 1], members


def training(member, w):
    return h._bars(member, w["train_start"], w["train_end"], TRAIN)


def candidates(root, plan, n):
    w, members = window(root, plan, n)
    return [h._summary(k, training(v, w)) for k, v in members.items()]


def evaluate(root, plan, n, sid, spec):
    w, members = window(root, plan, n)
    return h._evaluate(plan, n, sid, spec, w, members, TRAIN)
