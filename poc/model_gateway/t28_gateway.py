"""Controlled C/D ranking. The benchmark callback cannot supply messages or call IDs."""

from poc.model_gateway.call_gate import CallRequest
from poc.model_gateway.t18_gateway import Gateway, content, parse_reply
from poc.research import t18_protocol as p
from poc.research import t28_protocol as b

CALLS = 25


def issued(trains, lane, block, arm, train, history):
    key = (lane, block, arm)
    p.require(
        type(lane) is str
        and type(block) is int
        and type(arm) is str
        and key in trains
        and type(history) is tuple
        and not history
        and type(train) is tuple
        and train == trains[key],
        "not the frozen training selection",
    )
    return list(trains).index(key) + 1, b.envelope(train)


def unpack(raw, event, reply, rates):
    p.require(
        event["sent_digest"] == p.digest(raw)
        and event["role"] == "A04"
        and event["state"] == "SETTLED"
        and event["diagnostic"] == "RECORDED"
        and event["provider_digest"] == p.digest(reply["id"])
        and all(event[k] == v for k, v in rates.estimate(reply["usage"]).items()),
        "receipt",
    )
    return {
        "ordered": b.ranking(content(reply)),
        "tokens": event["input_tokens"] + event["output_tokens"],
        "cost_minor": event["budget_minor"],
        "event": event["intent"],
    }


def replay(read, trains, events, rates, lane, block, arm, train, history):
    n, raw = issued(trains, lane, block, arm, train, history)
    event = events[n - 1]
    key = event["intent"]
    reply = bytes.fromhex(read(key + "-reply")["raw"])
    p.require(
        event == read(key + "-event")
        and read(key + "-request")["wire"] == raw.decode()
        and p.digest(reply) == event["reply_digest"]
        and event["round"] == n
        and event["attempt"] == 1,
        "replay",
    )
    decision = unpack(raw, event, parse_reply(reply), rates)
    p.require(read(f"rank-{n}") == decision, "decision")
    return decision


class PairedGateway(Gateway):
    task = "T28"
    input_limit = 2048
    output_limit = 256

    def call_limit(self):
        return CALLS

    def _expected(self):
        n, role, attempt, key, unused = self.slot
        s = self.station
        p.require(
            n == self.next + 1
            and 1 <= n <= CALLS
            and key == list(s.trains)[n - 1]
            and role == "A04"
            and attempt == 1
            and unused is None,
            "order",
        )
        raw = b.envelope(s.trains[key])
        p.require(p.digest(raw) == self.manifest["history"]["wire"][n - 1], "training")
        req = CallRequest(
            s.mission_id,
            f"slot-{n}",
            "stock",
            role,
            1,
            self.owner,
            self.target.endpoint,
            p.MODEL,
            "anonymous-stock-study",
            p.digest(raw),
            s.scopes,
            self.approval,
            self.rates.version,
            self.fence,
            self.approval[:32],
            s.window.deadline,
            None,
            self.input_limit,
            self.output_limit,
        )
        return req, raw

    def choose(self, lane, block, arm, train, history, *, replay):
        s = self.station
        return self._choose(lane, block, arm, train, history, replay, s)

    def _choose(self, lane, block, arm, train, history, reading, s):
        n, raw = issued(s.trains, lane, block, arm, train, history)
        p.require(type(reading) is bool, "mode")
        if reading:
            return replay(
                s.read, s.trains, self.events, self.rates, lane, block, arm, train, history
            )
        p.require(n == self.next + 1 and self.next == len(self.events), "dispatch")
        self.slot = n, "A04", 1, (lane, block, arm), None
        self.check()
        try:
            reply = self._one()
        finally:
            self.slot = None
        event = self.events[-1]
        try:
            value = unpack(raw, event, reply, self.rates)
        except ValueError:
            # Never issue a replacement for an ambiguous or declined ranking.
            self.save(f"rank-{n}-stop", {"intent": event["intent"], "action": "STOP"})
            raise
        self.save(f"rank-{n}", value)
        self.next += 1
        return value
