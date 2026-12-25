"""One bounded exchange on a trusted host's already connected, exclusive channel.

The host owns endpoint identity, credentials, one-shot dispatch and metering mode.
This module has no connection factory, proxy lookup or retry path.
"""

from __future__ import annotations

import re
import socket
import threading
import time
from contextlib import suppress
from http.client import HTTPConnection, HTTPException, HTTPResponse

from poc.model_gateway.call_gate import CallReference, CallRejected, CallRequest
from poc.model_gateway.flash_billing import FlashRates
from poc.model_gateway.flash_preflight import FLASH_BASIS, FLASH_ENDPOINT, FLASH_MODELS
from poc.model_gateway.research_roles import SCHEMA, ResearchRoleRejected, _decision, _load
from poc.model_gateway.x02_protocol import (
    CONTEXT,
    INPUT_BYTES,
    OUTPUT_BYTES,
    RESPONSE_BYTES,
    VERIFICATION_BYTES,
    VERIFICATION_TOKENS,
    build_request,
    digest,
)
from poc.security.model_secret_store import validate_api_key

_PATH = re.compile(r"(?:/[a-zA-Z0-9_-][a-zA-Z0-9._-]*)*/chat/completions")

# The sole diagnostic vocabulary shared with the operator. No provider strings,
# connection details, account identifiers or payload fragments cross this boundary.
DIAGNOSTICS = frozenset(
    {
        "AUTHORIZATION",
        "CHANNEL",
        "CREDENTIAL",
        "SEND",
        "RECEIVE",
        "HTTP_AUTH",
        "HTTP_BUDGET",
        "HTTP_LIMIT",
        "HTTP_REQUEST",
        "HTTP_REDIRECT",
        "HTTP_SERVICE",
        "HTTP_OTHER",
        "HTTP_BODY",
        "RESPONSE_JSON",
        "MODEL",
        "USAGE",
        "COMPLETION",
        "RECEIPT",
    }
)


class ExchangeRejected(CallRejected):
    def __init__(self, stage):
        super().__init__("controlled A02 exchange unavailable")
        self.stage = stage


def _status_stage(status):
    if status == 200:
        return "HTTP_BODY"
    if 300 <= status < 400:
        return "HTTP_REDIRECT"
    if 500 <= status < 600:
        return "HTTP_SERVICE"
    return {
        400: "HTTP_REQUEST",
        401: "HTTP_AUTH",
        402: "HTTP_BUDGET",
        403: "HTTP_AUTH",
        422: "HTTP_REQUEST",
        429: "HTTP_LIMIT",
    }.get(status, "HTTP_OTHER")


def _require(condition: object) -> None:
    if not condition:
        raise CallRejected("invalid controlled A02 exchange")


class _BoundedResponse(HTTPResponse):
    """Constrain chunk lengths before http.client turns them into read sizes."""

    def _read_next_chunk_size(self) -> int:
        size = super()._read_next_chunk_size()
        _require(0 <= size <= VERIFICATION_BYTES)
        return size


def _read_json(response: HTTPResponse, limit=RESPONSE_BYTES) -> bytes:
    _require(response.status == 200 and not response.headers.defects)
    headers = response.headers
    _require(len(headers.get_all("Content-Type", ())) == 1)
    _require(headers.get_content_type() == "application/json")
    _require("Content-Encoding" not in headers and "Location" not in headers)
    lengths = headers.get_all("Content-Length", [])
    transfers = headers.get_all("Transfer-Encoding", [])
    if transfers:
        _require(not lengths and len(transfers) == 1 and response.chunked)
    if lengths:
        _require(len(lengths) == 1 and re.fullmatch("[0-9]{1,6}", lengths[0]))
        _require(0 < int(lengths[0]) <= limit)
    raw = response.read(limit + 1)
    _require(0 < len(raw) <= limit and (not lengths or len(raw) == int(lengths[0])))
    return raw


