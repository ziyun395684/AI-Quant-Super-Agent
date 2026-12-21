"""LAB-only role calls: a trusted fixture callback, never a provider transport."""

import json
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from time import monotonic
from typing import Literal

from sqlalchemy import text
from sqlalchemy.engine import Connection

from poc.model_gateway.offline import Denied, Fixture, InvalidOutput, Outcome, Unavailable, Usage
from poc.model_gateway.role_router import RoleMessage, messages_digest
from poc.research.lab_spec import LAB_SPEC, validation_bounds
from poc.scheduler.agent_roster import AgentId
from poc.security.control import SafetyControl

_ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}")

_PROMPTS = {
    AgentId.A00: "选择候选或停止。仅 JSON：{decision: SELECT|NO_OP, ref: 候选引用|null}。",
    AgentId.A01: "从已提供的行情证据提名机会。仅 JSON：{ref: 证据引用}。不得生成行情。",
    AgentId.A02: (
        "提出可验证的研究假设。仅 JSON：{ref: 机会引用, method: "
        + "|".join(LAB_SPEC["methods"])
        + "}。method 由你决定，不随涨跌自动填写。"
    ),
    AgentId.A04: (
        "提出受限策略规格。仅 JSON：{operator: "
        + "|".join(LAB_SPEC["methods"])
        + ", window: "
        + f"{LAB_SPEC['windows'][0]}..{LAB_SPEC['windows'][1]} 的整数（旧 V1 明示仅此范围）"
        + ", feature: "
        + "|".join(LAB_SPEC["features"])
        + f"（可省略，默认 {LAB_SPEC['default_feature']}；须符合冻结范围）"
        + "}。"
    ),
    AgentId.A09: "归档实际结果。仅 JSON：{ref: 结果引用, disposition: KEEP|REJECT}。不得授予资格。",
}


def _identifier(value: object) -> bool:
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def _object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise InvalidOutput("duplicate LAB response field")
        result[key] = value
    return result


def _validate(
    role: AgentId,
    body: object,
    refs: tuple[str, ...],
    spec: dict[str, object] | None = None,
    *,
    reject: type[Exception] = InvalidOutput,
) -> dict[str, object]:
    bounds = validation_bounds(spec)
    methods = bounds["methods"]
    features = bounds["features"]
    if not isinstance(body, dict):
        raise reject("LAB response is not an object")
    ref = body.get("ref")
    known_ref = isinstance(ref, str) and ref in refs
    if role is AgentId.A00:
        valid = body.keys() == {"decision", "ref"} and (
            (body["decision"] == "SELECT" and known_ref)
            or (body["decision"] == "NO_OP" and ref is None)
        )
    elif role is AgentId.A01:
        valid = body.keys() == {"ref"} and known_ref
    elif role is AgentId.A02:
        valid = body.keys() == {"ref", "method"} and known_ref and body["method"] in methods
    elif role is AgentId.A04:
        window = body.get("window")
        valid = (
            {"operator", "window"} <= body.keys() <= {"operator", "window", "feature"}
            and body.get("feature", bounds["default_feature"]) in features
            and body["operator"] in methods
            and type(window) is int
            and bounds["window_min"] <= window <= bounds["window_max"]
        )
    else:
        valid = (
            body.keys() == {"ref", "disposition"}
            and known_ref
            and body["disposition"] in ("KEEP", "REJECT")
        )
    if not valid:
        raise reject("LAB response violates role schema, spec bounds or reference scope")
    return dict(body)


def validate_role_decision(
    role: AgentId,
    body: object,
    refs: tuple[str, ...] = (),
    *,
    spec: dict[str, object] | None = None,
) -> dict[str, object]:
    """Validate one role decision against the single LAB spec; raise ValueError when invalid."""
    if type(role) is not AgentId or role not in _PROMPTS:
        raise ValueError("unknown LAB role")
    return _validate(role, body, tuple(refs), spec, reject=ValueError)


class LookbackMismatch(InvalidOutput):
    """A rejected A04 response with only a repairable window mismatch."""

    def __init__(self, operator: str, feature: str, response_digest: str):
        super().__init__("LAB lookback outside frozen bounds")
        self.operator = operator
        self.feature = feature
        self.response_digest = response_digest


def _parse(role: AgentId, raw: str, refs: tuple[str, ...]) -> dict[str, object]:
    try:
        body = json.loads(raw, object_pairs_hook=_object)
    except (ValueError, RecursionError):
        raise InvalidOutput("LAB response is not a JSON object") from None
    if role is AgentId.A04 and isinstance(body, dict):
        bounds = validation_bounds()
        window = body.get("window")
        if type(window) is int and not bounds["window_min"] <= window <= bounds["window_max"]:
            # Validate every other field through the same contract; never accept this response.
            _validate(role, {**body, "window": bounds["window_min"]}, refs)
            raise LookbackMismatch(
                body["operator"],
                body.get("feature", bounds["default_feature"]),
                sha256(raw.encode("utf-8", errors="surrogatepass")).hexdigest(),
            )
    return _validate(role, body, refs)


@dataclass(frozen=True, slots=True)
class LabModelRequest:
    call_id: str
    mission_id: str
    round_no: int
    task_id: str
    role: AgentId
    refs: tuple[str, ...] = ()
    source: Literal["MOCK"] = "MOCK"


@dataclass(frozen=True, slots=True)
class LabModelReply:
    request: LabModelRequest
    decision: dict[str, object]
    prompt_digest: str
    response_digest: str
    usage: Usage
    model_id: str = "lab-mock-v1"


MockFixture = Callable[[LabModelRequest, tuple[RoleMessage, ...]], Fixture]