def send_once(
    connection: HTTPConnection, path: str, raw: bytes, api_key: str | None, timeout_seconds: float
) -> bytes:
    """Consume the supplied connection, including on invalid input or timeout."""
    started = time.monotonic()
    timer = None
    stage = "SEND"
    try:
        sock = connection.sock
        _require(sock is not None and not connection._tunnel_host)
        _require(type(path) is str and len(path) <= 520 and _PATH.fullmatch(path))
        _require(type(timeout_seconds) in (int, float) and 0 < timeout_seconds <= 300)
        _require(type(raw) is bytes and 0 < len(raw) <= INPUT_BYTES)
        body = _load(raw)
        _require(raw == build_request(body["model"], body["max_tokens"]))
        headers = {"Content-Type": "application/json", "Connection": "close"}
        if api_key is not None:
            _require(validate_api_key(api_key) == api_key and re.fullmatch("[!-~]+", api_key))
            headers["Authorization"] = "Bearer " + api_key
        connection.auto_open = False
        connection.set_debuglevel(0)
        connection.response_class = _BoundedResponse

        def expire() -> None:
            # A per-read timeout alone does not stop a slow stream of header bytes.
            with suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)

        remaining = timeout_seconds - (time.monotonic() - started)
        _require(remaining > 0)
        sock.settimeout(remaining)
        timer = threading.Timer(remaining, expire)
        timer.start()
        connection.request("POST", path, raw, headers)
        stage = "RECEIVE"
        with connection.getresponse() as response:
            stage = _status_stage(response.status)
            expanded = (
                body["model"] in FLASH_MODELS and 256 < body["max_tokens"] <= VERIFICATION_TOKENS
            )
            reply = _read_json(response, VERIFICATION_BYTES if expanded else RESPONSE_BYTES)
        _require(time.monotonic() - started < timeout_seconds)
        return reply
    except (HTTPException, OSError, KeyError, TypeError, ValueError, RuntimeError, OverflowError):
        # Neither an HTTP status line nor an exception from the socket is safe to log.
        raise ExchangeRejected(stage) from None
    finally:
        if timer is not None:
            timer.cancel()
        with suppress(OSError):
            connection.close()


def _counter(value: object, limit: int) -> bool:
    return type(value) is int and 0 <= value <= limit


def _check_usage(usage: dict, request: CallRequest, meter: dict) -> None:
    incoming, outgoing = meter["input_tokens"], meter["output_tokens"]
    _require(_counter(incoming, request.max_input_tokens) and incoming > 0)
    _require(_counter(outgoing, request.max_output_tokens))
    for name, count in (
        ("prompt_tokens", incoming),
        ("completion_tokens", outgoing),
        ("total_tokens", incoming + outgoing),
    ):
        _require(type(usage[name]) is int and usage.pop(name) == count)
    for name, limit, allowed in (
        ("prompt_tokens_details", incoming, {"cached_tokens", "audio_tokens"}),
        (
            "completion_tokens_details",
            outgoing,
            {
                "reasoning_tokens",
                "audio_tokens",
                "accepted_prediction_tokens",
                "rejected_prediction_tokens",
            },
        ),
    ):
        details = usage.pop(name, None)
        if details is not None:
            _require(type(details) is dict and details.keys() <= allowed)
            _require(all(_counter(v, limit) for v in details.values()))
    _require(not usage)


def verify_reply(
    raw: bytes,
    request: CallRequest,
    meter: dict | None,
    *,
    flash_rates: FlashRates | None = None,
    estimate_only: bool = False,
) -> dict:
    """Bind the exact wire reply to the host's meter, keeping invalid decisions billable."""
    stage = "RESPONSE_JSON"
    try:
        expanded = estimate_only is True and 256 < request.max_output_tokens <= VERIFICATION_TOKENS
        _require(
            type(raw) is bytes
            and 0 < len(raw) <= (VERIFICATION_BYTES if expanded else RESPONSE_BYTES)
        )
        _require(
            (estimate_only is False and type(meter) is dict)
            or (estimate_only is True and meter is None and request.model in FLASH_MODELS)
        )
        sent = build_request(request.model, request.max_output_tokens)
        _require(request.role == "A02" and request.attempt == 1)
        _require(request.message_digest == digest(sent))
        obj = _load(raw)
        _require(type(obj) is dict and obj.pop("object") == "chat.completion")
        stage = "MODEL"
        _require(obj.pop("model") == request.model)
        stage = "RESPONSE_JSON"
        service_id = obj.pop("id")
        _require(re.fullmatch(r"[a-zA-Z0-9._:-]{1,96}", service_id))
        _require(_counter(obj.pop("created", 0), 2**63 - 1))
        for name in ("system_fingerprint", "service_tier"):
            value = obj.pop(name, None)
            _require(value is None or re.fullmatch(r"[a-zA-Z0-9._:-]{1,96}", value))
        stage = "USAGE"
        usage = obj.pop("usage")
        binding = {
            "intent": request.intent_key,
            "request_digest": request.message_digest,
            "response_digest": digest(raw),
            "service_id": service_id,
        }
        detail = {}
        if request.model in FLASH_MODELS:
            _require(
                type(flash_rates) is FlashRates
                and request.price_version == flash_rates.version
                and request.endpoint == FLASH_ENDPOINT
            )
            if estimate_only:
                facts = {
                    **binding,
                    **flash_rates.estimate(usage),
                    "charge_basis": "PROVIDER_USAGE",
                    "actual_minor": None,
                }
            else:
                _require(meter["charge_basis"] == FLASH_BASIS)
                detail = flash_rates.check(usage, meter)
                facts = meter
            _require(_counter(facts["input_tokens"], request.max_input_tokens))
            _require(_counter(facts["output_tokens"], request.max_output_tokens))
        else:
            _require(flash_rates is None and request.endpoint != FLASH_ENDPOINT)
            _check_usage(usage, request, meter)
            facts = meter
        stage = "COMPLETION"
        choices = obj.pop("choices")
        _require(not obj and type(choices) is list and len(choices) == 1)
        choice = choices[0]
        _require(_counter(choice.pop("index"), 0) and choice.pop("finish_reason") == "stop")
        _require(choice.pop("logprobs", None) is None)
        message = choice.pop("message")
        _require(not choice and message.pop("role") == "assistant")
        if flash_rates is not None:
            _require(message.pop("reasoning_content", None) in (None, ""))
        _require(message.pop("refusal", None) is None and message.pop("annotations", []) == [])
        text = message.pop("content").encode()
        _require(
            not message
            and len(text) <= (VERIFICATION_BYTES if expanded else OUTPUT_BYTES)
            and (not text or facts["output_tokens"])
        )
        if not estimate_only:
            stage = "USAGE"
            _require(_counter(meter["actual_minor"], 2**63 - 1))
            _require(re.fullmatch("[A-Z0-9_]{1,64}", meter["charge_basis"]))
            _require(
                meter
                == {
                    **binding,
                    "input_tokens": meter["input_tokens"],
                    "output_tokens": meter["output_tokens"],
                    "actual_minor": meter["actual_minor"],
                    "charge_basis": meter["charge_basis"],
                    **detail,
                }
            )
    except (
        CallRejected,
        AttributeError,
        KeyError,
        IndexError,
        TypeError,
        ValueError,
        RecursionError,
    ):
        raise ExchangeRejected(stage) from None
    try:
        # Keep the original bytes and digests. Only JSON whitespace may be
        # removed before applying the same compact role schema.
        decision = _decision(CONTEXT, text.strip(b" \t\r\n") if expanded else text)
    except ResearchRoleRejected:
        decision = None
    return {
        **facts,
        "request_binding": CallReference.from_request(request).request_hash,
        "content_digest": digest(text),
        "decision": decision,
        "model": request.model,
        "role": "A02",
        "schema": SCHEMA,
        "input_bytes": len(sent),
        "output_bytes": len(text),
        "response_bytes": len(raw),
    }