class LabRoleGateway:
    """Fixed LAB ceilings; reserve each call before running any mock fixture."""

    def __init__(
        self,
        control: SafetyControl,
        *,
        fence: int,
        mission_id: str,
        mock: MockFixture | None = None,
    ) -> None:
        if control.engine.dialect.name != "sqlite" or not _identifier(mission_id):
            raise ValueError("LAB requires SQLite and a host-issued mission id")
        self._control, self._fence, self._mission = control, fence, mission_id
        self._mock = mock

    @contextmanager
    def _authority(self) -> Iterator[Connection]:
        with self._control.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            self._control.assert_allowed(conn, self._fence)
            yield conn

    def invoke(self, request: LabModelRequest, *, features: str = "") -> LabModelReply:
        mock = self._mock
        if type(request) is not LabModelRequest or request.source != "MOCK" or mock is None:
            raise Denied("LAB permits only an explicitly configured mock")
        if (
            not _identifier(request.call_id)
            or not _identifier(request.task_id)
            or request.mission_id != self._mission
            or type(request.round_no) is not int
            or not 1 <= request.round_no <= 3
            or type(request.role) is not AgentId
            or request.role not in _PROMPTS
            or type(request.refs) is not tuple
            or len(request.refs) > 3
            or not all(_identifier(ref) for ref in request.refs)
            or len(set(request.refs)) != len(request.refs)
        ):
            raise Denied("LAB role or request scope is invalid")
        prompt_version = 2 if request.role is AgentId.A04 else 1
        messages = (
            RoleMessage(
                "system",
                f"aqs-lab-{request.role.value}-v{prompt_version}\n{_PROMPTS[request.role]}",
            ),
            RoleMessage("user", json.dumps({"refs": request.refs}, separators=(",", ":"))),
        )
        if type(features) is not str or len(features) > 1600 or not features.isascii():
            raise Denied("LAB features must be a bounded ASCII summary")
        if features:
            messages += (RoleMessage("user", features),)
        prompt_digest = messages_digest(messages)
        input_cap = sum(len(message.content.encode()) for message in messages)
        key = {"mission": self._mission, "round": request.round_no, "id": request.call_id}
        with self._authority() as conn:
            conn.execute(
                text("""
                CREATE TABLE IF NOT EXISTS aqs_lab_model_calls (
                    mission TEXT NOT NULL, round_no INTEGER NOT NULL, call_id TEXT NOT NULL,
                    task TEXT NOT NULL, role TEXT NOT NULL, model TEXT NOT NULL,
                    prompt_digest TEXT NOT NULL, reserved_units INTEGER NOT NULL,
                    status TEXT NOT NULL, response_digest TEXT, input_tokens INTEGER,
                    output_tokens INTEGER, PRIMARY KEY(mission, call_id))
            """)
            )
            count, units = conn.execute(
                text("""
                SELECT COUNT(*), COALESCE(SUM(reserved_units), 0) FROM aqs_lab_model_calls
                WHERE mission = :mission AND round_no = :round
            """),
                key,
            ).one()
            reserved = input_cap + 512
            if count >= 12 or units + reserved > 9_000:
                raise Denied("LAB round quota exhausted")
            written = conn.execute(
                text("""
                INSERT INTO aqs_lab_model_calls VALUES
                    (:mission, :round, :id, :task, :role, 'lab-mock-v1', :prompt, :units,
                     'RESERVED', NULL, NULL, NULL)
                ON CONFLICT(mission, call_id) DO NOTHING
            """),
                dict(
                    key,
                    task=request.task_id,
                    role=request.role.value,
                    prompt=prompt_digest,
                    units=reserved,
                ),
            )
            if written.rowcount != 1:
                raise Denied("LAB call id already reserved")
        # ponytail: trusted in-process fixtures only; R3 process isolation owns hard deadlines.
        started = monotonic()
        try:
            fixture = mock(request, messages)
            if type(fixture) is not Fixture or fixture.outcome is not Outcome.RESPONSE:
                raise Unavailable("LAB mock did not return a response")
            if monotonic() - started >= 2:
                raise Unavailable("LAB mock response exceeded its deadline")
            raw, usage = fixture.summary, fixture.usage
            if (
                not isinstance(raw, str)
                or not 0 < len(raw) <= 512
                or len(raw.encode("utf-8", errors="surrogatepass")) > 512
                or not isinstance(usage, Usage)
                or usage.input_tokens > input_cap
                or usage.output_tokens > 512
                or usage.cached_input_tokens != 0
                or usage.other_units != 0
            ):
                raise InvalidOutput("LAB mock response or usage exceeds its bounds")
            decision = _parse(request.role, raw, request.refs)
            digest = sha256(raw.encode("utf-8", errors="surrogatepass")).hexdigest()
        except Exception as exc:
            with self._authority() as conn:
                conn.execute(
                    text("""
                    UPDATE aqs_lab_model_calls SET status = 'REJECTED'
                    WHERE mission = :mission AND call_id = :id
                """),
                    key,
                )
            if isinstance(exc, LookbackMismatch):
                raise
            raise InvalidOutput("LAB mock response rejected") from None
        with self._authority() as conn:
            conn.execute(
                text("""
                UPDATE aqs_lab_model_calls SET status = 'ACCEPTED', response_digest = :digest,
                    input_tokens = :input, output_tokens = :output
                WHERE mission = :mission AND call_id = :id
            """),
                dict(key, digest=digest, input=usage.input_tokens, output=usage.output_tokens),
            )
        return LabModelReply(request, decision, prompt_digest, digest, usage)
